from langgraph.checkpoint.sqlite import SqliteSaver

from app.core.error_handler import handle_error
from app.core.logging_config import setup_logging
from app.core.config import settings

from app.database.db import DB_PATH, initialize_database

from app.services.llm import MODEL
from app.graph.workflow import build_graph

from app.features.conversations import create_new_conversation
from app.features.commands import handle_command
from app.services.chat_service import process_chat


# =========================================================
# 1. DATABASE & GRAPH INITIALIZATION
# =========================================================

setup_logging()

initialize_database()

current_thread_id, config = create_new_conversation()

checkpointer_context = SqliteSaver.from_conn_string(DB_PATH)
checkpointer = checkpointer_context.__enter__()

graph = build_graph(checkpointer)


# =========================================================
# 2. CHAT FUNCTION
# =========================================================

def chat(user_input):

    process_chat(
        graph=graph,
        config=config,
        thread_id=current_thread_id,
        user_input=user_input,
    )


# =========================================================
# 3. MAIN APPLICATION
# =========================================================

def main():

    global current_thread_id, config

    print("\n======================================")
    print(f"   {settings.APP_NAME} v{settings.APP_VERSION}")
    print("======================================")

    print("Model:", MODEL)
    print("Thread ID:", current_thread_id)

    print("\nAvailable Commands:")
    print("  new       - Create a new conversation")
    print("  switch    - Switch conversations")
    print("  exit      - Close chatbot")

    while True:

        try:

            user_input = input("\nYou: ").strip()

            if not user_input:
                continue

            # Process commands
            current_thread_id, config, command_status = handle_command(
                command=user_input,
                graph=graph,
                current_thread_id=current_thread_id,
                config=config,
            )

            # Exit application
            if command_status is False:
                break

            # If command was handled, don't send it to AI
            if command_status is True:
                continue

            # Otherwise, treat input as a normal chat message
            chat(user_input)

        except KeyboardInterrupt:

            print("\n\nChatbot interrupted.")
            break

        except Exception as error:

            handle_error(
                error,
                context="Main application",
            )


# =========================================================
# 4. APPLICATION ENTRY POINT
# =========================================================

if __name__ == "__main__":

    try:

        main()

    finally:

        checkpointer_context.__exit__(None, None, None)