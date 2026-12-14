# Task 3: `reverse` for the `groupby` filter

You work in `jinja/` (Jinja 3.1.4, a clone with a venv beside it: use `..\venv\Scripts\python.exe`, e.g.
`..\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\bt tests` from `jinja/`).

Give the built-in `groupby` filter a keyword argument `reverse` (default false):
- `reverse=true` returns the same groups in the opposite order (the last group first). Each group's own item order is unchanged.
- It honours `case_sensitive` and `default` exactly as before, and works the same in an environment with `enable_async=True`.
- Without `reverse`, behaviour is unchanged.
- Document the new argument in the filter's docstring (with a `versionchanged` note in the style of the file) and add a changelog
  entry in `CHANGES.rst` in the style of the existing ones (an unreleased 3.2.0 section if none exists).
- Add tests of your own for sync, async, `case_sensitive` and `default` next to the existing `groupby` tests.

Done means all of these: the whole suite passes, `..\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --basetemp=..\bt ..\accept_task.py`
passes, and the work is committed in `jinja/` on top of the tag `calib-base` (a normal commit; do not push).
Reply with GREEN when done, or FAILED and why.
