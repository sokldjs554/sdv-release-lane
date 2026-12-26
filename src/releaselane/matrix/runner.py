"""Run artifacts against real Databroker processes and compare them with the simulated vehicle."""

from __future__ import annotations

import http.client
import json
import math
import os
import platform
import socket
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .. import proc, toolchain, workspace
from ..contract import vss
from . import build as builder
from . import vehicle


@dataclass(frozen=True)
class Environment:
    vss: str
    broker: str

    @property
    def id(self) -> str:
        return f"vss{self.vss}+kdb{self.broker}"

    @classmethod
    def parse(cls, text: str) -> Environment:
        try:
            contract, broker = text.removeprefix("vss").split("+kdb")
        except ValueError:
            raise workspace.LaneError(f"환경 이름이 잘못되었습니다: {text}") from None
        if contract not in toolchain.CONTRACTS or broker not in toolchain.BROKERS:
            raise workspace.LaneError(f"지원하지 않는 버전 조합입니다: {text}")
        return cls(contract, broker)


os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "0")  # this process only spawns; it never forks gRPC state
ALL = tuple(Environment(v, b) for v in toolchain.CONTRACTS for b in toolchain.BROKERS)


def required(case: workspace.Case) -> list[Environment]:
    """Environments the candidate must pass before release."""
    target = [Environment(case.to_vss, case.to_broker)]
    if case.bridge:
        target.insert(0, Environment(case.from_vss, case.from_broker))
    return target


free_port = proc.free_port


def _wait_port(port: int, process, timeout: float) -> bool:
    """True once `process` listens on the port. Raises PortTaken when something else answers there instead."""
    end = time.monotonic() + timeout
    while time.monotonic() < end and process.poll() is None:
        with socket.socket() as probe:
            probe.settimeout(0.2)
            answers = probe.connect_ex(("127.0.0.1", port)) == 0
        if answers:
            if proc.listens(process.pid, port) is False:
                raise proc.PortTaken(f"port {port} is held by another process")
            return True
        time.sleep(0.03)
    return False


@contextmanager
def broker(environment: Environment, work: Path):
    """Start one Databroker with one VSS release. Yields (port, log path)."""
    binary, (model, _) = toolchain.broker_binary(environment.broker), toolchain.broker_model(environment.vss)
    log = work / "broker.log"
    for _attempt in range(3):  # another process may take the probed port first
        port = free_port()
        argv = [str(binary), "--insecure", "--address", "127.0.0.1", "--port", str(port), "--vss", str(model)]
        with proc.service(argv, work, proc.clean_env(work), log) as process:
            try:
                ready = _wait_port(port, process, 10)
            except proc.PortTaken:
                continue
            if ready:
                yield port, log
                return
    raise RuntimeError(f"Databroker {environment.broker} did not start: {proc.tail(log, 2000)}")


_FIELDS = {"boolean": "bool", "string": "string", "float": "float", "double": "double", "int64": "int64",
           "uint64": "uint64", **{f"int{n}": "int32" for n in (8, 16, 32)}, **{f"uint{n}": "uint32" for n in (8, 16, 32)}}


def feed(port: int, signals: dict[str, object], contract: str) -> None:
    """Publish current values in one kuksa.val.v1 Set call, the API all pinned brokers serve."""
    import grpc
    from kuksa.val.v1 import types_pb2, val_pb2, val_pb2_grpc

    known = vss.load(contract)
    updates = []
    for path, value in signals.items():
        point = types_pb2.Datapoint(**{_FIELDS[known[path].datatype]: value})
        updates.append(val_pb2.EntryUpdate(entry=types_pb2.DataEntry(path=path, value=point),
                                           fields=[types_pb2.FIELD_VALUE]))
    with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
        reply = val_pb2_grpc.VALStub(channel).Set(val_pb2.SetRequest(updates=updates), timeout=5)
    if reply.error.code or reply.errors:
        raise RuntimeError(f"Databroker rejected the scenario: {reply.error.message or reply.errors[0].error.message}")


def fetch(port: int, path: str, timeout: float = 6) -> tuple[int, dict]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, json.loads(response.read(65_536))
    finally:
        connection.close()


def _same(expected, actual, tolerance: float) -> bool:
    if expected is None or isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    return (isinstance(actual, (int, float)) and math.isfinite(actual)
            and abs(actual - expected) <= tolerance + 1e-6)


def compare(app: workspace.App, scenario: str, carried: dict, status: int, body: dict) -> list[dict]:
    checks = []
    for name, rule in app.view.items():
        if rule["truth"] not in carried:
            continue
        expected = carried[rule["truth"]]
        answered = status == 200 and isinstance(body, dict)  # an app can answer 200 with null or a number
        actual = body.get(name) if answered else None
        ok = answered and name in body and _same(expected, actual, rule["tolerance"])
        checks.append({"scenario": scenario, "field": name, "expected": expected, "actual": actual, "ok": ok})
    return checks


def _events(log: str) -> list[dict]:
    events = []
    for line in log.splitlines():
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def _probe(app, artifact, port: int, log: Path, environment: Environment, scenarios: list[dict], publish) -> dict:
    """One matrix cell. `publish` feeds a scenario to the shared broker."""
    cell = {"artifact": artifact.label, "env": environment.id, "status": "pass", "stage": None, "checks": [],
            "error": None, "responses": []}

    def fail(stage: str, error: dict | None = None) -> None:
        cell["status"], cell["stage"] = "fail", cell["stage"] or stage
        cell["error"] = cell["error"] or error

    for name in ("no-data", *[s["id"] for s in scenarios]):
        carried = publish(name)
        try:
            status, body = fetch(port, "/view")
        except (OSError, ValueError, http.client.HTTPException) as exc:
            fail("service", {"kind": "no_response", "message": f"{type(exc).__name__}: {exc}"})
            break
        cell["responses"].append({"scenario": name, "status": status, "body": body})
        if name == "no-data":
            invented = status == 200 and isinstance(body, dict) and any(v is not None for v in body.values())
            cell["checks"].append({"scenario": name, "field": "(응답)", "expected": "값 없음을 알림",
                                   "actual": f"HTTP {status}", "ok": not invented})
            if invented:
                fail("degraded", {"kind": "invented_value", "message": "차량 값이 없는데 정상 값처럼 응답함"})
            continue
        checks = compare(app, name, carried, status, body)
        cell["checks"] += checks
        if status != 200:
            fail("service", (body.get("error") if isinstance(body, dict) else None) or {"kind": f"http_{status}"})
        elif not all(c["ok"] for c in checks):
            fail("behaviour", {"kind": "wrong_value"})
    text = proc.tail(log)
    cell["log"] = text[-6000:]
    cell["reads"] = sorted({e["path"] for e in _events(text) if e.get("event") in ("read", "read_failed") and "path" in e})
    return cell


def run_environment(app, artifacts, environment: Environment, scenarios: list[dict]) -> list[dict]:
    """All artifacts share one broker, so every row of a column sees exactly the same vehicle."""
    cells = []
    with tempfile.TemporaryDirectory(prefix="lane-env-") as name:
        work = Path(name)
        blocked = [a for a in artifacts if not a.runnable]
        ready = [a for a in artifacts if a.runnable]
        cells += [{"artifact": a.label, "env": environment.id, "status": "blocked", "stage": "build", "checks": [],
                   "error": {"kind": "build"}, "responses": [], "log": "", "reads": []} for a in blocked]
        for artifact in ready:
            # A fresh broker per artifact keeps the no-data check honest: values cannot be unset.
            home = work / f"a{len(cells)}"
            home.mkdir()
            with broker(environment, home) as (port, broker_log):
                log = home / "app.log"
                states = {s["id"]: s for s in scenarios}

                def publish(scenario: str, states=states, port=port) -> dict:
                    if scenario == "no-data":
                        return {}
                    signals, carried = vehicle.encode(states[scenario], environment.vss)
                    feed(port, signals, environment.vss)
                    return carried

                for attempt in range(3):  # a port taken by another process is not the app's failure: try another
                    app_port = free_port()
                    env = proc.clean_env(home, KUKSA_ADDRESS=f"127.0.0.1:{port}", PORT=str(app_port))
                    with proc.service(artifact.argv, artifact.bundle, env, log) as process:
                        try:
                            started = _wait_port(app_port, process, 15)
                        except proc.PortTaken:
                            if attempt < 2:
                                continue
                            started = False
                        if started:
                            cell = _probe(app, artifact, app_port, log, environment, scenarios, publish)
                        else:
                            cell = {"artifact": artifact.label, "env": environment.id, "status": "fail", "stage": "start",
                                    "checks": [], "error": {"kind": "start"}, "responses": [], "log": proc.tail(log),
                                    "reads": []}
                    break
                cell["broker_log"] = proc.tail(broker_log, 2500)
            cells.append(cell)
    return cells


def run(app: workspace.App, artifacts: list[builder.Artifact], environments: list[Environment], scenarios: list[dict],
        workers: int = 4, on_cells=None) -> dict:
    start = time.perf_counter()
    cells: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for batch in pool.map(lambda e: run_environment(app, artifacts, e, scenarios), environments):
            cells += batch
            if on_cells:
                on_cells(batch)
    return {
        "app": app.name, "artifacts": [a.as_dict() for a in artifacts],
        "environments": [{"id": e.id, "vss": e.vss, "broker": e.broker} for e in environments], "cells": cells,
        "scenarios": [s["id"] for s in scenarios], "ms": round((time.perf_counter() - start) * 1000),
        "inputs": {"vss": {e.vss: toolchain.LOCK["vss"][e.vss]["sha256"] for e in environments},
                   "broker": {e.broker: toolchain.LOCK["broker"][e.broker]["sha256"] for e in environments}},
        "host": {"platform": platform.platform(), "python": platform.python_version(), "compiler": builder.compiler(),
                 "revision": workspace.revision()},
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def scenarios(which: str) -> list[dict]:
    return json.loads((workspace.ROOT / "corpus/scenarios.json").read_text())[which]
