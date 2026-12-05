from langchain_core.messages import HumanMessage
import logging

logger = logging.getLogger("agentic_chatbot")

from app.database.db import (
    create_conversation,
    get_conversations,
    update_conversation_title,
)


# =========================================================
# 1. CREATE NEW CONVERSATION
# =========================================================

def create_new_conversation():

    thread_id = create_conversation()

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    logger.info(
        "New conversation created | Thread ID: %s",
        thread_id,
    )

    return thread_id, config


# =========================================================
# 2. UPDATE CONVERSATION TITLE
# =========================================================

def update_title_if_new(thread_id, user_input):

    conversations = get_conversations()

    for conversation in conversations:

        if conversation[0] == thread_id:

            if conversation[1] == "New Chat":

                title = user_input[:40]

                update_conversation_title(
                    thread_id,
                    title
                )

                logger.info(
                    "Conversation title updated | Thread ID: %s | Title: %s",
                    thread_id,
                    title,
                )

            break


# =========================================================
# 3. SWITCH CONVERSATION
# =========================================================

def switch_conversation(graph):

    conversations = get_conversations()

    if not conversations:

        print("\nNo conversations available.")
        return None, None

    print("\n========== YOUR CONVERSATIONS ==========")

    for index, conversation in enumerate(conversations):

        thread_id, title, created_at, updated_at = conversation

        print(f"\n[{index}] {title}")
        print(f"Thread ID: {thread_id}")

    try:

        selected_index = int(
            input("\nSelect conversation number: ")
        )

        selected_conversation = conversations[selected_index]

    except (ValueError, IndexError):

        print("\nInvalid selection.")
        return None, None

    thread_id = selected_conversation[0]

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    print("\nConversation switched successfully.")

    logger.info(
    "Conversation switched | Thread ID: %s",
    thread_id,
    )

    # Restore previous messages
    snapshot = graph.get_state(config)

    messages = snapshot.values.get("messages", [])

    if messages:

        print("\n========== PREVIOUS MESSAGES ==========")

        for message in messages:

            role = (
                "You"
                if isinstance(message, HumanMessage)
                else "AI"
            )

            print(f"\n{role}: {message.content}")

        print("\n====================================")

    return thread_id, config