from langchain_core.messages import HumanMessage


def debug_chat(graph, config, user_input):
    """
    Run the chatbot with message streaming and custom debug events.
    """

    print("\n🤖 Agent is working...\n")

    for event in graph.stream(
        {"messages": [HumanMessage(content=user_input)]},
        config=config,
        stream_mode=["messages", "custom"],
    ):

        # 1. Token/message streaming
        if isinstance(event, tuple):
            mode, data = event

            if mode == "messages":
                message_chunk, metadata = data

                if message_chunk.content:
                    print(message_chunk.content, end="", flush=True)

            # 2. Custom events
            elif mode == "custom":
                print(f"\n🔧 DEBUG: {data}")

    print("\n")