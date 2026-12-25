"""Propose, verify, feed the failure back. Bounded, and every attempt is kept as evidence."""

from __future__ import annotations

import tempfile
from pathlib import Path

from .. import pipeline, workspace
from ..impact import analyze
from . import edits as editing
from . import llm, prompt

ARMS = {
    "blind": {"attempts": 1, "context": False, "label": "변경 분석 없이 1회 제안"},
    "oneshot": {"attempts": 1, "context": True, "label": "변경 분석을 주고 1회 제안"},
    "loop": {"attempts": 3, "context": True, "label": "변경 분석 + 실행 결과를 되돌려 최대 3회"},
}


def repair(case: workspace.Case, model, arm: str = "loop", on_attempt=None) -> dict:
    settings = ARMS[arm]
    app = workspace.app(case.app)
    attempts, note, patch = [], "", ""
    with tempfile.TemporaryDirectory(prefix="lane-repair-") as name:
        root = workspace.checkout(case, Path(name) / "co")
        analysis = analyze.analyze(app, root, case.from_vss, case.to_vss, case.to_broker)
        for number in range(1, settings["attempts"] + 1):
            user = prompt.build(case, app, root, analysis if settings["context"] else None, note)
            row = {"attempt": number, "edits": [], "explanation": "", "apply_errors": [], "patch": "",
                   "decision": None, "ms": 0, "input_tokens": 0, "output_tokens": 0, "usd": 0.0, "error": None}
            attempts.append(row)
            try:
                reply = model.complete(prompt.SYSTEM, user)
            except llm.ModelError as exc:
                row["error"] = str(exc)
                break
            row.update(edits=reply.data["edits"], explanation=reply.data["explanation"], ms=reply.ms,
                       input_tokens=reply.input_tokens, output_tokens=reply.output_tokens, usd=reply.usd)
            if any(row["edits"] == earlier["edits"] for earlier in attempts[:-1]):
                # Same answer as before: the feedback did not move the model, and asking again would not either.
                row.update(repeat=True, apply_errors=attempts[-2]["apply_errors"], patch=attempts[-2]["patch"],
                           decision=attempts[-2]["decision"], reasons=attempts[-2].get("reasons", []))
                if on_attempt:
                    on_attempt(row)
                break
            patch, row["apply_errors"] = editing.to_patch(case, row["edits"])
            row["patch"] = patch
            run = None
            if not row["apply_errors"]:
                # Development scenarios only: the hold-out set must stay unseen by the model.
                run = pipeline.verify(case, patch, scenario_sets=("develop",))
                row["decision"] = run["gate"]["decision"]
                row["reasons"] = [r["code"] for r in run["gate"]["reasons"]]
                row["verify_ms"] = run["ms"]
            if on_attempt:
                on_attempt(row)
            if row["decision"] == "approve":
                break
            note = prompt.feedback(row["edits"], row["apply_errors"], run)
    return {"case": case.id, "arm": arm, "model": getattr(model, "model", "?"), "attempts": attempts, "patch": patch,
            "accepted_in_loop": bool(attempts) and attempts[-1]["decision"] == "approve",
            "ms": sum(a["ms"] for a in attempts), "usd": round(sum(a["usd"] for a in attempts), 6),
            "input_tokens": sum(a["input_tokens"] for a in attempts),
            "output_tokens": sum(a["output_tokens"] for a in attempts)}
