import os
import secrets
from dotenv import load_dotenv

load_dotenv()


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_cors_origins(value: str | None) -> list[str]:
    if not value:
        return []
    return [origin.strip().rstrip("/") for origin in value.split(",") if origin.strip()]


class ConfigurationError(ValueError):
    """Raised when required application configuration is missing or invalid."""


class Settings:

    APP_NAME = "Agentic AI Chatbot"
    APP_VERSION = "1.0.0"

    APP_ENV = os.getenv("APP_ENV", "development").strip().lower()

    OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
    OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "openrouter/free")

    TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")

    LANGSMITH_TRACING = os.getenv("LANGSMITH_TRACING", "false")
    LANGSMITH_API_KEY = os.getenv("LANGSMITH_API_KEY")
    LANGSMITH_PROJECT = os.getenv("LANGSMITH_PROJECT", "AgentDesk")

    TEMPERATURE = float(os.getenv("TEMPERATURE", "0.7"))

    DATABASE_PATH = os.getenv("DATABASE_PATH", "chatbot_memory.db")
    DATABASE_URL = (os.getenv("DATABASE_URL") or f"sqlite:///{DATABASE_PATH}").strip()
    DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))
    DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "10"))
    DB_POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", "30"))
    DB_POOL_RECYCLE = int(os.getenv("DB_POOL_RECYCLE", "1800"))
    POSTGRES_CHECKPOINT_SETUP = _parse_bool(
        os.getenv("POSTGRES_CHECKPOINT_SETUP"),
        default=False,
    )

    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

    # Security & SaaS session/cookie settings
    _default_cors = (
        "http://localhost:3000,http://127.0.0.1:3000"
        if APP_ENV in {"development", "test"}
        else ""
    )
    CORS_ORIGINS = _parse_cors_origins(os.getenv("CORS_ORIGINS", _default_cors))
    JWT_SECRET = os.getenv("JWT_SECRET", "")
    COOKIE_SECURE = _parse_bool(
        os.getenv("COOKIE_SECURE"),
        default=(APP_ENV == "production"),
    )
    COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "lax").strip().lower()
    COOKIE_DOMAIN = (os.getenv("COOKIE_DOMAIN") or "").strip() or None

    ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
    REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))
    PASSWORD_RESET_EXPIRE_MINUTES = int(os.getenv("PASSWORD_RESET_EXPIRE_MINUTES", "30"))
    ACCESS_COOKIE_NAME = os.getenv("ACCESS_COOKIE_NAME", "agentdesk_access")
    REFRESH_COOKIE_NAME = os.getenv("REFRESH_COOKIE_NAME", "agentdesk_refresh")
    CSRF_COOKIE_NAME = os.getenv("CSRF_COOKIE_NAME", "agentdesk_csrf")
    AUTH_RATE_LIMIT_MAX = int(os.getenv("AUTH_RATE_LIMIT_MAX", "15"))
    AUTH_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", "60"))

    _ephemeral_dev_jwt_secret: str | None = None

    def get_jwt_secret(self) -> str:
        if self.JWT_SECRET and self.JWT_SECRET.strip():
            return self.JWT_SECRET.strip()
        if self.APP_ENV in {"development", "test"}:
            if not self._ephemeral_dev_jwt_secret:
                self._ephemeral_dev_jwt_secret = secrets.token_urlsafe(48)
            return self._ephemeral_dev_jwt_secret
        raise ConfigurationError("JWT_SECRET is required in staging/production.")

    # RAG / Embeddings configuration (separate from chat LLM configuration)
    EMBEDDING_API_KEY = (
        os.getenv("EMBEDDING_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or os.getenv("OPENROUTER_API_KEY")
    )
    EMBEDDING_BASE_URL = os.getenv(
        "EMBEDDING_BASE_URL",
        "https://api.openai.com/v1"
        if os.getenv("OPENAI_API_KEY") and not os.getenv("EMBEDDING_API_KEY")
        else "https://openrouter.ai/api/v1",
    )
    EMBEDDING_MODEL = os.getenv(
        "EMBEDDING_MODEL",
        "openai/text-embedding-3-small",
    )
    EMBEDDING_DIMENSIONS = int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))
    RAG_CHUNK_SIZE = int(os.getenv("RAG_CHUNK_SIZE", "800"))
    RAG_CHUNK_OVERLAP = int(os.getenv("RAG_CHUNK_OVERLAP", "150"))
    RAG_TOP_K = int(os.getenv("RAG_TOP_K", "4"))
    RAG_MIN_SIMILARITY = float(os.getenv("RAG_MIN_SIMILARITY", "0.2"))
    MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
    MAX_PDF_PAGES = int(os.getenv("MAX_PDF_PAGES", "100"))

    # Per-user / IP rate limits for AI, RAG, and search endpoints (single-process in-memory)
    CHAT_RATE_LIMIT_MAX = int(os.getenv("CHAT_RATE_LIMIT_MAX", "30"))
    CHAT_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("CHAT_RATE_LIMIT_WINDOW_SECONDS", "60"))
    UPLOAD_RATE_LIMIT_MAX = int(os.getenv("UPLOAD_RATE_LIMIT_MAX", "10"))
    UPLOAD_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("UPLOAD_RATE_LIMIT_WINDOW_SECONDS", "60"))
    SEARCH_RATE_LIMIT_MAX = int(os.getenv("SEARCH_RATE_LIMIT_MAX", "30"))
    SEARCH_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("SEARCH_RATE_LIMIT_WINDOW_SECONDS", "60"))

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite:///")

    @property
    def is_postgres(self) -> bool:
        return self.DATABASE_URL.startswith(("postgresql://", "postgresql+psycopg://"))

    def validate(self) -> None:
        validate_runtime_settings(self)


def redact_database_url(url: str) -> str:
    """Redact credentials from a database URL before logging or reporting."""
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    _, host_part = rest.rsplit("@", 1)
    return f"{scheme}://***:***@{host_part}"


def validate_runtime_settings(cfg: Settings) -> None:
    """Validate runtime configuration, enforcing strict checks in staging/production."""
    if cfg.COOKIE_SAMESITE not in {"lax", "strict", "none"}:
        raise ConfigurationError(
            "COOKIE_SAMESITE must be one of: lax, strict, none."
        )

    if cfg.COOKIE_SAMESITE == "none" and not cfg.COOKIE_SECURE:
        raise ConfigurationError(
            "COOKIE_SECURE must be true when COOKIE_SAMESITE is 'none'."
        )

    if not (cfg.is_sqlite or cfg.is_postgres):
        raise ConfigurationError(
            "DATABASE_URL must use sqlite:///, postgresql://, or postgresql+psycopg://."
        )

    if cfg.EMBEDDING_DIMENSIONS <= 0:
        raise ConfigurationError("EMBEDDING_DIMENSIONS must be a positive integer.")

    if cfg.DB_POOL_SIZE < 1 or cfg.DB_MAX_OVERFLOW < 0 or cfg.DB_POOL_TIMEOUT < 1 or cfg.DB_POOL_RECYCLE < 0:
        raise ConfigurationError("Database pool settings must be valid non-negative integers.")

    if cfg.APP_ENV in {"production", "staging"}:
        if not cfg.is_postgres:
            raise ConfigurationError(
                "Production/staging requires a PostgreSQL DATABASE_URL."
            )

        secret = (cfg.JWT_SECRET or "").strip()
        placeholder_prefixes = (
            "change-me",
            "changeme",
            "your-",
            "replace-",
            "placeholder",
            "example-",
            "dev-secret",
            "test-secret",
        )
        if len(secret) < 32 or secret.lower().startswith(placeholder_prefixes):
            raise ConfigurationError(
                "JWT_SECRET must be at least 32 characters and not a placeholder in production."
            )

        if not cfg.CORS_ORIGINS:
            raise ConfigurationError(
                "CORS_ORIGINS must be configured in production/staging."
            )

        if "*" in cfg.CORS_ORIGINS:
            raise ConfigurationError(
                "CORS_ORIGINS cannot contain wildcard '*' when credentials are enabled."
            )

        if cfg.APP_ENV == "production":
            if not cfg.COOKIE_SECURE:
                raise ConfigurationError(
                    "COOKIE_SECURE must be true in production."
                )

            if any(
                "localhost" in origin or "127.0.0.1" in origin
                for origin in cfg.CORS_ORIGINS
            ):
                raise ConfigurationError(
                    "CORS_ORIGINS cannot reference localhost/127.0.0.1 in production."
                )

            if any(
                not origin.lower().startswith("https://")
                for origin in cfg.CORS_ORIGINS
            ):
                raise ConfigurationError(
                    "CORS_ORIGINS must use https:// origins in production."
                )


settings = Settings()
