from app.core.config import settings


def test_app_name():
    assert settings.APP_NAME == "Agentic AI Chatbot"


def test_app_version():
    assert settings.APP_VERSION == "1.0.0"


def test_temperature():
    assert 0.0 <= settings.TEMPERATURE <= 2.0


def test_log_level():
    assert settings.LOG_LEVEL in [
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
        "CRITICAL",
    ]


def test_database_path():
    assert settings.DATABASE_PATH == "chatbot_memory.db"