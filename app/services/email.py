import logging
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger("agentic_chatbot")


class EmailProvider(Protocol):
    """Abstraction for transactional email delivery."""

    def send_password_reset(self, to_email: str, reset_token: str) -> None: ...


class NullEmailProvider:
    """Fallback provider when no external email service is configured.

    Never exposes reset tokens in production logs or API responses.
    """

    def __init__(self) -> None:
        self.last_dev_reset: dict[str, str] | None = None

    def send_password_reset(self, to_email: str, reset_token: str) -> None:
        if settings.APP_ENV in {"development", "test"}:
            # Stored in memory for local dev/test inspection only; never logged or returned in HTTP.
            self.last_dev_reset = {"email": to_email, "token": reset_token}
        logger.info("Password reset requested (no external email provider configured).")


email_provider: EmailProvider = NullEmailProvider()
