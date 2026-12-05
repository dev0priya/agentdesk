from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.core.config import ConfigurationError, Settings, validate_runtime_settings
from app.database.models import Base
from app.database.session import create_db_engine, get_checkpointer


def _make_settings(**overrides) -> Settings:
    cfg = Settings()
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


# =====================================================
# CONFIGURATION TESTS
# =====================================================


def test_local_development_config_defaults():
    cfg = _make_settings(
        APP_ENV="development",
        DATABASE_URL="sqlite:///chatbot_memory.db",
        CORS_ORIGINS=["http://localhost:3000"],
        JWT_SECRET="",
        COOKIE_SECURE=False,
        COOKIE_SAMESITE="lax",
    )
    assert cfg.is_sqlite is True
    assert cfg.is_postgres is False
    validate_runtime_settings(cfg)


def test_production_config_validation_passes():
    cfg = _make_settings(
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@db.example.com:5432/agentdesk",
        CORS_ORIGINS=["https://app.agentdesk.example"],
        JWT_SECRET="x" * 48,
        COOKIE_SECURE=True,
        COOKIE_SAMESITE="lax",
    )
    assert cfg.is_postgres is True
    validate_runtime_settings(cfg)


def test_production_rejects_sqlite_and_missing_secret():
    sqlite_prod = _make_settings(
        APP_ENV="production",
        DATABASE_URL="sqlite:///chatbot_memory.db",
        CORS_ORIGINS=["https://app.agentdesk.example"],
        JWT_SECRET="x" * 48,
    )
    try:
        validate_runtime_settings(sqlite_prod)
        assert False, "Expected ConfigurationError for SQLite in production"
    except ConfigurationError as err:
        assert "PostgreSQL" in str(err)

    missing_secret = _make_settings(
        APP_ENV="production",
        DATABASE_URL="postgresql://user:pass@db.example.com:5432/agentdesk",
        CORS_ORIGINS=["https://app.agentdesk.example"],
        JWT_SECRET="short",
    )
    try:
        validate_runtime_settings(missing_secret)
        assert False, "Expected ConfigurationError for short JWT_SECRET"
    except ConfigurationError as err:
        assert "JWT_SECRET" in str(err)


def test_production_rejects_invalid_cors_and_cookie_combo():
    localhost_cors = _make_settings(
        APP_ENV="production",
        DATABASE_URL="postgresql://user:pass@db.example.com:5432/agentdesk",
        CORS_ORIGINS=["http://localhost:3000"],
        JWT_SECRET="x" * 48,
    )
    try:
        validate_runtime_settings(localhost_cors)
        assert False, "Expected ConfigurationError for localhost CORS in production"
    except ConfigurationError:
        pass

    wildcard_cors = _make_settings(
        APP_ENV="staging",
        DATABASE_URL="postgresql://user:pass@db.example.com:5432/agentdesk",
        CORS_ORIGINS=["*"],
        JWT_SECRET="x" * 48,
    )
    try:
        validate_runtime_settings(wildcard_cors)
        assert False, "Expected ConfigurationError for wildcard CORS"
    except ConfigurationError:
        pass

    bad_cookie = _make_settings(
        APP_ENV="development",
        COOKIE_SAMESITE="none",
        COOKIE_SECURE=False,
    )
    try:
        validate_runtime_settings(bad_cookie)
        assert False, "Expected ConfigurationError for SameSite=None without Secure"
    except ConfigurationError:
        pass


# =====================================================
# CHECKPOINTER & ENGINE TESTS
# =====================================================


def test_sqlite_checkpointer_and_engine(tmp_path):
    db_file = tmp_path / "local_checkpointer.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    engine = create_db_engine(db_url)
    assert engine.dialect.name == "sqlite"
    engine.dispose()

    with get_checkpointer(db_url) as checkpointer:
        assert checkpointer is not None


# =====================================================
# SQLALCHEMY & ALEMBIC MIGRATION TESTS (ISOLATED DB)
# =====================================================


def test_sqlalchemy_models_cover_saas_tables():
    expected = {
        "users",
        "user_sessions",
        "password_reset_tokens",
        "app_conversations",
        "app_documents",
        "app_document_chunks",
        "app_approvals",
        "app_action_logs",
    }
    assert expected.issubset(set(Base.metadata.tables.keys()))


def test_alembic_upgrade_and_downgrade_isolated_db(tmp_path):
    db_file = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to head
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {
        "users",
        "user_sessions",
        "password_reset_tokens",
        "app_conversations",
        "app_documents",
        "app_document_chunks",
        "app_approvals",
        "app_action_logs",
        "alembic_version",
    }.issubset(tables)

    # Verify user_id columns exist on tenant-scoped tables
    for table_name in (
        "app_conversations",
        "app_documents",
        "app_document_chunks",
        "app_approvals",
        "app_action_logs",
    ):
        cols = {col["name"] for col in inspector.get_columns(table_name)}
        assert "user_id" in cols

    engine.dispose()

    # Rollback to base
    command.downgrade(alembic_cfg, "base")

    engine_after = create_db_engine(db_url)
    tables_after = set(inspect(engine_after).get_table_names())
    assert "users" not in tables_after
    assert "app_conversations" not in tables_after
    engine_after.dispose()


def test_alembic_upgrade_and_downgrade_existing_legacy_db(tmp_path, monkeypatch):
    import sqlite3
    from app.database.db import initialize_database

    db_file = tmp_path / "legacy_copy.db"
    monkeypatch.setattr("app.database.db.DB_PATH", str(db_file))
    initialize_database()

    # Seed legacy checkpoint/conversation tables and sample rows matching chatbot_memory.db.
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            """
            CREATE TABLE checkpoints (
                thread_id TEXT NOT NULL,
                checkpoint_ns TEXT NOT NULL DEFAULT '',
                checkpoint_id TEXT NOT NULL,
                parent_checkpoint_id TEXT,
                type TEXT,
                checkpoint BLOB,
                metadata BLOB,
                PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO app_conversations (id, title, created_at, updated_at, is_pinned)
            VALUES ('t-legacy', 'Legacy Chat', NULL, '2026-12-01T10:00:00', 1)
            """
        )
        conn.execute(
            """
            INSERT INTO app_documents
            (id, thread_id, filename, file_type, file_size, content_hash, chunk_count, status, created_at)
            VALUES ('d-legacy', 't-legacy', 'doc.txt', 'txt', 100, 'hash1', 1, 'ready', '2026-12-01T10:00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO app_document_chunks
            (id, document_id, thread_id, filename, chunk_index, page_number, content, embedding)
            VALUES ('d-legacy:0', 'd-legacy', 't-legacy', 'doc.txt', 0, NULL, 'hello', X'0000803F')
            """
        )
        conn.execute(
            """
            INSERT INTO app_approvals
            (id, thread_id, tool_call_id, tool_name, arguments_json, summary, status, created_at)
            VALUES ('a-legacy', 't-legacy', 'tc-1', 'execute_sensitive_action', '{}', 'Test', 'approved', '2026-12-01T10:00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO app_action_logs
            (id, thread_id, approval_id, action_type, target, summary, created_at)
            VALUES ('l-legacy', 't-legacy', 'a-legacy', 'send_email', 'a@b.com', 'Test', '2026-12-01T10:00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id)
            VALUES ('t-legacy', '', 'cp-1')
            """
        )

    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade legacy DB to head
    command.upgrade(alembic_cfg, "head")

    with sqlite3.connect(db_file) as conn:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"users", "user_sessions", "password_reset_tokens"}.issubset(tables)
        assert conn.execute("SELECT title, user_id FROM app_conversations WHERE id='t-legacy'").fetchone() == ("Legacy Chat", None)
        assert conn.execute("SELECT COUNT(*) FROM app_documents").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM app_document_chunks").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM app_approvals").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM app_action_logs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 1

    # Downgrade legacy DB back to base without losing legacy tables or data
    command.downgrade(alembic_cfg, "base")

    with sqlite3.connect(db_file) as conn:
        tables_after = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "users" not in tables_after
        assert "app_conversations" in tables_after
        cols_after = {r[1] for r in conn.execute("PRAGMA table_info(app_conversations)")}
        assert "user_id" not in cols_after
        assert conn.execute("SELECT title FROM app_conversations WHERE id='t-legacy'").fetchone() == ("Legacy Chat",)
        assert conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 1


# =====================================================
# POSTGRESQL FOUNDATION TESTS (TASK 5.2a)
# =====================================================


def test_database_url_detection_and_normalization():
    from app.core.config import redact_database_url
    from app.database.session import to_psycopg_url, to_sqlalchemy_url

    sqlite_cfg = _make_settings(DATABASE_URL="sqlite:///chatbot_memory.db")
    assert sqlite_cfg.is_sqlite is True
    assert sqlite_cfg.is_postgres is False

    pg_cfg = _make_settings(DATABASE_URL="postgresql://user:secret@ep-host.neon.tech/neondb")
    assert pg_cfg.is_sqlite is False
    assert pg_cfg.is_postgres is True

    pg_psycopg_cfg = _make_settings(
        DATABASE_URL="postgresql+psycopg://user:secret@ep-host.neon.tech/neondb"
    )
    assert pg_psycopg_cfg.is_sqlite is False
    assert pg_psycopg_cfg.is_postgres is True

    assert (
        to_sqlalchemy_url("postgresql://user:secret@ep-host.neon.tech/neondb")
        == "postgresql+psycopg://user:secret@ep-host.neon.tech/neondb"
    )
    assert (
        to_psycopg_url("postgresql+psycopg://user:secret@ep-host.neon.tech/neondb")
        == "postgresql://user:secret@ep-host.neon.tech/neondb"
    )
    redacted = redact_database_url("postgresql+psycopg://user:supersecret@ep-host.neon.tech:5432/neondb")
    assert "supersecret" not in redacted
    assert "user" not in redacted
    assert "ep-host.neon.tech:5432/neondb" in redacted


def test_postgres_config_pool_and_embedding_validation():
    bad_pool = _make_settings(DB_POOL_SIZE=0)
    try:
        validate_runtime_settings(bad_pool)
        assert False, "Expected ConfigurationError for DB_POOL_SIZE < 1"
    except ConfigurationError as err:
        assert "pool" in str(err).lower()

    bad_dim = _make_settings(EMBEDDING_DIMENSIONS=0)
    try:
        validate_runtime_settings(bad_dim)
        assert False, "Expected ConfigurationError for EMBEDDING_DIMENSIONS < 1"
    except ConfigurationError as err:
        assert "EMBEDDING_DIMENSIONS" in str(err)


def test_reusable_engine_cache_and_dispose(tmp_path):
    from app.database.session import dispose_db_engines, get_db_engine

    dispose_db_engines()
    try:
        db_url = f"sqlite:///{(tmp_path / 'pooled.db').as_posix()}"
        e1 = get_db_engine(db_url)
        e2 = get_db_engine(db_url)
        assert e1 is e2

        pg1 = get_db_engine("postgresql://u:p@localhost:5432/agentdesk")
        pg2 = get_db_engine("postgresql+psycopg://u:p@localhost:5432/agentdesk")
        assert pg1 is pg2
        assert pg1.dialect.name == "postgresql"

        dispose_db_engines()
        e3 = get_db_engine(db_url)
        assert e3 is not e1
    finally:
        dispose_db_engines()


def test_postgres_checkpointer_uses_pool_without_auto_setup(monkeypatch):
    import langgraph.checkpoint.postgres as pg_ckpt
    import psycopg_pool

    captured = {"setup_calls": 0, "conninfo": None}

    class FakePool:
        def __init__(self, conninfo, **kwargs):
            captured["conninfo"] = conninfo
            captured["kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class FakePostgresSaver:
        def __init__(self, pool):
            self.pool = pool

        def setup(self):
            captured["setup_calls"] += 1

    monkeypatch.setattr(psycopg_pool, "ConnectionPool", FakePool)
    monkeypatch.setattr(pg_ckpt, "PostgresSaver", FakePostgresSaver)

    with get_checkpointer("postgresql+psycopg://u:p@localhost:5432/neondb") as ckpt:
        assert isinstance(ckpt, FakePostgresSaver)
        assert captured["conninfo"] == "postgresql://u:p@localhost:5432/neondb"
        assert captured["setup_calls"] == 0

    with get_checkpointer(
        "postgresql+psycopg://u:p@localhost:5432/neondb",
        setup_postgres=True,
    ) as ckpt:
        assert isinstance(ckpt, FakePostgresSaver)
        assert captured["setup_calls"] == 1


def test_lifespan_skips_sqlite_init_for_postgres(monkeypatch):
    import asyncio
    from contextlib import contextmanager
    from fastapi import FastAPI
    import api as api_module

    calls = {"init_db": 0, "dispose": 0, "build_graph": 0}

    class FakePostgresSettings:
        is_sqlite = False
        is_postgres = True

        def validate(self):
            return None

    @contextmanager
    def fake_checkpointer():
        yield object()

    monkeypatch.setattr(api_module, "settings", FakePostgresSettings())
    monkeypatch.setattr(
        api_module,
        "initialize_database",
        lambda: calls.__setitem__("init_db", calls["init_db"] + 1),
    )
    monkeypatch.setattr(api_module, "get_checkpointer", fake_checkpointer)
    monkeypatch.setattr(
        api_module,
        "build_graph",
        lambda ckpt: calls.__setitem__("build_graph", calls["build_graph"] + 1) or object(),
    )
    monkeypatch.setattr(
        api_module,
        "dispose_db_engines",
        lambda: calls.__setitem__("dispose", calls["dispose"] + 1),
    )

    async def _run():
        test_app = FastAPI()
        async with api_module.lifespan(test_app):
            assert test_app.state.graph is not None

    asyncio.run(_run())
    assert calls["init_db"] == 0
    assert calls["build_graph"] == 1
    assert calls["dispose"] == 1


# =====================================================
# PRODUCTION CONFIGURATION TESTS (TASK 7.8B)
# =====================================================


def test_production_rejects_placeholder_jwt_and_insecure_cookies():
    for bad_secret in (
        "",
        "short",
        "replace-with-a-32-plus-char-random-secret-key",
        "placeholder-secret-value-at-least-32-chars",
        "dev-secret-key-that-is-over-32-characters-long",
    ):
        cfg = _make_settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://user:pass@db.example.com:5432/agentdesk",
            CORS_ORIGINS=["https://app.agentdesk.example"],
            JWT_SECRET=bad_secret,
            COOKIE_SECURE=True,
        )
        try:
            validate_runtime_settings(cfg)
            assert False, f"Expected ConfigurationError for JWT_SECRET={bad_secret!r}"
        except ConfigurationError as err:
            assert "JWT_SECRET" in str(err)

    insecure_cookie_cfg = _make_settings(
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@db.example.com:5432/agentdesk",
        CORS_ORIGINS=["https://app.agentdesk.example"],
        JWT_SECRET="a" * 48,
        COOKIE_SECURE=False,
    )
    try:
        validate_runtime_settings(insecure_cookie_cfg)
        assert False, "Expected ConfigurationError for COOKIE_SECURE=False in production"
    except ConfigurationError as err:
        assert "COOKIE_SECURE" in str(err)

    http_cors_cfg = _make_settings(
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@db.example.com:5432/agentdesk",
        CORS_ORIGINS=["http://app.agentdesk.example"],
        JWT_SECRET="a" * 48,
        COOKIE_SECURE=True,
    )
    try:
        validate_runtime_settings(http_cors_cfg)
        assert False, "Expected ConfigurationError for non-HTTPS CORS origin in production"
    except ConfigurationError as err:
        assert "https://" in str(err)


def test_frontend_production_api_url_requires_explicit_config():
    auth_ts = (
        Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "auth.ts"
    ).read_text(encoding="utf-8")
    assert "NEXT_PUBLIC_API_URL is not configured for production." in auth_ts
    assert 'host === "localhost" || host === "127.0.0.1"' in auth_ts
