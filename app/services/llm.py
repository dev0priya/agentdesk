
from langchain_openai import ChatOpenAI

from app.core.config import settings


# Validate API key
if not settings.OPENROUTER_API_KEY:
    raise ValueError(
        "OPENROUTER_API_KEY missing. Check your .env file."
    )


# Initialize LLM
llm = ChatOpenAI(
    model=settings.OPENROUTER_MODEL,
    api_key=settings.OPENROUTER_API_KEY,
    base_url="https://openrouter.ai/api/v1",
    temperature=settings.TEMPERATURE,
)


# Response formatting instructions

RESPONSE_FORMAT_INSTRUCTIONS = """
STRICT MARKDOWN FORMATTING RULES:

CODE BLOCK RULES:
- Every multi-line code example MUST use fenced Markdown.
- Start code blocks with three backticks and language name.
- Example opening: ```python
- Example closing: three backticks.
- NEVER put an entire program inside single backticks.
- NEVER write "Copy code", "Python code", or "JavaScript code"
  as a separate label before a code block.
- NEVER use bold text as a replacement for a language label.

CORRECT FORMAT EXAMPLE:

Here is a Python example:

```python
def greet():
    print("Hello World")

greet()
```

Explanation:
- greet() defines a function.
- print() displays the message.

INCORRECT FORMATS:
- **python**Copy code
- `def greet(): print("Hello")`
- Code without fenced Markdown.

ADDITIONAL RULES:
- Keep explanations outside code blocks.
- Use appropriate language identifiers.
- Use headings and bullet points for readability.
- Do not include Markdown formatting inside code itself.
- Follow these rules for every programming answer.
"""



# Export model name for other modules
MODEL = settings.OPENROUTER_MODEL
