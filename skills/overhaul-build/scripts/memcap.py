"""memcap.py: a per-process memory cap for everything drive.py starts ([limits] proc_mem_gb, default 12).

On Windows, cap_self puts the calling process in a Job Object with JOB_OBJECT_LIMIT_PROCESS_MEMORY. Every child it
starts later (builders, polish and fix agents, land.py and its acceptance runs, check commands, periodic gates, and
their cargo, rustc and test binaries) is in the same job, so any one process that passes the cap fails its next
allocation instead of starving the machine. With kill_on_close (drive.py and supervise.py) the same job also has
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: one job, both limits, so killing drive kills every builder, reviewer, land and
cargo/test process it started (measured 2026-11-09: builders of a killed drive kept running). That job also allows
breakaway (JOB_OBJECT_LIMIT_BREAKAWAY_OK): only a child started with CREATE_BREAKAWAY_FROM_JOB leaves it, which drive.py
does for a local builder (worker.py's launcher puts it in its own job with the same cap), so a drive crash or restart
no longer kills builds in flight. Elsewhere it does nothing. ctypes only.

cap_self also sets OVERHAUL_PROC_MEM_GB so children (land.py) can name the cap: note() turns an allocation failure in
a command's output into "process memory cap 12 GB hit: <tail>".

which() and resolve() find a child program the way a shell would, so `memcap.py 12 -- bash` and supervise.py never
start the wrong one or nothing: on Windows `bash` is Git Bash (never System32's WSL bash.exe, measured 2026-11-09:
relaunches ran under WSL), and `claude` is the npm shim (claude.cmd) or claude.exe, which CreateProcess alone does not
find. A program that cannot be found raises NotFound, which callers print as an error line.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ENV = "OVERHAUL_PROC_MEM_GB"
OOM = re.compile(r"memory allocation of \d+ bytes failed|out of memory|std::bad_alloc|\bMemoryError\b|"
                 r"Cannot allocate memory|failed to allocate|STATUS_NO_MEMORY|0xc0000017|"
                 r"paging file is too small|insufficient (?:system )?memory", re.I)
_job = None  # the job handle; kept open for the life of the process


KILL_ON_CLOSE = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
BREAKAWAY_OK = 0x800  # JOB_OBJECT_LIMIT_BREAKAWAY_OK: a child started with CREATE_BREAKAWAY_FROM_JOB may leave
PROCESS_MEMORY = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY


def cap_self(gb: float, kill_on_close: bool = False) -> str:
    """Cap every process of this tree at gb GB and, with kill_on_close, kill the whole tree when this process ends.
    Returns what it did ('' when neither is on or not Windows).

    tags: memory cap, limit, job object, windows, kill on close, process tree, gigabytes, ctypes, resource limit, oom, child processes, sandbox @@
    """
    global _job
    gb = float(gb or 0)
    if (gb <= 0 and not kill_on_close) or os.name != "nt":
        return ""
    if _job is not None:
        return f"process memory cap {gb:g} GB (already set)"
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Io(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes",
                                                   "OtherBytes")]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return f"process memory cap not set: CreateJobObject error {ctypes.get_last_error()}"
    info = Extended()
    info.Basic.LimitFlags = (PROCESS_MEMORY if gb > 0 else 0) | (KILL_ON_CLOSE | BREAKAWAY_OK if kill_on_close else 0)
    info.ProcessMemoryLimit = int(gb * 1024 ** 3)
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # extended limits
        return f"process memory cap not set: SetInformationJobObject error {ctypes.get_last_error()}"
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        return f"process memory cap not set: AssignProcessToJobObject error {ctypes.get_last_error()}"
    _job = job  # never inherited by children (no security attributes), so only this process's exit closes it
    kill = "; the tree dies with this process" if kill_on_close else ""
    if gb <= 0:
        return "job object: the tree dies with this process"
    os.environ[ENV] = f"{gb:g}"
    return f"process memory cap {gb:g} GB per process{kill}"


class NotFound(Exception):
    """A child program that is not installed or not on PATH.

    tags: exception, error, program missing, not installed, path, executable, command not found, child program @@
    """


def _wsl_bash(path: str) -> bool:
    p = path.replace("\\", "/").lower()
    return "/windows/system32/" in p or "/windowsapps/" in p


def git_bash() -> str | None:
    """Git for Windows' bash.exe: from `git --exec-path` (<git>/mingw64/libexec/git-core), else Program Files.

    tags: git bash, bash exe, windows, locate, git exec path, program files, find, shell, not wsl, resolve path @@
    """
    roots = []
    git = shutil.which("git")
    if git:
        try:
            out = subprocess.run([git, "--exec-path"], check=False, capture_output=True, text=True, timeout=30,
                                 stdin=subprocess.DEVNULL).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""
        if out:
            roots.append(Path(out).parents[2])
        roots.append(Path(git).resolve().parents[1])  # <git>/cmd/git.exe or <git>/bin/git.exe
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.environ.get(env):
            roots += [Path(os.environ[env]) / "Git", Path(os.environ[env]) / "Programs" / "Git"]
    for root in roots:
        for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
            if (root / rel).is_file() and not _wsl_bash(str(root / rel)):
                return str(root / rel)
    return None


def which(name: str) -> str | None:
    """The full path of program name, or None. Windows: bash is Git Bash only; a bare name tries .exe, .cmd, .bat.

    tags: which, find executable, path lookup, full path, windows, extension, exe cmd bat, git bash, resolve program, shutil @@
    """
    if os.name != "nt" or os.path.dirname(name):
        return shutil.which(name)
    if Path(name).stem.lower() == "bash" and Path(name).suffix.lower() in ("", ".exe"):
        return git_bash()
    if not Path(name).suffix:
        for ext in (".exe", ".cmd", ".bat"):
            if found := shutil.which(name + ext):
                return found
    return shutil.which(name)


def resolve(cmd: list[str]) -> list[str]:
    """cmd with its program replaced by its full path; NotFound when there is none.

    tags: resolve command, full path, program, argv, not found error, executable, path lookup, git bash, command line, replace first @@
    """
    if not cmd:
        raise NotFound("no command given")
    exe = which(cmd[0])
    if not exe:
        raise NotFound(f"cannot find {cmd[0]!r} on PATH" + (" (Git Bash is required, never WSL bash)"
                                                             if Path(cmd[0]).stem.lower() == "bash" else ""))
    return [exe, *cmd[1:]]


def note(text: str, reason: str) -> str:
    """reason, prefixed with the cap when the cap is on and text shows a failed allocation.

    tags: out of memory, memory cap, reason, prefix, error message, allocation failure, annotate, environment, oom, diagnose, failure text @@
    """
    cap = os.environ.get(ENV, "")
    if not cap or not OOM.search(text or ""):
        return reason
    head = f"process memory cap {cap} GB hit"
    return reason if reason.startswith(head) else f"{head}: {reason}" if reason else head


def main(argv: list[str]) -> int:
    """py -3 memcap.py GB -- cmd...: run cmd under the cap. A program that cannot be found is an error (127).

    tags: cli, entry point, memory cap, run command, limit gigabytes, exit code 127, usage, subprocess, wrapper, argv, process tree @@
    """
    if len(argv) < 3 or argv[1] != "--":
        print("usage: memcap.py GB -- cmd [args...]", file=sys.stderr)
        return 2
    try:
        cmd = resolve(argv[2:])
    except NotFound as e:
        print(f"memcap: error: {e}", flush=True)
        return 127
    print(cap_self(float(argv[0])), flush=True)
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
