"""Integration: real builds, real Databroker processes, real gRPC."""

import json

import pytest

from releaselane import catalog, pipeline, workspace
from releaselane.matrix import runner

CANDIDATES = json.loads((workspace.ROOT / "corpus/candidates.json").read_text())["candidates"]


def verify(case_id, candidate=None, environments=None):
    patch = catalog.patches(case_id)[f"{case_id}/{candidate}"]["patch"] if candidate else ""
    return pipeline.verify(workspace.case(case_id), patch, environments)


def cell(run, artifact, env):
    return next(c for c in run["cells"] if c["artifact"] == artifact and c["env"] == env)


def test_unit_change_passes_build_and_unit_tests_but_not_the_lane():
    run = verify("C07")
    assert [s["status"] for s in run["candidate"]["stages"]] == ["pass", "pass", "pass"]
    assert {p: g["decision"] for p, g in run["gates"].items()} == {"build_unit": "approve", "static": "approve", "lane": "hold"}
    failed = cell(run, "candidate", "vss6.0+kdb0.7.2")
    assert failed["stage"] == "behaviour"
    wrong = next(c for c in failed["checks"] if not c["ok"])
    assert wrong["actual"] == pytest.approx(wrong["expected"] * 1000, rel=1e-3)


def test_reference_fix_is_approved_and_breaks_the_old_vehicle():
    run = verify("C07", "reference")
    assert run["gate"]["decision"] == "approve" and run["violations"] == []
    assert cell(run, "candidate", "vss5.1+kdb0.6.1")["status"] == "fail"  # why the bridge case exists


def test_bridge_case_requires_both_vehicles():
    assert verify("C12", "new-contract-only")["gate"]["decision"] == "hold"
    assert verify("C12", "reference")["gate"]["decision"] == "approve"


def test_cpp_removed_signal_fails_at_compile_time():
    run = verify("C02")
    build = run["candidate"]["stages"][0]
    assert build["status"] == "fail" and "Left" in build["log"]
    assert cell(run, "candidate", "vss4.0+kdb0.7.2")["status"] == "blocked"


def test_removed_broker_api_is_reported_by_name():
    run = verify("C11")
    failed = cell(run, "candidate", "vss4.0+kdb0.7.2")
    assert failed["error"]["kind"] == "api_unavailable"
    assert cell(run, "baseline", "vss4.0+kdb0.4.4")["status"] == "pass"


def test_control_case_needs_no_change():
    run = verify("C10")
    assert all(g["decision"] == "approve" for g in run["gates"].values())


def test_results_change_with_the_selected_vehicle():
    run = verify("C07", "reference", [runner.Environment.parse("vss6.1+kdb0.7.2"), runner.Environment.parse("vss6.0+kdb0.4.4")])
    assert cell(run, "candidate", "vss6.1+kdb0.7.2")["status"] == "pass"
    assert cell(run, "candidate", "vss6.0+kdb0.4.4")["status"] == "pass"
    assert cell(run, "baseline", "vss6.1+kdb0.7.2")["status"] == "fail"


def test_same_input_gives_the_same_artifact_and_evidence():
    first, second = verify("C09", "reference"), verify("C09", "reference")
    assert first["candidate"]["digest"] == second["candidate"]["digest"]
    assert first["evidence_sha256"] == second["evidence_sha256"]
    assert first["evidence_sha256"] != verify("C09", "keeps-direction")["evidence_sha256"]


def test_malformed_patch_is_a_result_not_a_crash():
    run = pipeline.verify(workspace.case("C07"), "this is not a diff")
    assert run["gate"]["decision"] == "hold" and run["violations"][0]["rule"] == "apply"


@pytest.mark.slow
@pytest.mark.parametrize("case_id", sorted(CANDIDATES))
def test_corpus_invariants(case_id):
    """Every reference fix is releasable; leaving the app unchanged is not, except in the control case."""
    assert verify(case_id, "reference")["gate"]["decision"] == "approve"
    if case_id != "C10":
        assert verify(case_id, "unchanged")["gate"]["decision"] == "hold"


def test_fetch_prepares_everything_a_read_only_install_needs(tmp_path, monkeypatch, capsys):
    """The container image runs with a read-only cache, so `fetch` must leave nothing to build later."""
    from releaselane import cli, toolchain
    from releaselane.matrix import build

    assert cli.main(["fetch"]) == 0
    cache = toolchain.cache_dir()
    before = sorted(p.relative_to(cache).as_posix() for p in cache.rglob("*") if p.is_file())
    for case_id in ("C02", "C07"):
        verify(case_id, "reference")
    for version in toolchain.CONTRACTS:
        build.model_header(version)
        toolchain.broker_model(version)
    after = sorted(p.relative_to(cache).as_posix() for p in cache.rglob("*") if p.is_file())
    assert before == after


def test_a_run_names_the_commit_that_produced_it(monkeypatch):
    monkeypatch.setenv("RELEASELANE_REVISION", "0123abc")
    assert verify("C10")["host"]["revision"] == "0123abc"
    monkeypatch.setenv("RELEASELANE_REVISION", "not a commit; rm -rf")
    assert workspace.revision() != "not a commit; rm -rf"
    monkeypatch.setenv("RENDER_GIT_COMMIT", "89abcdef")  # the host names the commit when the image was built without one
    assert workspace.revision() == "89abcdef"


def test_ports_are_not_handed_out_twice_and_a_foreign_listener_is_not_mistaken_for_ours(tmp_path):
    """Seen on the first CI run: two brokers started in parallel got one port, and one lane fed the other's vehicle."""
    import socket
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from releaselane import proc
    from releaselane.matrix import runner

    with ThreadPoolExecutor(16) as pool:
        ports = list(pool.map(lambda _: proc.free_port(), range(400)))
    assert len(set(ports)) == 400

    port = proc.free_port()
    with socket.socket() as other:  # some other process's service on the port our process was meant to open
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        other.listen()
        loser = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])  # alive, but not listening
        try:
            assert proc.listens(loser.pid, port) is False
            with pytest.raises(proc.PortTaken):
                runner._wait_port(port, loser, 5)
        finally:
            loser.kill()
            loser.wait()

    owner = subprocess.Popen([sys.executable, "-c", "import socket,sys,time; s=socket.socket(); "
                              "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); "
                              f"s.bind(('127.0.0.1', {port})); s.listen(); time.sleep(30)"])
    try:
        assert runner._wait_port(port, owner, 10) is True and proc.listens(owner.pid, port) is True
    finally:
        owner.kill()
        owner.wait()


def test_a_signal_listed_as_optional_may_be_missing_from_the_new_release():
    """A two-release app lists the old signal next to the new one. Mandatory, that is a false claim; optional, it is not."""
    import json as _json

    from releaselane.repair import edits

    case = workspace.case("C13")
    reference = next(c for c in _json.loads((workspace.ROOT / "corpus/candidates.json").read_text())["candidates"]["C13"]
                     if c["id"] == "reference")
    code = [e for e in reference["edits"] if e["file"] != "AppManifest.json"]
    old = '"path": "Vehicle.Cabin.Seat.Row1.DriverSide.IsOccupied"'
    new = '"path": "Vehicle.Cabin.Seat.Row1.DriverSide.OccupancyStatus"'

    def decided(old_entry: str) -> dict:
        both = {"file": "AppManifest.json", "find": f'{old},\n"access": "read"',
                "replace": f'{old_entry},\n"access": "read"\n}},\n{{\n{new},\n"access": "read"'}
        patch, errors = edits.to_patch(case, [*code, both])
        assert not errors, errors
        return pipeline.verify(case, patch)["gate"]

    mandatory = decided(old)
    assert mandatory["decision"] == "hold" and [r["code"] for r in mandatory["reasons"]] == ["contract"]
    assert decided(f'{old},\n"optional": true')["decision"] == "approve"


def test_git_leaves_no_background_process_writing_into_a_checkout(tmp_path):
    """Seen on GitHub with git 2.56: a verification copied .git while `git maintenance` held a lock in it, and crashed."""
    import os
    import subprocess

    seen = {}
    real = subprocess.run

    def record(argv, **options):
        if argv[:2] == ["git", "commit"]:
            trace = tmp_path / "trace"
            done = real(argv, **{**options, "env": {**options["env"], "GIT_TRACE": str(trace)}})
            seen["trace"] = trace.read_text()
            return done
        return real(argv, **options)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(workspace.subprocess, "run", record)
        workspace.checkout(workspace.case("C07"), tmp_path / "co")
    assert "commit" in seen["trace"] and "maintenance" not in seen["trace"] and "gc --auto" not in seen["trace"]
    assert not any(name.endswith(".lock") for _, _, names in os.walk(tmp_path / "co/.git") for name in names)
