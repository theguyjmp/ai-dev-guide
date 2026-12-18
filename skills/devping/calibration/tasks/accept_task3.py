"""Acceptance for calibration task 3 (run from jinja/ with its venv: pytest ..\\accept_task.py)."""
import asyncio

import pytest
from jinja2 import Environment

USERS = [
    {"city": "b", "n": 1}, {"city": "A", "n": 2}, {"city": "a", "n": 3}, {"city": "c", "n": 4},
    {"city": "B", "n": 5}, {"city": "c", "n": 7},
]
MISSING = USERS + [{"n": 6}]
SHOW = "{% for g in users|groupby('city'" + "{opts}" + ") %}{{ g.grouper }}={{ g.list|map(attribute='n')|join(',') }};{% endfor %}"


def render(env, opts):
    """tags: render, template, jinja, options, users, missing, replace, acceptance test, calibration, environment, text output"""
    users = MISSING if "z" in opts else USERS
    return env.from_string(SHOW.replace("{opts}", opts)).render(users=users)


def groups(text):
    """tags: split, groups, semicolon, text, parse, filter empty, string, helper, acceptance test, calibration, tokens"""
    return [g for g in text.split(";") if g]


@pytest.mark.parametrize("opts", ["", ", default='z'", ", case_sensitive=true", ", default='z', case_sensitive=true"])
def test_reverse_is_the_forward_order_reversed(opts):
    env = Environment()
    fwd = groups(render(env, opts))
    rev = groups(render(env, opts + ", reverse=true" if opts else ", reverse=true"))
    assert len(fwd) >= 3 and rev == fwd[::-1]


def test_reverse_false_is_unchanged():
    env = Environment()
    assert render(env, ", reverse=false") == render(env, "")


def test_items_keep_their_order_in_a_group():
    env = Environment()
    out = groups(render(env, ", case_sensitive=true, reverse=true"))
    assert "c=4,7" in out and out.index("c=4,7") < out.index("b=1")


def test_async_environment():
    env = Environment(enable_async=True)
    t = env.from_string(SHOW.replace("{opts}", ", reverse=true"))
    out = asyncio.run(t.render_async(users=USERS))
    assert groups(out) == groups(render(Environment(), ", reverse=true"))
    assert t.render(users=USERS) == out


def test_other_positions_still_work():
    env = Environment()
    assert render(env, ", 'z', true") == render(env, ", default='z', case_sensitive=true")
