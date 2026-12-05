class AppError(Exception):
    """Base exception for application errors."""

    def __init__(self, message):
        self.message = message
        super().__init__(message)


class ChatError(AppError):
    """Error while processing chat."""


class ConversationError(AppError):
    """Error related to conversations."""


class DatabaseError(AppError):
    """Error related to database operations."""