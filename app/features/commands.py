from app.features.conversations import (
    create_new_conversation,
    switch_conversation,
)


def handle_command(command, graph, current_thread_id, config):

    command = command.lower().strip()

    # Create new conversation
    if command == "new":

        thread_id, new_config = create_new_conversation()

        print("\nNew conversation created.")
        print("Thread ID:", thread_id)

        return thread_id, new_config, True

    # Switch conversation
    elif command == "switch":

        result = switch_conversation(graph)

        if result[0] is None:
            return current_thread_id, config, True

        thread_id, new_config = result

        return thread_id, new_config, True

    # Exit application
    elif command == "exit":

        print("\nChatbot closed.")

        return current_thread_id, config, False

    # Not a command
    else:

        return current_thread_id, config, None