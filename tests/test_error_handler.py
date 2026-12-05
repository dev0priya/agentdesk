from app.core.error_handler import handle_error
from app.core.exceptions import (
    AppError,
    ChatError,
    DatabaseError,
    ConversationError,
)


def test_app_error_handling(capsys):
    error = AppError("Test application error")

    handle_error(error, context="Testing")

    captured = capsys.readouterr()

    assert "Test application error" in captured.out


def test_chat_error_handling(capsys):
    error = ChatError("Chat failed")

    handle_error(error, context="Chat")

    captured = capsys.readouterr()

    assert "Chat failed" in captured.out


def test_database_error_handling(capsys):
    error = DatabaseError("Database failed")

    handle_error(error, context="Database")

    captured = capsys.readouterr()

    assert "Database failed" in captured.out


def test_conversation_error_handling(capsys):
    error = ConversationError("Conversation failed")

    handle_error(error, context="Conversation")

    captured = capsys.readouterr()

    assert "Conversation failed" in captured.out


def test_unexpected_error_handling(capsys):
    error = ValueError("Unexpected error")

    handle_error(error, context="Testing")

    captured = capsys.readouterr()

    assert "Something went wrong" in captured.out