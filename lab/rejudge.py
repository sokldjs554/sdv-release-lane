"""Judge the recorded model proposals again, without a model, and compare with the recorded verdicts.

The model's answers are in the evidence files as patches, so everything after the model can be repeated by anyone:

    python lab/rejudge.py evidence/repair-*.json

Exit code 1 when a verdict differs from the record.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from releaselane import workspace  # noqa: E402
from repair import judge  # noqa: E402

KEYS = ("build", "unit", "correct", "audit_failures", "decisions", "reasons", "guard", "changed_lines")


def main(paths: list[Path]) -> int:
    seen: dict[tuple[str, str], dict] = {}
    differences, judged = [], 0
    for path in paths:
        for run in json.loads(path.read_text())["runs"]:
            usable = [a for a in run["attempts"] if not a["error"]]
            picks = {"first": usable[0] if usable else None, "final": usable[-1] if usable else None}
            for name, attempt in picks.items():
                recorded = run[name]
                if attempt is None or attempt["apply_errors"]:
                    if recorded is not None:
                        differences.append(f"{path.name} {run['case']} {run['arm']} {name}: recorded a verdict for no patch")
                    continue
                key = (run["case"], hashlib.sha256(attempt["patch"].encode()).hexdigest())
                if key not in seen:
                    seen[key] = judge(workspace.case(run["case"]), attempt["patch"])
                    judged += 1
                    print(f"{path.name} {run['case']} {run['arm']} {name}: correct={seen[key]['correct']} "
                          f"lane={seen[key]['decisions']['lane']}", flush=True)
                changed = [k for k in KEYS if recorded is None or recorded.get(k) != seen[key][k]]
                if changed:
                    differences.append(f"{path.name} {run['case']} {run['arm']} {name}: {changed} "
                                       f"recorded {[None if recorded is None else recorded.get(k) for k in changed]} "
                                       f"now {[seen[key][k] for k in changed]}")
    print("\n".join(differences) or f"recorded verdicts reproduced ({judged} distinct patches judged again)")
    return 1 if differences else 0


if __name__ == "__main__":
    raise SystemExit(main([Path(p) for p in sys.argv[1:]]))
