"""Unit tests for the safe AST math checker."""

import pytest

from backend.stages.math_check import check_math_claim, safe_eval_expr


def test_safe_eval_basic_ops():
    assert safe_eval_expr("2 + 3 * 4") == 14.0
    assert safe_eval_expr("(10 + 5) / 3") == 5.0
    assert safe_eval_expr("sqrt(144)") == 12.0
    assert safe_eval_expr("1,000 + 250") == 1250.0


@pytest.mark.parametrize(
    "bad_expr",
    [
        "__import__('os').system('echo hi')",
        "(lambda: 1)()",
        "2 ** 5000",
        "10 / 0",
        "open('/etc/passwd')",
        "abs(x=1)",
    ],
)
def test_safe_eval_blocks_unsafe_expressions(bad_expr):
    with pytest.raises((ValueError, SyntaxError)):
        safe_eval_expr(bad_expr)


def test_percentage_correct_and_wrong():
    ok = check_math_claim("15% of 200 is 30.")
    assert ok.status == "correct"
    assert ok.computed_value == 30.0

    bad = check_math_claim("15% of 200 is 45.")
    assert bad.status == "error"
    assert bad.computed_value == 30.0
    assert bad.claimed_value == 45.0


def test_percentage_change():
    ok = check_math_claim("Revenue growing from $100 to $125 is a 25% increase.")
    assert ok.status == "correct"

    bad = check_math_claim("Dropping from 200 to 150 is a 40% decrease.")
    assert bad.status == "error"
    assert bad.computed_value == 25.0


def test_word_form_and_direct_equation():
    assert check_math_claim("The sum of 1,200 and 350 is 1,550.").status == "correct"
    assert check_math_claim("The product of 12 and 8 is 99.").status == "error"
    assert check_math_claim("7 × 8 = 56").status == "correct"
    assert check_math_claim("10 + 10 = 21").status == "error"


def test_non_math_sentence_skipped():
    assert check_math_claim("Paris is the capital of France.").status == "skipped"
