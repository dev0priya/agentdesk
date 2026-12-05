import sqlite3
import pytest

from app.database.db import initialize_database


@pytest.fixture
def test_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_chatbot.db")

    monkeypatch.setattr(
        "app.database.db.DB_PATH",
        db_path
    )

    initialize_database()

    return db_path


def test_database_initialization(test_db):
    connection = sqlite3.connect(test_db)

    cursor = connection.cursor()

    cursor.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type='table'
    """)

    tables = [row[0] for row in cursor.fetchall()]

    connection.close()

    assert "app_conversations" in tables


def test_database_connection(test_db):
    connection = sqlite3.connect(test_db)

    assert connection is not None

    connection.close()


def test_conversation_table_exists(test_db):
    connection = sqlite3.connect(test_db)

    cursor = connection.cursor()

    cursor.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type='table'
        AND name='app_conversations'
    """)

    result = cursor.fetchone()

    connection.close()

    assert result is not None