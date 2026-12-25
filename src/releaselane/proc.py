"""Run untrusted build and app processes with a deadline, a bounded log and a clean environment.

Adapted from RDL TestBridge `patching._command` (process-group kill, tail-limited output).
New here: the allow-listed environment, long-running services and resource limits.
"""

from __future__ import annotations

import os
import re
import resource
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

LOG_LIMIT = 32_768
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PASS = ("PATH", "LANG", "LC_ALL", "TZ")


def clean_env(home: Path, **extra: str) -> dict[str, str]:
    """Only named variables reach generated code, so API keys in the platform's environment do not."""
    env = {k: os.environ[k] for k in _PASS if k in os.environ}
    return {**env, "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", **extra}


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (256 << 20, 256 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))


def tail(path: Path, limit: int = LOG_LIMIT) -> str:
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(max(0, size - limit))
        text = stream.read().decode("utf-8", errors="replace")
    return ("[앞부분 생략]\n" if size > limit else "") + _ANSI.sub("", text)


def kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


@dataclass
class Completed:
    returncode: int
    output: str
    ms: int

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run(argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> Completed:
    start = time.perf_counter()
    with tempfile.NamedTemporaryFile() as log:
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=_limits)
        try:
            code = process.wait(timeout=timeout)
            note = ""
        except subprocess.TimeoutExpired:
            code, note = 124, f"\n[{timeout:g}초 제한 초과로 중단]"
        finally:
            kill_group(process)
        return Completed(code, tail(Path(log.name)) + note, round((time.perf_counter() - start) * 1000))


@contextmanager
def service(argv: list[str], cwd: Path, env: dict[str, str], log: Path):
    """Run a background process for the duration of a block; its group never outlives the block."""
    with log.open("ab") as stream:
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stream,
                                   stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=_limits)
    try:
        yield process
    finally:
        kill_group(process)
