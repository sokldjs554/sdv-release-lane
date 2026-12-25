"""Write the recorded data the static demo replays: the same JSON the live API returns, executed once here."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__, catalog, pipeline, toolchain, workspace
from .contract import diff as contract_diff
from .contract import vss
from .impact import analyze
from .matrix import runner
from .release import gate


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text)


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _trim(run: dict) -> dict:
    """Keep every result and check; shorten only the raw logs."""
    for cell in run["cells"]:
        cell["log"] = cell.get("log", "")[-1500:]
        cell["broker_log"] = cell.get("broker_log", "")[-400:]
    for label in ("baseline", "candidate"):
        for stage in run[label]["stages"]:
            stage["log"] = stage["log"][-3000:]
    run.pop("files_after", None)
    return run


def release_story() -> dict:
    """Run one short release sequence for real and keep its history and ledger for the recorded demo."""
    from .lane import Lane

    with tempfile.TemporaryDirectory(prefix="lane-story-") as name:
        lane = Lane(name, "process")
        deployer, bench = lane.deployer, "bench"
        deployer.provision(bench, "5.1", "0.6.1", "operator")
        steps = []

        def ready(case: str, candidate: str) -> dict:
            run = lane.verify(case, lane.candidate_patch(case, candidate), actor="developer")
            deployer.approve(run["id"], "reviewer", run["evidence_sha256"])
            return run

        good = ready("C12", "reference")
        first = deployer.deploy(bench, good["id"], "req-0001", "operator")
        steps.append({"what": "기존·새 차량을 모두 지원하는 수정안을 VSS 5.1 차량에 배포", "release": first["id"], "state": first["state"]})
        again = deployer.deploy(bench, good["id"], "req-0001", "operator")
        steps.append({"what": "같은 요청 키로 다시 요청", "release": again["id"], "state": "replayed" if again["replayed"] else again["state"]})
        bad = ready("C12", "new-contract-only")
        try:
            deployer.deploy(bench, bad["id"], "req-0002", "operator")
        except workspace.LaneError as exc:
            steps.append({"what": "새 차량만 지원하는 수정안을 ReleaseLane 판정으로 배포 요청", "release": None, "state": f"refused: {exc}"})
        rolled = deployer.deploy(bench, bad["id"], "req-0003", "operator", policy="build_unit")
        steps.append({"what": "같은 수정안을 빌드+단위 테스트 판정으로 배포", "release": rolled["id"], "state": rolled["state"]})
        status = deployer.provision(bench, "6.0", "0.7.2", "operator")
        steps.append({"what": "차량을 VSS 6.0 · Databroker 0.7.2로 교체", "release": status["active"]["id"],
                      "state": "healthy" if status["health"]["ok"] else "unhealthy"})
        intact, count = lane.ledger.verify_chain()
        story = {"release": {"recorded_at": time.time(), "steps": steps, "bench": status, "releases": lane.ledger.releases(bench)},
                 "ledger": {"intact": intact, "events": count, "recent": lane.ledger.events(200)}}
        deployer.sleep(bench)
    return story


def export(out: Path, workers: int = 3, on_progress=print) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=workspace.ROOT, capture_output=True, text=True)
    meta = {"version": __version__, "mode": "recorded", "live": False, "runtime": "process", "recorded_at": time.time(),
            "commit": commit.stdout.strip() or None, "limits": {"environments": len(runner.ALL), "free_editing": False},
            "model": {"available": False, "name": None}, "policies": gate.LABELS, "apps": [],
            **catalog.toolchain_view()}
    _write(out / "meta.json", meta)

    lanes, jobs, pairs, targets = [], [], set(), set()
    for case in workspace.cases().values():
        data = catalog.base(case.id)
        report = data["analysis"]
        lanes.append({**catalog.lane_summary(case), "impact": report["impact"], "changes": len(report["changes"]),
                      "files": report["files"]})
        sources = {**catalog.patches(case.id), **catalog.recorded_proposals(case.id)}
        _write(out / "lanes" / f"{slug(case.id)}.json", {
            "lane": catalog.lane_summary(case), "analysis": report, "files": data["files"],
            "sources": [{k: v for k, v in s.items() if k != "patch"} for s in sources.values()],
            "editable": list(workspace.app(case.app).editable), "environments": [e.id for e in runner.ALL]})
        jobs.append((case, "none", ""))
        for key, source in sources.items():
            _write(out / "patches" / slug(case.id) / f"{slug(key)}.json", {"patch": source["patch"], "sha256": source["sha256"]})
            jobs.append((case, key, source["patch"]))
        pairs.add((case.from_vss, case.to_vss))
        targets.add((case.to_vss, case.to_broker))
    _write(out / "lanes.json", {"lanes": lanes})

    def one(job) -> None:
        case, key, patch = job
        run = pipeline.verify(case, patch, list(runner.ALL))
        _write(out / "runs" / slug(case.id) / f"{slug(key)}.json", {**_trim(run), "id": None, "approval": None, "stored": True})
        on_progress(f"{case.id} {key}: {run['gate']['decision']}")

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, jobs))

    for old, new in pairs:
        if old == new:
            continue
        changes = contract_diff.compare(vss.load(old), vss.load(new))
        counts: dict[str, int] = {}
        for change in changes:
            counts[f"{change.kind}:{change.impact}"] = counts.get(f"{change.kind}:{change.impact}", 0) + 1
        rows = sorted(changes, key=lambda c: ({"silent": 0, "loud": 1, "none": 2}[c.impact], c.before.path))
        _write(out / "contracts" / f"{old}-{new}.json", {
            "from": old, "to": new, "total": len(changes), "counts": counts, "matched": len(rows),
            "changes": [{k: v for k, v in c.as_dict().items() if k in ("path", "kind", "impact", "detail")} for c in rows]})
    for to_vss, broker in targets:
        _write(out / "fleet" / f"{to_vss}-{broker}.json", {"vss": to_vss, "broker": broker, "apps": analyze.fleet(to_vss, broker)})

    evidence = {}
    for path in sorted((workspace.ROOT / "evidence").glob("*.json")):
        evidence[path.stem] = json.loads(path.read_text())
    _write(out / "experiments.json", evidence)
    story = release_story()
    _write(out / "release.json", story["release"])
    _write(out / "ledger.json", story["ledger"])
    return {"lanes": len(lanes), "runs": len(jobs), "inputs": {v: toolchain.LOCK["vss"][v]["sha256"][:12] for v in toolchain.CONTRACTS}}
