"""Sets up one calibration folder: pinned jinja checkout, venv with a green suite, task files. Usage: prepare.py DIR TASK."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO, COMMIT, TAG = "https://github.com/pallets/jinja.git", "dd4a8b5466d8790540c181590b14db4d4d889d57", "calib-base"
HERE = Path(__file__).resolve().parent


def run(*cmd: str, cwd: Path) -> str:
    """tags: run, command, subprocess, git, stdout, capture, folder, cwd, helper, check, shell, execute"""
    done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


def main(folder: Path, task: str) -> None:
    """tags: calibration, prepare, clone, git, checkout, commit, task, setup, folder, empty, benchmark, main, entry point"""
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        sys.exit("the folder must be empty")
    repo = folder / "jinja"
    run("git", "clone", "-q", REPO, str(repo), cwd=folder)
    run("git", "checkout", "-q", COMMIT, cwd=repo)
    run("git", "-c", "user.name=calib", "-c", "user.email=calib@example.com", "commit", "-q", "--allow-empty",
        "-m", "calibration base", cwd=repo)
    run("git", "tag", TAG, cwd=repo)
    run("py", "-3.12", "-m", "venv", str(folder / "venv"), cwd=folder)
    python = str(folder / "venv" / "Scripts" / "python.exe")
    run(python, "-m", "pip", "install", "-q", "-e", ".", "pytest==8.3.5", "trio", cwd=repo)
    shutil.copy(HERE / "tasks" / f"task{task}.md", folder / "TASK.md")
    shutil.copy(HERE / "tasks" / f"accept_task{task}.py", folder / "accept_task.py")
    print(run(python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={folder / 'bt'}", "tests", cwd=repo).splitlines()[-1])


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), sys.argv[2])
