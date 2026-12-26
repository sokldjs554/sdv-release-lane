"""Run untrusted build and app processes with a deadline, a bounded log and a clean environment.

Adapted from RDL TestBridge `patching._command` (process-group kill, tail-limited output).
New here: the allow-listed environment, long-running services and resource limits.
"""

from __future__ import annotations

import os
import re
import resource
import signal
import socket
import subprocess
import tempfile
import threading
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


class PortTaken(RuntimeError):
    """The port answers, but the process listening on it is not the one that was started for it."""


_issued: dict[int, float] = {}
_issued_lock = threading.Lock()


def free_port() -> int:
    """A local port that is free now and that this process has not handed out in the last two minutes.

    The kernel may return the same port to two callers when the first has not bound it yet. Two brokers started in
    parallel then share a number: one fails to bind and its caller talks to the other one's vehicle. Remembering what
    was handed out closes that inside this process; `listens` covers other processes on the machine.
    """
    with _issued_lock:
        now = time.monotonic()
        for port in [port for port, at in _issued.items() if now - at > 120]:
            del _issued[port]
        for _ in range(200):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            if port not in _issued:
                _issued[port] = now
                return port
    raise RuntimeError("no free local port")


def _family(pid: int) -> set[int]:
    found, queue = {pid}, [pid]
    while queue:
        current = queue.pop()
        for task in Path(f"/proc/{current}/task").glob("*/children"):
            for child in map(int, task.read_text().split()):
                if child not in found:
                    found.add(child)
                    queue.append(child)
    return found


def listens(pid: int, port: int) -> bool | None:
    """Whether the process `pid`, or one it started, holds the listening socket on `port`. None when it cannot be told."""
    try:
        inodes = set()
        for table in ("/proc/net/tcp", "/proc/net/tcp6"):
            if not Path(table).is_file():
                continue
            for line in Path(table).read_text().splitlines()[1:]:
                fields = line.split()
                if fields[3] == "0A" and int(fields[1].rsplit(":", 1)[1], 16) == port:
                    inodes.add(fields[9])
        if not inodes:
            return False
        for member in _family(pid):
            for fd in Path(f"/proc/{member}/fd").iterdir():
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                if target.startswith("socket:[") and target[8:-1] in inodes:
                    return True
        return False
    except (OSError, ValueError, IndexError):
        return None
