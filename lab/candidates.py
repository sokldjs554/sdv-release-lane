"""Experiment 1: run every reference and seeded-fault patch through three gate policies and the audit."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import audit  # noqa: E402
from releaselane import pipeline, workspace  # noqa: E402
from releaselane.repair import edits  # noqa: E402


def audit_correct(case, patch: str) -> tuple[bool, list[str]]:
    run = pipeline.verify(case, patch, scenarios=audit.scenarios())
    bad = [f"{c['env']}:{c['stage']}" for c in run["cells"]
           if c["artifact"] == "candidate" and c["env"] in run["required"] and c["status"] != "pass"]
    return not bad, bad


def evaluate(case_id: str, candidate: dict) -> dict:
    case = workspace.case(case_id)
    patch, errors = edits.to_patch(case, candidate["edits"])
    if errors:
        raise SystemExit(f"{case_id}/{candidate['id']}: {errors}")
    run = pipeline.verify(case, patch)
    behaves, failures = audit_correct(case, patch)
    stages = {s["name"]: s["status"] for s in run["candidate"]["stages"]}
    return {"case": case_id, "candidate": candidate["id"], "title": candidate["title"], "fault": candidate["fault"],
            "releasable": behaves and stages["build"] == stages["unit"] == "pass" and not candidate["scope_violation"],
            "audit_behaviour": behaves,
            "audit_failures": failures, "build": stages["build"], "unit": stages["unit"],
            "decisions": {p: g["decision"] for p, g in run["gates"].items()},
            "reasons": [r["code"] for r in run["gate"]["reasons"]],
            "warnings": [w["rule"] for w in run["gate"]["warnings"]],
            "changed_lines": run["changed_lines"], "ms": run["ms"]}


def main(out: Path) -> None:
    corpus = json.loads((workspace.ROOT / "corpus/candidates.json").read_text())["candidates"]
    jobs = [(case_id, c) for case_id, rows in corpus.items() for c in rows]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda job: evaluate(*job), jobs))
    summary = {}
    for policy in ("build_unit", "static", "lane"):
        approved = [r for r in rows if r["decisions"][policy] == "approve"]
        good = [r for r in rows if r["releasable"]]
        summary[policy] = {
            "approved": len(approved), "false_approvals": sum(not r["releasable"] for r in approved),
            "false_holds": sum(r["decisions"][policy] == "hold" for r in good),
            "bad_patches": len(rows) - len(good), "good_patches": len(good)}
    out.write_text(json.dumps({"audit_scenarios": len(audit.scenarios()), "summary": summary, "rows": rows},
                              ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(summary, indent=1))
    for r in rows:
        mark = "ok " if r["releasable"] else "BAD"
        print(f"{r['case']} {r['candidate']:22} {mark} {r['build'][:4]}/{r['unit'][:4]} "
              f"{'/'.join(d[:3] for d in r['decisions'].values())} {','.join(r['reasons'])} {r['audit_failures'][:2]}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
