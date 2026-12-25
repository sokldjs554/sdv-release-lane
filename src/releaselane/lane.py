"""The platform's state in one object: ledger, artifact store, runtime and deployer."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path

from . import pipeline, workspace
from .release import deploy, ledger, runtime
from .repair import edits


class Lane:
    def __init__(self, state: Path | str | None = None, runtime_name: str | None = None):
        self.state = Path(state or os.environ.get("RELEASELANE_STATE", ".state")).resolve()
        self.ledger = ledger.Ledger(self.state / "ledger.sqlite3")
        name = runtime_name or os.environ.get("RELEASELANE_RUNTIME", "process")
        kind = runtime.DockerRuntime if name == "docker" else runtime.ProcessRuntime
        self.runtime = kind(self.ledger, self.state / "benches")
        self.deployer = deploy.Deployer(self.ledger, self.runtime, self.state)

    def verify(self, case_id: str, patch: str = "", environments=None, actor: str = "developer", on_progress=None,
               origin: dict | None = None) -> dict:
        """Verify a patch and record the run. The built artifact is stored under its digest."""
        case = workspace.case(case_id)
        run_id = uuid.uuid4().hex[:12]
        with tempfile.TemporaryDirectory(prefix="lane-keep-") as name:
            run = pipeline.verify(case, patch, environments, keep=Path(name) / "bundle", on_progress=on_progress)
            run["id"], run["origin_of_patch"] = run_id, origin or {"kind": "manual"}
            if run["candidate"]["digest"]:
                self.deployer.put_artifact(Path(name) / "bundle", run["candidate"]["digest"])
        self.ledger.save_run(run_id, run, actor)
        return run

    def candidate_patch(self, case_id: str, candidate_id: str) -> str:
        corpus = json.loads((workspace.ROOT / "corpus/candidates.json").read_text())["candidates"]
        row = next((c for c in corpus.get(case_id, []) if c["id"] == candidate_id), None)
        if row is None:
            raise workspace.LaneError(f"{case_id}에 후보 {candidate_id}가 없습니다.")
        patch, errors = edits.to_patch(workspace.case(case_id), row["edits"])
        if errors:
            raise workspace.LaneError("; ".join(errors))
        return patch
