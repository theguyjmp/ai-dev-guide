"""Acceptance for calibration task 2 (run from jinja/ with its venv: pytest ..\\accept_task.py)."""
import pytest
from jinja2 import Environment
from jinja2.tests import TESTS

env = Environment()


def render(src, **kw):
    """tags: render, template, jinja, string, environment, acceptance test, helper, keywords, calibration, text output"""
    return env.from_string(src).render(**kw)


@pytest.mark.parametrize("expr,want", [
    ("5 is between(1, 10)", "True"), ("1 is between(1, 10)", "True"), ("10 is between(1, 10)", "True"),
    ("0 is between(1, 10)", "False"), ("11 is between(1, 10)", "False"),
    ("1 is between(1, 10, exclusive=true)", "False"), ("10 is between(1, 10, true)", "False"),
    ("5 is between(1, 10, exclusive=true)", "True"),
    ("2.5 is between(2, 3)", "True"), ("3.5 is between(2, 3)", "False"),
    ("'b' is between('a', 'c')", "True"), ("'d' is between('a', 'c')", "False"),
    ("3 is between(low=1, high=3)", "True"), ("3 is between(1, high=3, exclusive=true)", "False"),
    ("3 is not between(1, 2)", "True"), ("3 is not between(1, 5)", "False"),
    ("(2 is between(1, 3)) and (4 is between(3, 5))", "True"),
])
def test_between(expr, want):
    assert render("{{ %s }}" % expr) == want


def test_select_and_reject():
    assert render("{{ [0, 1, 2, 3, 4]|select('between', 1, 3)|list }}") == "[1, 2, 3]"
    assert render("{{ [0, 1, 2, 3, 4]|reject('between', 1, 3)|list }}") == "[0, 4]"
    assert render("{{ [0, 1, 2, 3]|select('between', 0, 3, exclusive=true)|list }}") == "[1, 2]"


def test_registered_and_direct():
    assert "between" in TESTS and Environment().tests["between"] is TESTS["between"]
    assert TESTS["between"](2, 1, 3) is True and TESTS["between"](3, 1, 3, exclusive=True) is False
