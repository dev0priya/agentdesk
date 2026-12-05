import asyncio
import json
import os
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
import psycopg_pool
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, event, text

import api as api_module
from app.database import db
from app.database.models import User
from app.database.session import (
    _ensure_postgres_checkpoint_schema,
    dispose_db_engines,
    get_checkpointer,
    to_psycopg_url,
    to_sqlalchemy_url,
)
from app.graph.workflow import build_graph


def test_pool_cleanup_on_startup_or_runtime_failure(monkeypatch):
    pool_state = {"entered": 0, "exited": 0, "disposed": 0}

    class FakePool:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            pool_state["entered"] += 1
            return self

        def __exit__(self, exc_type, exc, tb):
            pool_state["exited"] += 1
            return False

    class FakeSaver:
        def __init__(self, pool):
            self.pool = pool

    import langgraph.checkpoint.postgres as pg_ckpt

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", FakePool)
    monkeypatch.setattr(pg_ckpt, "PostgresSaver", FakeSaver)

    class FakePostgresSettings:
        is_sqlite = False
        is_postgres = True
        POSTGRES_CHECKPOINT_SETUP = False

        def validate(self):
            return None

    monkeypatch.setattr(api_module, "settings", FakePostgresSettings())
    monkeypatch.setattr(
        api_module,
        "get_checkpointer",
        lambda: get_checkpointer("postgresql://u:p@localhost:5432/neondb"),
    )
    monkeypatch.setattr(
        api_module,
        "dispose_db_engines",
        lambda: pool_state.__setitem__("disposed", pool_state["disposed"] + 1),
    )

    def broken_build_graph(_ckpt):
        raise RuntimeError("Simulated graph build failure")

    monkeypatch.setattr(api_module, "build_graph", broken_build_graph)

    async def _run():
        app = FastAPI()
        async with api_module.lifespan(app):
            pass

    with pytest.raises(RuntimeError, match="Simulated graph build failure"):
        asyncio.run(_run())

    assert pool_state["entered"] == 1
    assert pool_state["exited"] == 1
    assert pool_state["disposed"] == 1


def test_advisory_lock_skips_setup_when_tables_exist():
    executed = []
    setup_calls = {"n": 0}

    class FakeConn:
        def __init__(self, tables_exist: bool):
            self.tables_exist = tables_exist

        def execute(self, sql, params=None):
            executed.append(sql.strip())

            class _Res:
                def __init__(self, val):
                    self._val = val

                def fetchone(self):
                    return (self._val,)

            return _Res(self.tables_exist)

    class FakePool:
        def __init__(self, tables_exist: bool):
            self._conn = FakeConn(tables_exist)

        def connection(self):
            conn = self._conn

            class _Ctx:
                def __enter__(self):
                    return conn

                def __exit__(self, exc_type, exc, tb):
                    return False

            return _Ctx()

    class FakeSaver:
        def setup(self):
            setup_calls["n"] += 1

    # Fast path: tables exist -> no advisory lock and no setup()
    _ensure_postgres_checkpoint_schema(FakePool(True), FakeSaver())
    assert setup_calls["n"] == 0
    assert not any("pg_advisory_lock" in q for q in executed)

    # Missing tables -> acquires advisory lock, runs setup(), releases lock
    executed.clear()
    _ensure_postgres_checkpoint_schema(FakePool(False), FakeSaver())
    assert setup_calls["n"] == 1
    assert any("pg_advisory_lock" in q for q in executed)
    assert any("pg_advisory_unlock" in q for q in executed)


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="TEST_POSTGRES_URL not set",
)
def test_neon_postgres_checkpointer_hitl_restart_and_cleanup(monkeypatch):
    raw_pg_url = os.environ["TEST_POSTGRES_URL"]
    sa_pg_url = to_sqlalchemy_url(raw_pg_url)
    psycopg_url = to_psycopg_url(raw_pg_url)

    dispose_db_engines()
    schema_name = f"test_ckpt_{uuid.uuid4().hex[:8]}"

    admin_engine = create_engine(sa_pg_url, pool_pre_ping=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

    test_engine = create_engine(sa_pg_url, pool_size=4, max_overflow=2, pool_pre_ping=True)

    @event.listens_for(test_engine, "checkout")
    def _set_sa_search_path(dbapi_conn, connection_record, connection_proxy):
        with dbapi_conn.cursor() as cur:
            cur.execute(f'SET search_path TO "{schema_name}", public')

    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", sa_pg_url)

    real_efc = sa.engine_from_config
    monkeypatch.setattr(sa, "engine_from_config", lambda *args, **kwargs: test_engine)
    try:
        command.upgrade(alembic_cfg, "head")
    finally:
        monkeypatch.setattr(sa, "engine_from_config", real_efc)

    RealConnectionPool = psycopg_pool.ConnectionPool
    created_pools = []

    def schema_scoped_pool(**kwargs):
        kwargs["configure"] = lambda conn: conn.execute(
            f'SET search_path TO "{schema_name}", public'
        )
        pool = RealConnectionPool(**kwargs)
        orig_connection = pool.connection

        class _ScopedConnCtx:
            def __init__(self, ctx):
                self._ctx = ctx

            def __enter__(self):
                conn = self._ctx.__enter__()
                conn.execute(f'SET search_path TO "{schema_name}", public')
                return conn

            def __exit__(self, exc_type, exc, tb):
                return self._ctx.__exit__(exc_type, exc, tb)

        pool.connection = lambda *a, **kw: _ScopedConnCtx(orig_connection(*a, **kw))
        created_pools.append(pool)
        return pool

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", schema_scoped_pool)
    monkeypatch.setattr(db, "get_db_engine", lambda: test_engine)
    monkeypatch.setattr("app.rag.retriever.get_db_engine", lambda: test_engine)

    try:
        user_a = str(uuid.uuid4())
        user_b = str(uuid.uuid4())
        with db._session_scope() as session:
            session.add(User(id=user_a, email="ckpt_a@example.com", password_hash="h"))
            session.add(User(id=user_b, email="ckpt_b@example.com", password_hash="h"))

        thread_a = db.create_conversation("Neon Ckpt A", user_id=user_a)
        thread_b = db.create_conversation("Neon Ckpt B", user_id=user_b)

        # Deterministic LLM mock for invoke / stream / HITL
        class FakeLLM:
            def __init__(self, mode="chat"):
                self.mode = mode

            def bind_tools(self, _tools):
                return self

            def invoke(self, messages):
                last = messages[-1]
                content = getattr(last, "content", "")
                if "send email" in str(content).lower() and not any(
                    getattr(m, "type", "") == "tool" for m in messages
                ):
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "tc-neon-hitl-1",
                                "name": "execute_sensitive_action",
                                "args": {
                                    "action_type": "send_email",
                                    "target": "ops@example.com",
                                    "summary": "Send Neon restart test email",
                                },
                            }
                        ],
                    )
                if any(getattr(m, "type", "") == "tool" for m in messages):
                    return AIMessage(content="Sensitive action completed after Neon restart.")
                return AIMessage(content=f"Echo: {content}")

        monkeypatch.setattr("app.graph.nodes.llm_with_tools", FakeLLM())
        monkeypatch.setattr("app.graph.nodes.llm", FakeLLM())

        # 1. Controlled checkpoint schema setup + idempotency
        with get_checkpointer(psycopg_url, setup_postgres=True) as ckpt_setup:
            assert ckpt_setup is not None
        assert created_pools[-1].closed is True

        # Second setup call skips cleanly when tables already exist
        with get_checkpointer(psycopg_url, setup_postgres=True) as ckpt_idempotent:
            graph = build_graph(ckpt_idempotent)

            # invoke + get_state + update_state + stream
            cfg_a = {"configurable": {"thread_id": thread_a, "user_id": user_a}}
            out = graph.invoke({"messages": [HumanMessage(content="Hello Neon")]}, config=cfg_a)
            assert "Echo: Hello Neon" in out["messages"][-1].content

            state = graph.get_state(cfg_a)
            assert state.values["messages"][-1].content == "Echo: Hello Neon"

            graph.update_state(cfg_a, {"messages": [AIMessage(content="Injected state")]})
            assert graph.get_state(cfg_a).values["messages"][-1].content == "Injected state"

            stream_events = list(
                graph.stream(
                    {"messages": [HumanMessage(content="Stream check")]},
                    config=cfg_a,
                    stream_mode="values",
                )
            )
            assert len(stream_events) >= 1

            # Cross-thread isolation (thread_b has empty state)
            cfg_b = {"configurable": {"thread_id": thread_b, "user_id": user_b}}
            assert graph.get_state(cfg_b).values == {}

        assert created_pools[-1].closed is True

        # 2. HITL interrupt() in Session 1 -> close pool -> resume in Session 2 (restart)
        hitl_thread = db.create_conversation("Neon HITL Restart", user_id=user_a)
        hitl_cfg = {"configurable": {"thread_id": hitl_thread, "user_id": user_a}}

        with get_checkpointer(psycopg_url) as ckpt_session_1:
            graph1 = build_graph(ckpt_session_1)
            interrupted = graph1.invoke(
                {"messages": [HumanMessage(content="Please send email to ops")]},
                config=hitl_cfg,
            )
            assert "__interrupt__" in interrupted
            pending = db.get_pending_approvals_for_thread(hitl_thread, user_id=user_a)
            assert len(pending) == 1
            approval_id = pending[0]["id"]

        # Pool #3 closed -> simulates backend process shutdown
        assert created_pools[-1].closed is True

        # Session 2: brand new checkpointer + graph instance (simulated backend restart)
        with get_checkpointer(psycopg_url) as ckpt_session_2:
            graph2 = build_graph(ckpt_session_2)
            paused_state = graph2.get_state(hitl_cfg)
            assert paused_state.next  # still paused at human_approval

            # Cross-user check: user_b cannot resolve user_a's approval
            assert db.resolve_approval_request(approval_id, hitl_thread, "approved", user_id=user_b) is None
            resolved = db.resolve_approval_request(approval_id, hitl_thread, "approved", user_id=user_a)
            assert resolved is not None and resolved["status"] == "approved"

            resumed = graph2.invoke(
                Command(
                    resume={
                        "approval_id": approval_id,
                        "decision": "approved",
                        "reason": "Verified after restart",
                    }
                ),
                config=hitl_cfg,
            )
            assert "Sensitive action completed after Neon restart." in resumed["messages"][-1].content
            logs = db.get_action_logs(user_id=user_a, thread_id=hitl_thread)
            assert len(logs) == 1
            assert logs[0]["action_type"] == "send_email"

        assert created_pools[-1].closed is True

        # 3. Conversation deletion cleans up Neon checkpoint tables
        assert db.delete_conversation(hitl_thread, user_id=user_b) is False
        assert db.delete_conversation(hitl_thread, user_id=user_a) is True
        with test_engine.begin() as conn:
            ckpt_count = conn.execute(
                text("SELECT COUNT(*) FROM checkpoints WHERE thread_id = :tid"),
                {"tid": hitl_thread},
            ).scalar_one()
            blob_count = conn.execute(
                text("SELECT COUNT(*) FROM checkpoint_blobs WHERE thread_id = :tid"),
                {"tid": hitl_thread},
            ).scalar_one()
            write_count = conn.execute(
                text("SELECT COUNT(*) FROM checkpoint_writes WHERE thread_id = :tid"),
                {"tid": hitl_thread},
            ).scalar_one()
            assert ckpt_count == 0
            assert blob_count == 0
            assert write_count == 0
    finally:
        test_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()
        dispose_db_engines()
