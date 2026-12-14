# Task 2: a `between` test

You work in `jinja/` (Jinja 3.1.4, a clone with a venv beside it: use `..\venv\Scripts\python.exe`, e.g.
`..\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\bt tests` from `jinja/`).

Add a built-in template test `between`, used as `{{ 5 is between(1, 10) }}`:
- Signature `test_between(value, low, high, exclusive=False)`. It is true when `low <= value <= high` by Python comparison.
- With `exclusive=true` both ends are excluded: `low < value < high`.
- It works for ints, floats and strings, with positional or keyword arguments (`between(low=1, high=3)`),
  with `is not`, and as a `select`/`reject` filter test: `items|select('between', 1, 3)`.
- It is registered in the built-in tests table like the others and listed in the documentation of built-in tests.
- Add a changelog entry in `CHANGES.rst` in the style of the existing ones (an unreleased 3.2.0 section if none exists).
- Add tests of your own next to the existing tests for built-in tests.

Done means all of these: the whole suite passes, `..\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\bt ..\accept_task.py`
passes, and the work is committed in `jinja/` on top of the tag `calib-base` (a normal commit; do not push).
Reply with GREEN when done, or FAILED and why.
