"""One verification run: patch → guard → build → version matrix → release decision → evidence."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path

from . import workspace
from .impact import analyze
from .matrix import build, runner
from .release import gate
from .repair import guard


def _canonical(value) -> bytes:
    # An app may answer with text that is not valid UTF-8 once decoded (lone surrogates); that must not stop a run.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace")


def evidence_digest(run: dict) -> str:
    """Binds an approval to what was verified: the artifact, the inputs and every observed result."""
    cells = [{k: c[k] for k in ("artifact", "env", "status", "stage", "checks")} for c in run["cells"]]
    return hashlib.sha256(_canonical({
        "case": run["case"]["id"], "patch": run["patch_sha256"], "artifact": run["candidate"]["digest"],
        "inputs": run["inputs"], "cells": cells, "required": run["required"],
        "violations": [[v["rule"], v["severity"], v["file"]] for v in run["violations"]],
        "decisions": {policy: verdict["decision"] for policy, verdict in sorted(run["gates"].items())}})).hexdigest()


def verify(case: workspace.Case, patch: str, environments: list[runner.Environment] | None = None,
           scenario_sets: tuple[str, ...] = ("develop", "holdout"), scenarios: list[dict] | None = None,
           keep: Path | None = None, on_progress=None) -> dict:
    """Run a candidate patch through the lane. Never raises for a bad patch: that is a result."""
    start = time.perf_counter()
    app = workspace.app(case.app)
    required = runner.required(case)
    origin = runner.Environment(case.from_vss, case.from_broker)
    environments = list(dict.fromkeys([origin, *required, *(environments or [])]))
    scenarios = scenarios if scenarios is not None else [s for name in scenario_sets for s in runner.scenarios(name)]
    notify = on_progress or (lambda *_: None)

    with tempfile.TemporaryDirectory(prefix="lane-run-") as name:
        work = Path(name)
        base = workspace.checkout(case, work / "base")
        candidate = work / "candidate"
        shutil.copytree(base, candidate)
        report = analyze.analyze(app, base, case.from_vss, case.to_vss, case.to_broker)
        apply_error = None
        try:
            workspace.apply_patch(candidate, patch)
        except workspace.LaneError as exc:
            apply_error = str(exc)
        user_patch = workspace.diff(candidate)
        notify("guard", None)
        violations = guard.check(app, base, candidate, report)
        if (candidate / workspace.MANIFEST).is_file():
            # The version pointer is mechanical, so the lane moves it. Which datapoints the app needs is not.
            workspace.set_contract(candidate, case.to_vss)
        normalized = workspace.diff(candidate)
        if apply_error:
            violations.insert(0, {"rule": "apply", "severity": "block", "file": "", "message": apply_error})

        notify("build", None)
        artifacts = [build.build(app, base, case.from_vss, "baseline", work / "b0"),
                     build.build(app, candidate, case.to_vss, "candidate", work / "b1")]
        notify("matrix", None)
        result = runner.run(app, artifacts, environments, scenarios,
                            on_cells=lambda cells: notify("cells", cells))
        candidate_dict = result["artifacts"][1]
        mine = [c for c in result["cells"] if c["artifact"] == "candidate"]
        try:
            declared = workspace.manifest(candidate)["paths"]
        except workspace.LaneError:
            declared = None
        ids = [e.id for e in required]
        strict = [e.id for e in required if e.vss == case.to_vss]  # legacy contracts may need legacy signals
        decisions = {p: gate.decide(p, candidate_dict, mine, violations, ids, declared, strict) for p in gate.POLICIES}
        if keep is not None and artifacts[1].runnable:
            shutil.copytree(artifacts[1].bundle, keep, dirs_exist_ok=True)
        after = {f: (candidate / f).read_text(errors="replace") for f in app.editable if (candidate / f).is_file()}

    run = {
        "case": case.as_dict(), "patch": normalized, "patch_sha256": hashlib.sha256(normalized.encode()).hexdigest(),
        "changed_lines": guard.changed_lines(user_patch), "files_after": after,
        "analysis": report, "violations": violations,
        "baseline": result["artifacts"][0], "candidate": candidate_dict, "environments": result["environments"],
        "required": ids, "origin": origin.id, "cells": result["cells"], "scenarios": result["scenarios"],
        "gate": decisions["lane"], "gates": decisions, "inputs": result["inputs"], "host": result["host"],
        "finished_at": result["finished_at"], "ms": round((time.perf_counter() - start) * 1000),
    }
    run["evidence_sha256"] = evidence_digest(run)
    return run
