"""Experiment 2: let a model repair every case, then judge each proposal with the three gates and the audit.

One run of the feedback loop yields two arms: its first attempt is exactly the single-shot proposal
(same prompt, temperature 0), its last attempt is the loop's result. A separate `blind` run omits the
contract analysis. Results are appended after every case, so an interrupted run resumes.

    python lab/repair.py OUT.json --url http://127.0.0.1:18084/v1 --model qwen3-4b-instruct [--key-env NAME]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).parent))
import audit  # noqa: E402
from releaselane import pipeline, workspace  # noqa: E402
from releaselane.repair import llm, loop  # noqa: E402


def judge(case, patch: str) -> dict:
    run = pipeline.verify(case, patch)
    audited = pipeline.verify(case, patch, scenarios=audit.scenarios())
    bad = [f"{c['env']}:{c['stage']}" for c in audited["cells"]
           if c["artifact"] == "candidate" and c["env"] in audited["required"] and c["status"] != "pass"]
    stages = {s["name"]: s["status"] for s in run["candidate"]["stages"]}
    return {"build": stages["build"], "unit": stages["unit"], "correct": not bad, "audit_failures": bad,
            "decisions": {p: g["decision"] for p, g in run["gates"].items()},
            "reasons": [r["code"] for r in run["gate"]["reasons"]],
            "guard": [v["rule"] for v in run["violations"]], "changed_lines": run["changed_lines"]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--key-env")
    parser.add_argument("--arms", default="loop,blind")
    parser.add_argument("--cases", default=",".join(workspace.cases()))
    parser.add_argument("--budget-usd", type=float, default=2.0)
    parser.add_argument("--price", help="USD per million tokens as INPUT,OUTPUT, from the provider's price list")
    parser.add_argument("--body", default="{}", help="JSON request fields to replace; null drops a field")
    args = parser.parse_args()
    local = urlsplit(args.url).hostname in ("127.0.0.1", "localhost", "::1")
    if args.price:
        llm.PRICES[args.model] = tuple(float(x) for x in args.price.split(","))
    elif not local:
        raise SystemExit("--price is required for a hosted model, so that cost and the budget cap mean something")
    model = llm.OpenAICompatible(args.url, args.model, os.environ.get(args.key_env) if args.key_env else None,
                                 overrides=json.loads(args.body))
    fresh = {"model": args.model, "local": local, "usd_per_million_tokens": llm.PRICES.get(args.model),
             "request_overrides": json.loads(args.body), "runs": []}
    data = json.loads(args.out.read_text()) if args.out.is_file() else fresh
    done = {(r["case"], r["arm"]) for r in data["runs"]}
    for arm in args.arms.split(","):
        for case_id in args.cases.split(","):
            if (case_id, arm) in done:
                continue
            spent = sum(r["usd"] for r in data["runs"])
            if spent >= args.budget_usd:
                raise SystemExit(f"budget of ${args.budget_usd} reached at ${spent:.3f}")
            case = workspace.case(case_id)
            result = loop.repair(case, model, arm)
            usable = [a for a in result["attempts"] if not a["error"]]
            result["first"] = judge(case, usable[0]["patch"]) if usable and not usable[0]["apply_errors"] else None
            last = usable[-1] if usable else None
            result["final"] = judge(case, last["patch"]) if last and not last["apply_errors"] else None
            data["runs"].append(result)
            args.out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
            final = result["final"] or {}
            print(case_id, arm, "attempts", len(result["attempts"]), "correct", final.get("correct"),
                  final.get("decisions"), f"{result['ms'] / 1000:.0f}s", flush=True)


if __name__ == "__main__":
    main()
