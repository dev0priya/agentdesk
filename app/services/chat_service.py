import logging

from app.services.streaming import debug_chat
from app.database.db import update_conversation
from app.features.conversations import update_title_if_new
from app.core.error_handler import handle_error


logger = logging.getLogger("agentic_chatbot")


def process_chat(graph, config, thread_id, user_input):

    try:

        # Log incoming chat request
        logger.info(
            "Chat request received | Thread ID: %s",
            thread_id,
        )

        # Run AI and stream response
        debug_chat(
            graph=graph,
            config=config,
            user_input=user_input,
        )

        # Log successful AI response
        logger.info(
            "Chat response completed | Thread ID: %s",
            thread_id,
        )

        # Update conversation activity
        update_conversation(thread_id)

        # Update title if this is the first message
        update_title_if_new(
            thread_id,
            user_input,
        )

    except Exception as error:

        handle_error(
            error,
            context="Chat processing",
        )