"""What a lane offers before anything runs: its change analysis, starting files and prepared patches."""

from __future__ import annotations

import hashlib
import json
import tempfile
from functools import lru_cache
from pathlib import Path

from . import toolchain, workspace
from .impact import analyze
from .matrix import runner
from .repair import edits


@lru_cache
def _candidates() -> dict:
    return json.loads((workspace.ROOT / "corpus/candidates.json").read_text())["candidates"]


def lane_summary(case: workspace.Case) -> dict:
    app = workspace.app(case.app)
    return {"id": case.id, "app": case.app, "app_title": app.title, "language": app.language, "title": case.title,
            "trap": case.trap, "from": {"vss": case.from_vss, "broker": case.from_broker},
            "to": {"vss": case.to_vss, "broker": case.to_broker}, "bridge": case.bridge,
            "prepared": case.id in workspace.cases(), "origin": runner.Environment(case.from_vss, case.from_broker).id,
            "required": [e.id for e in runner.required(case)]}


@lru_cache(maxsize=256)
def base(case_id: str) -> dict:
    """Starting files and the impact analysis of a lane."""
    case = workspace.case(case_id)
    app = workspace.app(case.app)
    with tempfile.TemporaryDirectory(prefix="lane-base-") as name:
        root = workspace.checkout(case, Path(name) / "co")
        report = analyze.analyze(app, root, case.from_vss, case.to_vss, case.to_broker)
        files = {f: (root / f).read_text() for f in app.editable if (root / f).is_file()}
    return {"analysis": report, "files": files}


@lru_cache(maxsize=256)
def patches(case_id: str) -> dict[str, dict]:
    """Prepared patches that apply to this lane's starting source, keyed by `CASE/candidate`."""
    case = workspace.case(case_id)
    found: dict[str, dict] = {}
    seen: set[str] = set()
    ordered = sorted(workspace.cases().values(), key=lambda row: row.id != case_id)  # the lane's own case first
    for row in ordered:
        if (row.app, row.overlay, row.from_vss) != (case.app, case.overlay, case.from_vss):
            continue
        for candidate in _candidates().get(row.id, []):
            patch, errors = edits.to_patch(case, candidate["edits"])
            digest = hashlib.sha256(patch.encode()).hexdigest()
            if errors or digest in seen:
                continue
            seen.add(digest)
            found[f"{row.id}/{candidate['id']}"] = {
                "id": f"{row.id}/{candidate['id']}", "title": candidate["title"], "seeded_fault": candidate["fault"],
                "written_for": row.id, "patch": patch, "sha256": digest, "kind": "catalog"}
    return found


@lru_cache(maxsize=16)
def _record(path: Path, stamp: int) -> dict:
    return json.loads(path.read_text())


def recorded_proposals(case_id: str) -> dict[str, dict]:
    """Model proposals kept from earlier experiment runs. They are shown as recordings, never as live output."""
    found: dict[str, dict] = {}
    for path in sorted((workspace.ROOT / "evidence").glob("repair-*.json")):
        data = _record(path, path.stat().st_mtime_ns)
        for run in data["runs"]:
            if run["case"] != case_id:
                continue
            for attempt in run["attempts"]:
                if attempt["error"] or attempt["apply_errors"] or not attempt["patch"] or attempt.get("repeat"):
                    continue
                key = f"{path.stem}/{run['arm']}/{attempt['attempt']}"
                found[key] = {"id": key, "kind": "recorded_proposal", "model": data["model"], "arm": run["arm"],
                              "attempt": attempt["attempt"], "title": attempt["explanation"][:200],
                              "patch": attempt["patch"], "sha256": hashlib.sha256(attempt["patch"].encode()).hexdigest(),
                              "ms": attempt["ms"], "recorded_in": path.name}
    return found


def toolchain_view() -> dict:
    return {"contracts": [{"version": v, "sha256": toolchain.LOCK["vss"][v]["sha256"]} for v in toolchain.CONTRACTS],
            "brokers": [{"version": b, "sha256": toolchain.LOCK["broker"][b]["sha256"],
                         "apis": toolchain.LOCK["broker"][b]["apis"]} for b in toolchain.BROKERS]}
