
import ast
import json
import math
import operator

from langchain_core.tools import tool


# Only allow basic mathematical operations.
OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _calculator_error(error_type: str, message: str) -> str:
    """Return a structured JSON error payload for the chatbot."""
    return json.dumps(
        {
            "error": message,
            "error_type": error_type,
        },
        ensure_ascii=False,
    )


def safe_calculate(node: ast.AST) -> int | float:
    """Evaluate only permitted mathematical AST nodes."""

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(
            node.value, (int, float)
        ):
            raise ValueError("Only numeric values are allowed.")

        if not math.isfinite(node.value):
            raise ValueError("Only finite numeric values are allowed.")

        return node.value

    if isinstance(node, ast.BinOp):
        operation = OPERATORS.get(type(node.op))

        if operation is None:
            raise ValueError("Unsupported mathematical operation.")

        left = safe_calculate(node.left)
        right = safe_calculate(node.right)

        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent is too large.")

        result = operation(left, right)

        if isinstance(result, complex) or not isinstance(result, (int, float)):
            raise ValueError("Result must be a real number.")

        if not math.isfinite(result) or abs(result) > 1e100:
            raise ValueError("Result is too large.")

        return result

    if isinstance(node, ast.UnaryOp):
        operation = OPERATORS.get(type(node.op))

        if operation is None:
            raise ValueError("Unsupported unary operation.")

        result = operation(safe_calculate(node.operand))

        if not math.isfinite(result) or abs(result) > 1e100:
            raise ValueError("Result is too large.")

        return result

    raise ValueError("Invalid mathematical expression.")


@tool
def calculator(expression: str) -> str:
    """Calculate mathematical expressions using basic arithmetic.

    Supports addition, subtraction, multiplication, division,
    floor division, modulo, powers, and parentheses.
    """

    if not isinstance(expression, str):
        return _calculator_error(
            "invalid_input_type",
            "Expression must be a string.",
        )

    cleaned = expression.strip()
    if not cleaned or len(cleaned) > 200:
        return _calculator_error(
            "invalid_expression",
            "Expression must contain 1–200 characters.",
        )

    try:
        parsed = ast.parse(cleaned, mode="eval")

        if sum(1 for _ in ast.walk(parsed)) > 50:
            return _calculator_error(
                "expression_too_complex",
                "Expression is too complex.",
            )

        result = safe_calculate(parsed.body)

        return str(result)

    except ZeroDivisionError:
        return _calculator_error(
            "division_by_zero",
            "Division by zero is not allowed.",
        )
    except (SyntaxError, ValueError, OverflowError, TypeError) as error:
        return _calculator_error(
            "invalid_expression",
            f"Calculation failed: {error}",
        )
    except Exception:
        return _calculator_error(
            "execution_error",
            "An unexpected error occurred while evaluating the expression.",
        )
