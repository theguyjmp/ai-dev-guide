from __future__ import annotations

import contextlib
import os


def chat_activity(chat_dir: str) -> float:
    """Newest write in the latest session (main transcript and subagents).

    tags: chat, activity, newest, write, mtime, session, transcript, jsonl, subagents, scan, timestamp, directory, latest
    """
    try:
        sessions = [e for e in os.scandir(chat_dir) if e.name.endswith(".jsonl")]
    except OSError:
        return 0.0
    if not sessions:
        return 0.0
    newest = max(sessions, key=lambda e: e.stat().st_mtime)
    best = newest.stat().st_mtime
    for root, _, files in os.walk(os.path.join(chat_dir, newest.name[:-len(".jsonl")])):
        for f in files:
            with contextlib.suppress(OSError):
                best = max(best, os.path.getmtime(os.path.join(root, f)))
    return best
