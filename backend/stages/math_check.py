"""Stage 2a: Safe AST-based math checker (no LLM, never uses eval/exec)."""

from __future__ import annotations

import ast
import math
import operator
import re

from backend.schemas import MathCheckResult

_MAX_EXPONENT = 1000
_MAX_ABS_VALUE = 1e18

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS = {
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
}


def safe_eval_expr(expression: str) -> float:
    """Safely evaluate a basic arithmetic expression using Python's AST."""
    cleaned = expression.strip().replace(",", "").replace("$", "").replace("×", "*").replace("÷", "/")
    if not cleaned or len(cleaned) > 200:
        raise ValueError("Expression is empty or too long.")
    tree = ast.parse(cleaned, mode="eval")
    result = _eval_node(tree.body)
    if not math.isfinite(result) or abs(result) > _MAX_ABS_VALUE:
        raise ValueError("Result out of safe bounds.")
    return float(result)


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"Unsupported constant: {type(node.value).__name__}")
        return float(node.value)

    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_eval_node(node.operand)))

    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT or (abs(left) > 1e6 and abs(right) > 10):
                raise ValueError("Exponent exceeds safe limit.")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ValueError("Division by zero.")
        return float(_BIN_OPS[type(node.op)](left, right))

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCS:
            raise ValueError("Disallowed function call.")
        if node.keywords:
            raise ValueError("Keyword arguments are not allowed.")
        args = [_eval_node(arg) for arg in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))

    raise ValueError(f"Disallowed AST node: {type(node).__name__}")


def _parse_number(raw: str) -> float:
    return float(raw.replace(",", "").replace("$", "").strip())


def _is_close(claimed: float, computed: float, raw_claimed: str) -> bool:
    """Compare claimed and computed values allowing sensible rounding tolerance."""
    diff = abs(claimed - computed)
    if diff <= 1e-6:
        return True
    # Allow rounding to the number of decimal places shown in the claim.
    clean = raw_claimed.replace(",", "").replace("$", "").strip()
    if "." in clean:
        decimals = len(clean.split(".", 1)[1])
        tol = 0.51 * (10 ** (-decimals))
        if diff <= tol:
            return True
    # Small relative tolerance for financial/percentage phrasing (0.1%).
    scale = max(abs(computed), 1.0)
    return diff <= 0.001 * scale


_PERCENT_RE = re.compile(
    r"(\$?[\d,]+(?:\.\d+)?)\s*%\s+of\s+(\$?[\d,]+(?:\.\d+)?)\s*(?:is|equals|=)\s*(\$?-?[\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)

_EQUATION_RE = re.compile(
    r"(\(?\$?-?[\d,]+(?:\.\d+)?(?:\s*[\+\-\*/×÷\^]\s*\(?\$?-?[\d,]+(?:\.\d+)?\)?)+\)?)"
    r"\s*(?:=|equals|is equal to|is)\s*"
    r"(\$?-?[\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)

_SUM_DIFF_WORD_RE = re.compile(
    r"(?:the\s+)?(sum|product|difference)\s+of\s+(\$?-?[\d,]+(?:\.\d+)?)\s+and\s+(\$?-?[\d,]+(?:\.\d+)?)\s+(?:is|equals|=)\s+(\$?-?[\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)

_PCT_CHANGE_RE = re.compile(
    r"(?:from\s+)?(\$?[\d,]+(?:\.\d+)?)\s+to\s+(\$?[\d,]+(?:\.\d+)?)\s+is\s+(?:an?\s+)?([\d,]+(?:\.\d+)?)\s*%\s+(increase|decrease)",
    re.IGNORECASE,
)


def check_math_claim(text: str) -> MathCheckResult:
    """Extract and deterministically check arithmetic assertions inside a claim."""
    # 1. "15% of 200 is 30"
    m = _PERCENT_RE.search(text)
    if m:
        pct_raw, base_raw, claimed_raw = m.groups()
        expr = f"({pct_raw} / 100) * {base_raw}"
        return _build_result(expr, claimed_raw)

    # 2. "from 100 to 125 is a 25% increase"
    m = _PCT_CHANGE_RE.search(text)
    if m:
        old_raw, new_raw, claimed_raw, direction = m.groups()
        old_val = _parse_number(old_raw)
        if old_val == 0:
            return MathCheckResult(status="skipped", reason="Base value is zero.")
        expr = f"(({new_raw} - {old_raw}) / {old_raw}) * 100"
        if direction.lower() == "decrease":
            expr = f"(({old_raw} - {new_raw}) / {old_raw}) * 100"
        return _build_result(expr, claimed_raw)

    # 3. "the sum/product/difference of 12 and 8 is 20"
    m = _SUM_DIFF_WORD_RE.search(text)
    if m:
        kind, a_raw, b_raw, claimed_raw = m.groups()
        op = {"sum": "+", "product": "*", "difference": "-"}[kind.lower()]
        expr = f"{a_raw} {op} {b_raw}"
        return _build_result(expr, claimed_raw)

    # 4. Direct equation: "12 * 8 = 96" or "150 + 75 is 225"
    m = _EQUATION_RE.search(text)
    if m:
        lhs_raw, claimed_raw = m.groups()
        expr = lhs_raw.replace("^", "**")
        return _build_result(expr, claimed_raw)

    return MathCheckResult(status="skipped", reason="No deterministic arithmetic expression parsed.")


def _build_result(expression: str, claimed_raw: str) -> MathCheckResult:
    try:
        computed = safe_eval_expr(expression)
        claimed = _parse_number(claimed_raw)
    except (ValueError, SyntaxError) as exc:
        return MathCheckResult(status="skipped", expression=expression, reason=f"Could not evaluate: {exc}")

    if _is_close(claimed, computed, claimed_raw):
        return MathCheckResult(
            status="correct",
            expression=expression,
            claimed_value=claimed,
            computed_value=round(computed, 6),
            reason=f"Verified by AST evaluator: {expression} = {computed:g} (claimed {claimed:g}).",
        )
    return MathCheckResult(
        status="error",
        expression=expression,
        claimed_value=claimed,
        computed_value=round(computed, 6),
        reason=f"Math error: {expression} evaluates to {computed:g}, not {claimed:g}.",
    )
