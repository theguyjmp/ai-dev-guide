"""Acceptance for calibration task 1 (run from jinja/ with its venv: pytest ..\\accept_task.py)."""
import asyncio

from jinja2 import Environment
from jinja2.filters import FILTERS

env = Environment()


def render(src, **kw):
    """tags: render, template, jinja, string, environment, acceptance test, helper, keywords, calibration, text output"""
    return env.from_string(src).render(**kw)


def test_drops_none():
    assert render("{{ x|compact }}", x=[1, None, 0, "", 2]) == "[1, 0, '', 2]"


def test_drops_undefined():
    assert render("{{ [1, nothing_here, 2]|compact }}") == "[1, 2]"


def test_falsy():
    assert render("{{ [1, none, 0, '', [], 2, nothing_here]|compact(falsy=true) }}") == "[1, 2]"


def test_generator_and_order():
    assert render("{{ x|compact }}", x=iter([None, 3, None, 1, 2])) == "[3, 1, 2]"


def test_returns_list():
    assert render("{{ x|compact is sequence }}|{{ x|compact|length }}", x=(1, None)) == "True|1"


def test_registered():
    assert "compact" in FILTERS and Environment().filters["compact"] is FILTERS["compact"]


def test_async():
    aenv = Environment(enable_async=True)

    async def gen():
        for v in (None, 5, 0, None, 6):
            yield v

    t = aenv.from_string("{{ x|compact }}|{{ x2|compact(falsy=true) }}")
    assert asyncio.run(t.render_async(x=gen(), x2=gen())) == "[5, 0, 6]|[5, 6]"
    assert aenv.from_string("{{ x|compact }}").render(x=[None, 1]) == "[1]"
