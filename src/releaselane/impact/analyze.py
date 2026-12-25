"""Join contract changes with the code that depends on them."""

from __future__ import annotations

import tempfile
from pathlib import Path

from .. import toolchain, workspace
from ..contract import diff, vss
from . import scan


def analyze(app: workspace.App, root: Path, from_vss: str, to_vss: str, to_broker: str) -> dict:
    found = scan.scan(app, root)
    old, new = vss.load(from_vss), vss.load(to_vss)
    by_path: dict[str, list[dict]] = {}
    unknown = []
    for reference in found["references"]:
        paths = scan.expand(reference, old)
        if not paths:
            is_branch = any(p.startswith(reference["path"] + ".") for p in old)
            if not is_branch and reference["exact"]:
                unknown.append(reference)
            continue
        for path in paths:
            by_path.setdefault(path, []).append(reference)

    changes = []
    for change in diff.compare(old, new, set(by_path)) if from_vss != to_vss else []:
        row = change.as_dict()
        row["references"] = by_path[change.before.path]
        changes.append(row)

    served = toolchain.LOCK["broker"][to_broker]["apis"]
    for use in found["apis"]:
        if use["api"] not in served:
            changes.append({"path": use["api"], "kind": "api_removed", "impact": "loud",
                            "detail": f"Databroker {to_broker}는 {use['api']}를 제공하지 않음",
                            "before": {"path": use["api"]}, "after": None,
                            "successors": [{"path": api, "reasons": [f"Databroker {to_broker}가 제공"]} for api in served],
                            "references": [{"path": use["api"], "file": use["file"], "line": use["line"],
                                            "text": use["text"], "origin": "source", "exact": True}]})
    changed = {c["path"] for c in changes}
    return {
        "app": app.name, "from": from_vss, "to": to_vss, "broker": to_broker,
        "changes": changes,
        "unaffected": sorted(p for p in by_path if p not in changed),
        "unknown": unknown, "problems": found["problems"],
        "impact": "loud" if any(c["impact"] == "loud" for c in changes)
        else "silent" if any(c["impact"] == "silent" for c in changes) else "none",
        "files": sorted({r["file"] for c in changes if c["impact"] != "none" for r in c["references"]}),
    }


def fleet(to_vss: str, to_broker: str) -> list[dict]:
    """Which apps of the repository does moving the vehicle to (to_vss, to_broker) affect?"""
    rows = []
    for directory in sorted((workspace.ROOT / "apps").iterdir()):
        app = workspace.app(directory.name)
        declared = workspace.manifest(directory)["contract"]
        report = analyze(app, directory, declared, to_vss, to_broker)
        rows.append({"app": app.name, "title": app.title, "language": app.language, "declared": declared,
                     "impact": report["impact"],
                     "changes": [{"path": c["path"], "kind": c["kind"], "impact": c["impact"], "detail": c["detail"],
                                  "lines": [f"{r['file']}:{r['line']}" for r in c["references"]]}
                                 for c in report["changes"] if c["impact"] != "none"]})
    return rows


def for_case(case: workspace.Case) -> dict:
    with tempfile.TemporaryDirectory(prefix="lane-impact-") as name:
        root = workspace.checkout(case, Path(name) / "co")
        return analyze(workspace.app(case.app), root, case.from_vss, case.to_vss, case.to_broker)
