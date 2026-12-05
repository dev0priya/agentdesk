from contextlib import contextmanager
import threading
from urllib.parse import urlparse

from langgraph.checkpoint.sqlite import SqliteSaver
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import ConfigurationError, settings

_engine_lock = threading.Lock()
_engines: dict[str, Engine] = {}


def _sqlite_path_from_url(database_url: str) -> str:
    from app.database import db as db_module

    if database_url.startswith("sqlite:///"):
        return database_url[len("sqlite:///") :] or db_module.DB_PATH
    parsed = urlparse(database_url)
    return parsed.path or db_module.DB_PATH


def to_sqlalchemy_url(database_url: str) -> str:
    """Normalize a database URL for SQLAlchemy (psycopg3 driver for PostgreSQL)."""
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url[len("postgresql://") :]
    return database_url


def to_psycopg_url(database_url: str) -> str:
    """Normalize a PostgreSQL URL for direct psycopg / psycopg_pool usage."""
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url[len("postgresql+psycopg://") :]
    return database_url


def get_effective_database_url(database_url: str | None = None) -> str:
    """Return active database URL, respecting monkeypatched app.database.db.DB_PATH."""
    if database_url:
        return database_url
    from app.database import db as db_module

    if db_module.DB_PATH != settings.DATABASE_PATH:
        return f"sqlite:///{db_module.DB_PATH}"
    if settings.is_sqlite:
        return f"sqlite:///{db_module.DB_PATH}"
    return settings.DATABASE_URL


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine for SQLite (dev/test) or PostgreSQL (prod)."""
    url = get_effective_database_url(database_url)
    if url.startswith("sqlite:///"):
        return create_engine(
            url,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
        )
    if url.startswith(("postgresql://", "postgresql+psycopg://")):
        return create_engine(
            to_sqlalchemy_url(url),
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_timeout=settings.DB_POOL_TIMEOUT,
            pool_recycle=settings.DB_POOL_RECYCLE,
            pool_pre_ping=True,
        )
    raise ConfigurationError(
        "Unsupported DATABASE_URL scheme. Expected sqlite:/// or postgresql://."
    )


def get_db_engine(database_url: str | None = None) -> Engine:
    """Return a cached, pooled SQLAlchemy engine for the target database URL."""
    url = get_effective_database_url(database_url)
    cache_key = (
        to_sqlalchemy_url(url)
        if url.startswith(("postgresql://", "postgresql+psycopg://"))
        else url
    )
    with _engine_lock:
        engine = _engines.get(cache_key)
        if engine is None:
            engine = create_db_engine(cache_key)
            _engines[cache_key] = engine
        return engine


def dispose_db_engines() -> None:
    """Dispose all cached SQLAlchemy engines cleanly."""
    with _engine_lock:
        engines = list(_engines.values())
        _engines.clear()
    for engine in engines:
        engine.dispose()


def get_db_session():
    """FastAPI dependency yielding a transactional SQLAlchemy Session."""
    engine = get_db_engine()
    SessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session: Session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


_POSTGRES_CHECKPOINT_LOCK_ID = 7492018364


def _checkpoint_tables_exist(conn) -> bool:
    row = conn.execute(
        """
        SELECT
            to_regclass(current_schema() || '.checkpoints') IS NOT NULL
            AND to_regclass(current_schema() || '.checkpoint_blobs') IS NOT NULL
            AND to_regclass(current_schema() || '.checkpoint_writes') IS NOT NULL
            AND to_regclass(current_schema() || '.checkpoint_migrations') IS NOT NULL
        """
    ).fetchone()
    return bool(row and row[0])


def _ensure_postgres_checkpoint_schema(pool, checkpointer) -> None:
    """Coordinate idempotent PostgresSaver.setup() across concurrent workers."""
    if not hasattr(pool, "connection"):
        checkpointer.setup()
        return

    with pool.connection() as conn:
        if _checkpoint_tables_exist(conn):
            return
        conn.execute("SELECT pg_advisory_lock(%s)", (_POSTGRES_CHECKPOINT_LOCK_ID,))
        try:
            if not _checkpoint_tables_exist(conn):
                checkpointer.setup()
        finally:
            conn.execute(
                "SELECT pg_advisory_unlock(%s)",
                (_POSTGRES_CHECKPOINT_LOCK_ID,),
            )


def initialize_postgres_checkpointer(database_url: str | None = None) -> None:
    """Explicitly initialize PostgreSQL LangGraph checkpoint tables."""
    with get_checkpointer(database_url=database_url, setup_postgres=True):
        return None


@contextmanager
def get_checkpointer(
    database_url: str | None = None,
    *,
    setup_postgres: bool = False,
):
    """Yield the appropriate LangGraph checkpointer for SQLite or PostgreSQL."""
    url = get_effective_database_url(database_url)

    if url.startswith("sqlite:///"):
        sqlite_path = _sqlite_path_from_url(url)
        with SqliteSaver.from_conn_string(sqlite_path) as checkpointer:
            yield checkpointer
        return

    if url.startswith(("postgresql://", "postgresql+psycopg://")):
        try:
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg_pool import ConnectionPool
        except ImportError as error:
            raise ConfigurationError(
                "PostgreSQL checkpointing requires 'langgraph-checkpoint-postgres', "
                "'psycopg[binary]', and 'psycopg_pool' to be installed."
            ) from error

        psycopg_url = to_psycopg_url(url)
        pool_kwargs = {
            "conninfo": psycopg_url,
            "min_size": min(1, settings.DB_POOL_SIZE),
            "max_size": settings.DB_POOL_SIZE,
            "timeout": settings.DB_POOL_TIMEOUT,
            "kwargs": {"autocommit": True, "prepare_threshold": 0},
        }
        if hasattr(ConnectionPool, "check_connection"):
            pool_kwargs["max_lifetime"] = settings.DB_POOL_RECYCLE
            pool_kwargs["check"] = ConnectionPool.check_connection

        with ConnectionPool(**pool_kwargs) as pool:
            checkpointer = PostgresSaver(pool)
            if setup_postgres:
                _ensure_postgres_checkpoint_schema(pool, checkpointer)
            yield checkpointer
        return

    raise ConfigurationError(
        "Unsupported DATABASE_URL scheme for LangGraph checkpointer."
    )
