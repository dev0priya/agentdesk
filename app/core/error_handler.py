import logging

from app.core.exceptions import AppError


logger = logging.getLogger("agentic_chatbot")


def handle_error(error, context=""):

    if isinstance(error, AppError):

        logger.error(
            "%s: %s",
            context,
            error.message,
        )

        print(f"\nError: {error.message}")

    else:

        logger.exception(
            "Unexpected error in %s",
            context,
        )

        print("\nSomething went wrong. Please try again.")