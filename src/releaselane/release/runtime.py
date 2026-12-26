"""Where a release runs. Two interchangeable runtimes: plain processes and Docker containers."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from .. import proc, toolchain, workspace
from ..matrix import runner, vehicle

RUNTIME_IMAGE = "releaselane-runtime:1"
LOG_LIMIT = 2_000_000  # bytes per bench log before it is cut back


def _alive(pid: int, tag: str) -> bool:
    try:
        return tag.encode() in Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return False


def _kill(pid: int, tag: str) -> None:
    """Kill a recorded process group, but only if it still is the process that was recorded."""
    if _alive(pid, tag):
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        for _ in range(50):
            if not _alive(pid, tag):
                break
            time.sleep(0.02)


def _tagged(mark: bytes, also: bytes = b"") -> list[int]:
    """PIDs whose environment carries the mark: finds children that outlived their group leader, and strays."""
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                environ = (entry / "environ").read_bytes()
            except OSError:
                continue
            if mark in environ and also in environ:
                found.append(int(entry.name))
    return found


def _kill_all(pids: list[int]) -> int:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return len(pids)


class ProcessRuntime:
    """Runs the bench's Databroker and the app as process groups. PIDs go to the ledger for recovery."""

    name = "process"

    def __init__(self, ledger, home: Path):
        self.ledger, self.home = ledger, Path(home)

    def _spawn(self, bench: str, role: str, argv: list[str], cwd: Path, env: dict, port: int) -> int:
        self.stop(bench, role)
        tag = f"LANE_PROC={bench}:{role}:{time.time_ns()}"
        log = self.home / bench / f"{role}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        key, value = tag.split("=", 1)
        if log.is_file() and log.stat().st_size > LOG_LIMIT:
            log.write_bytes(proc.tail(log, LOG_LIMIT // 4).encode())
        with log.open("ab") as stream:
            process = subprocess.Popen(argv, cwd=cwd, env={**env, key: value}, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        with self.ledger.write() as conn:
            conn.execute("INSERT OR REPLACE INTO processes VALUES(?,?,?,?,?)", (bench, role, process.pid, port, tag))
        return process.pid

    def stop(self, bench: str, role: str) -> None:
        row = self.ledger.one("SELECT pid, tag FROM processes WHERE bench=? AND role=?", (bench, role))
        if row:
            _kill(row["pid"], row["tag"])
            _kill_all(_tagged(row["tag"].encode() + b"\0"))  # a child that the leader left behind
            with self.ledger.write() as conn:
                conn.execute("DELETE FROM processes WHERE bench=? AND role=?", (bench, role))

    def reap(self, bench: str) -> int:
        """Kill processes of this bench that were started but never recorded (the server died in between)."""
        return _kill_all(_tagged(f"LANE_PROC={bench}:".encode(), str(self.home).encode()))

    def port(self, bench: str, role: str) -> int | None:
        row = self.ledger.one("SELECT pid, port, tag FROM processes WHERE bench=? AND role=?", (bench, role))
        return row["port"] if row and _alive(row["pid"], row["tag"]) else None

    def listening(self, bench: str, role: str) -> bool | None:
        """Whether the recorded process is the one holding its port. None when that cannot be told."""
        row = self.ledger.one("SELECT pid, port FROM processes WHERE bench=? AND role=?", (bench, role))
        return proc.listens(row["pid"], row["port"]) if row else False

    def log(self, bench: str, role: str) -> str:
        path = self.home / bench / f"{role}.log"
        return proc.tail(path, 6000) if path.is_file() else ""

    def start_vehicle(self, bench: str, environment: runner.Environment, state: dict) -> int:
        binary = toolchain.broker_binary(environment.broker)
        model, _ = toolchain.broker_model(environment.vss)
        port = runner.free_port()
        work = self.home / bench
        work.mkdir(parents=True, exist_ok=True)
        for attempt in range(3):
            pid = self._spawn(bench, "vehicle", [str(binary), "--insecure", "--address", "127.0.0.1", "--port", str(port),
                                                 "--vss", str(model)], work, proc.clean_env(work), port)
            try:
                _wait(port, owner=lambda pid=pid, port=port: proc.listens(pid, port))
                break
            except proc.PortTaken:  # another process got the port first: this broker is not the one answering
                if attempt == 2:
                    raise
                port = runner.free_port()
        signals, _ = vehicle.encode(state, environment.vss)
        runner.feed(port, signals, environment.vss)
        return port

    def start_app(self, bench: str, bundle: Path, language: str, vehicle_port: int) -> int:
        port = runner.free_port()
        argv = [sys.executable, "app.py"] if language == "python" else ["./app"]
        work = self.home / bench
        self._spawn(bench, "app", argv, bundle,
                    proc.clean_env(work, KUKSA_ADDRESS=f"127.0.0.1:{vehicle_port}", PORT=str(port)), port)
        return port

    def image(self, bundle: Path, digest: str, language: str) -> str:
        return digest


class DockerRuntime(ProcessRuntime):
    """The app runs as a container built from its verified bundle; the release records Docker's image ID."""

    name = "docker"

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("docker")) and subprocess.run(
            ["docker", "info"], capture_output=True, timeout=20).returncode == 0

    def ensure_base(self) -> None:
        if subprocess.run(["docker", "image", "inspect", RUNTIME_IMAGE], capture_output=True).returncode == 0:
            return
        argv = ["docker", "build", "-q", "-t", RUNTIME_IMAGE, "-f", str(workspace.ROOT / "docker/runtime.Dockerfile")]
        argv += network_args()
        done = subprocess.run([*argv, str(workspace.ROOT / "docker")], capture_output=True, timeout=900)
        if done.returncode:
            raise workspace.LaneError("기준 이미지 빌드 실패: " + done.stderr.decode(errors="replace")[-400:])

    def image(self, bundle: Path, digest: str, language: str) -> str:
        self.ensure_base()
        command = '["python", "app.py"]' if language == "python" else '["./app"]'
        dockerfile = (f"FROM {RUNTIME_IMAGE}\nCOPY --chown=10001:10001 . /app\n"
                      f'LABEL org.releaselane.bundle="{digest}"\nUSER 10001\nWORKDIR /app\nCMD {command}\n')
        done = subprocess.run(["docker", "build", "-q", "-f", "-", str(bundle)], input=dockerfile.encode(),
                              capture_output=True, timeout=300)
        if done.returncode:
            raise workspace.LaneError("이미지 빌드 실패: " + done.stderr.decode(errors="replace")[-500:])
        return done.stdout.decode().strip()

    def start_app(self, bench: str, bundle: Path, language: str, vehicle_port: int, image: str | None = None) -> int:
        port, name = runner.free_port(), f"lane-{bench}-app"
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        done = subprocess.run(
            ["docker", "run", "-d", "--name", name, "--network", "host", "--read-only", "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges", "--pids-limit", "64", "--memory", "256m",
             "-e", f"KUKSA_ADDRESS=127.0.0.1:{vehicle_port}", "-e", f"PORT={port}", image], capture_output=True, timeout=60)
        if done.returncode:
            raise workspace.LaneError("컨테이너 시작 실패: " + done.stderr.decode(errors="replace")[-500:])
        with self.ledger.write() as conn:
            conn.execute("INSERT OR REPLACE INTO processes VALUES(?,?,?,?,?)", (bench, "app", 0, port, name))
        return port

    def stop(self, bench: str, role: str) -> None:
        if role != "app":
            return super().stop(bench, role)
        subprocess.run(["docker", "rm", "-f", f"lane-{bench}-app"], capture_output=True, timeout=60)
        with self.ledger.write() as conn:
            conn.execute("DELETE FROM processes WHERE bench=? AND role='app'", (bench,))

    def port(self, bench: str, role: str) -> int | None:
        if role != "app":
            return super().port(bench, role)
        row = self.ledger.one("SELECT port, tag FROM processes WHERE bench=? AND role='app'", (bench,))
        if not row:
            return None
        state = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", row["tag"]], capture_output=True)
        return row["port"] if state.stdout.strip() == b"true" else None

    def listening(self, bench: str, role: str) -> bool | None:
        # The container's socket belongs to Docker, not to a process of ours. `docker run` itself fails on a taken port.
        return None if role == "app" else super().listening(bench, role)

    def log(self, bench: str, role: str) -> str:
        if role != "app":
            return super().log(bench, role)
        done = subprocess.run(["docker", "logs", "--tail", "80", f"lane-{bench}-app"], capture_output=True)
        return (done.stdout + done.stderr).decode(errors="replace")[-6000:]


def network_args() -> list[str]:
    """Extra `docker build` arguments for hosts behind a TLS-intercepting proxy. Empty elsewhere."""
    args = []
    if os.environ.get("HTTPS_PROXY"):
        args += ["--network", "host", "--build-arg", "HTTPS_PROXY", "--build-arg", "HTTP_PROXY", "--build-arg", "NO_PROXY"]
    bundle = os.environ.get("RELEASELANE_CA_BUNDLE")
    if bundle and Path(bundle).is_file():
        args += ["--secret", f"id=ca_bundle,src={bundle}"]
    return args


def _wait(port: int, timeout: float = 10, alive=None, owner=None) -> None:
    """Wait for the port to open. With `alive`, stop as soon as the process that should open it is gone.

    With `owner`, a port that answers but is held by some other process raises PortTaken instead of passing.
    """
    import socket

    end, checked = time.monotonic() + timeout, time.monotonic()
    while time.monotonic() < end:
        with socket.socket() as probe:
            probe.settimeout(0.2)
            answers = probe.connect_ex(("127.0.0.1", port)) == 0
        if answers:
            if owner is not None and owner() is False:
                raise proc.PortTaken(f"port {port} is held by another process")
            return
        if alive is not None and time.monotonic() - checked > 0.25:  # the check can cost a `docker inspect`
            checked = time.monotonic()
            if not alive():
                raise RuntimeError("프로세스가 포트를 열기 전에 종료되었습니다")
        time.sleep(0.03)
    raise RuntimeError(f"port {port} did not open")


def describe(runtime) -> dict:
    return {"name": runtime.name, "note": json.loads('{"process": "프로세스 그룹", "docker": "Docker 컨테이너"}')[runtime.name]}
