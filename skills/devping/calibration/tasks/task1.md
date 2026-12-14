# Task 1: a `compact` filter

You work in `jinja/` (Jinja 3.1.4, a clone with a venv beside it: use `..\venv\Scripts\python.exe`, e.g.
`..\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\bt tests` from `jinja/`).

Add a built-in template filter `compact`:
- `{{ items|compact }}` returns a list of the items without any `None` and without any `jinja2.Undefined` value, in order.
- `compact(falsy=true)` drops every falsy item instead (`0`, `""`, `[]`, `None`, undefined ...).
- It takes any iterable, a generator included, and in an environment with `enable_async=True` also an async iterable,
  exactly as the other built-in filters that consume iterables do.
- It is registered under the name `compact` like every built-in filter, and listed in the documentation of built-in filters.
- Add a changelog entry in `CHANGES.rst` in the style of the existing ones (an unreleased 3.2.0 section if none exists).
- Add tests of your own for sync, async, `falsy`, generators and the registration, next to the existing filter tests.

Done means all of these: the whole suite passes, `..\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\bt ..\accept_task.py`
passes, and the work is committed in `jinja/` on top of the tag `calib-base` (a normal commit; do not push).
Reply with GREEN when done, or FAILED and why.
