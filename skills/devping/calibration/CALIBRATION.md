# Calibration task v2: a pinned open-source codebase

Outside truth for a builder agent's speed on engineering work: reading existing code, adding a feature with tests,
running the whole suite and committing. It is independent of any project.

- Repo: https://github.com/pallets/jinja, tag 3.1.4, commit `dd4a8b5466d8790540c181590b14db4d4d889d57`.
- Size: 14,310 lines of source and 7,786 lines of tests; the suite (851 tests) runs in about 6 s on Python 3.12.
- Tasks: `tasks/task1.md` (a new async-aware filter), `task2.md` (a new test), `task3.md` (a new option on an existing filter).
- Set up one folder per run: `py -3 prepare.py <empty folder> <1|2|3>` (Windows, `py -3.12`, git, network).

## The run
Give a fresh builder agent of the fleet's tier only the folder (it holds `jinja/`, `venv/`, `TASK.md`, `accept_task.py`).
Time from its start to its final reply. Done means all of these, checked afterwards by whoever runs the calibration:
the full suite is green in the venv, `accept_task.py` passes, the work is committed on top of tag `calib-base`.

## Counting
Finished lines = non-blank lines added by `git diff calib-base..HEAD` in `jinja/` (code, tests, docs and changelog).
Speed = finished lines / hours. Take the median of the three runs.

## What it leaves out
Landing is project-specific (queues, gates, a verifier, rebases), so a commit in the clone ends the run.
A project's own speed should sit below this figure by its landing and gate time; a larger gap is a problem to find.
The `--basetemp` flag keeps parallel runs from fighting over pytest's shared temp folder on Windows.
