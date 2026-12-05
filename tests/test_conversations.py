import sqlite3
import pytest

from app.database.db import (
    initialize_database,
    create_conversation,
    get_conversations,
)


@pytest.fixture
def test_db(tmp_path, monkeypatch):
    db_path = str(tmp_path / "test_chatbot.db")

    monkeypatch.setattr(
        "app.database.db.DB_PATH",
        db_path
    )

    initialize_database()

    return db_path


def test_create_conversation(test_db):
    thread_id = create_conversation()

    assert thread_id is not None
    assert isinstance(thread_id, str)
    assert len(thread_id) > 0


def test_get_conversations(test_db):
    create_conversation()

    conversations = get_conversations()

    assert len(conversations) >= 1


def test_multiple_conversations(test_db):
    first_id = create_conversation()
    second_id = create_conversation()

    assert first_id != second_id

    conversations = get_conversations()

    assert len(conversations) >= 2