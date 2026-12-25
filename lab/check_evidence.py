"""CI guard: a fresh run of the model-free experiments must reproduce the committed numbers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(rerun: Path) -> int:
    problems = []
    old = json.loads((ROOT / "evidence/gate-candidates.json").read_text())
    new = json.loads((rerun / "gate-candidates.json").read_text())
    if old["summary"] != new["summary"]:
        problems.append(f"gate summary differs: {old['summary']} != {new['summary']}")
    before = {(r["case"], r["candidate"]): (r["releasable"], r["decisions"]) for r in old["rows"]}
    after = {(r["case"], r["candidate"]): (r["releasable"], r["decisions"]) for r in new["rows"]}
    problems += [f"{key}: {before.get(key)} != {after.get(key)}" for key in sorted(set(before) | set(after))
                 if before.get(key) != after.get(key)]
    for name in ("top1", "top3", "total"):
        a = json.loads((ROOT / "evidence/successor-ranking.json").read_text())[name]
        b = json.loads((rerun / "successor-ranking.json").read_text())[name]
        if a != b:
            problems.append(f"successor ranking {name}: {a} != {b}")
    failed = [t["id"] for t in json.loads((rerun / "release-reliability.json").read_text())["trials"] if not t["ok"]]
    if failed:
        problems.append(f"release trials failed: {failed}")
    print("\n".join(problems) or "committed evidence reproduced")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
