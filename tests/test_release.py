import sqlite3
import threading
import time

import pytest

from releaselane.release.deploy import Refused

BENCH = "bench"


@pytest.fixture
def world(lane):
    lane.deployer.provision(BENCH, "5.1", "0.6.1", "test")
    return lane


def approved(lane, case, candidate):
    run = lane.verify(case, lane.candidate_patch(case, candidate))
    lane.deployer.approve(run["id"], "reviewer", run["evidence_sha256"])
    return run


def test_deploy_is_idempotent_per_request_key(world):
    run = approved(world, "C12", "reference")
    first = world.deployer.deploy(BENCH, run["id"], "key-1", "ops")
    again = world.deployer.deploy(BENCH, run["id"], "key-1", "ops")
    assert (first["state"], first["replayed"], again["replayed"], again["id"]) == ("active", False, True, first["id"])
    assert world.deployer.status(BENCH)["health"]["ok"]
    assert len(world.ledger.releases(BENCH)) == 1
    assert first["detail"]["runtime"] == "process" and first["artifact"] == run["candidate"]["digest"]


def test_unapproved_held_and_unverified_runs_are_refused(world):
    held = world.verify("C12", world.candidate_patch("C12", "unchanged"))
    with pytest.raises(Refused) as not_approved:
        world.deployer.deploy(BENCH, held["id"], "a", "ops")
    world.deployer.approve(held["id"], "reviewer", held["evidence_sha256"])
    with pytest.raises(Refused) as is_held:
        world.deployer.deploy(BENCH, held["id"], "b", "ops")
    elsewhere = approved(world, "C07", "reference")
    with pytest.raises(Refused) as wrong_bench:
        world.deployer.deploy(BENCH, elsewhere["id"], "c", "ops")
    assert [e.value.code for e in (not_approved, is_held, wrong_bench)] == ["held", "held", "not_verified_for_bench"]
    assert world.ledger.releases(BENCH) == []


def test_approval_is_bound_to_the_evidence(world):
    run = world.verify("C12", world.candidate_patch("C12", "reference"))
    with pytest.raises(Refused) as stale:
        world.deployer.approve(run["id"], "reviewer", "0" * 64)
    assert stale.value.code == "stale"


def test_unhealthy_release_is_rolled_back_to_the_previous_one(world):
    good = approved(world, "C12", "reference")
    first = world.deployer.deploy(BENCH, good["id"], "good", "ops")
    bad = approved(world, "C12", "new-contract-only")
    release = world.deployer.deploy(BENCH, bad["id"], "bad", "ops", policy="build_unit")
    assert release["state"] == "rolled_back" and "odometer_km" in release["detail"]["health"]["reason"]
    status = world.deployer.status(BENCH)
    assert status["active"]["id"] == first["id"] and status["health"]["ok"]


def test_manual_rollback_restores_the_previous_artifact(world):
    one = approved(world, "C12", "reference")
    two = approved(world, "C13", "reference")
    first = world.deployer.deploy(BENCH, one["id"], "one", "ops")
    world.deployer.deploy(BENCH, two["id"], "two", "ops")
    back = world.deployer.rollback(BENCH, "undo", "ops")
    assert (back["kind"], back["state"], back["artifact"]) == ("rollback", "active", first["artifact"])


def test_vehicle_update_shows_which_release_survives(world):
    bridge = approved(world, "C12", "reference")
    world.deployer.deploy(BENCH, bridge["id"], "bridge", "ops")
    assert world.deployer.provision(BENCH, "6.0", "0.7.2", "ops")["health"]["ok"]


def test_recover_marks_unfinished_releases_and_restores(world):
    good = approved(world, "C12", "reference")
    first = world.deployer.deploy(BENCH, good["id"], "good", "ops")
    with world.ledger.write() as conn:
        conn.execute("INSERT INTO releases(bench,run_id,artifact,kind,state,key,actor,previous,started_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?)", (BENCH, good["id"], good["candidate"]["digest"], "deploy", "starting",
                                                   "lost", "ops", first["id"], "2026-01-01T00:00:00+00:00"))
    report = world.deployer.recover()
    assert len(report[0]["interrupted"]) == 1 and "error" not in report[0]
    assert world.ledger.one("SELECT state FROM releases WHERE key='lost'")["state"] == "interrupted"
    # Recovery leaves the bench asleep; using it again brings back the last healthy release.
    assert world.runtime.port(BENCH, "vehicle") is None and world.runtime.port(BENCH, "app") is None
    world.deployer.wake(BENCH)
    status = world.deployer.status(BENCH)
    assert status["health"]["ok"] and status["active"]["id"] == first["id"]


def test_one_broken_bench_does_not_stop_recovery_of_the_others(world, monkeypatch):
    world.deployer.provision("other", "6.0", "0.7.2", "test")
    real = world.runtime.stop
    monkeypatch.setattr(world.runtime, "stop", lambda bench, role: (_ for _ in ()).throw(OSError("disk")) if bench == BENCH
                        else real(bench, role))
    report = {row["bench"]: row for row in world.deployer.recover()}
    assert "error" in report[BENCH] and "error" not in report["other"]
    assert world.ledger.one("SELECT action FROM events WHERE action='recover:failed'")


def test_any_failure_while_rolling_out_ends_in_a_terminal_state(world, monkeypatch):
    good = approved(world, "C12", "reference")
    first = world.deployer.deploy(BENCH, good["id"], "good", "ops")
    real, calls = world.runtime.start_app, []

    def broken(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("not an error the deployer expects")
        return real(*args, **kwargs)

    monkeypatch.setattr(world.runtime, "start_app", broken)
    release = world.deployer.deploy(BENCH, good["id"], "boom", "ops")
    assert release["state"] == "rolled_back" and "ValueError" in release["detail"]["health"]["reason"]
    status = world.deployer.status(BENCH)
    assert status["active"]["id"] == first["id"] and status["health"]["ok"]


def test_a_request_key_means_one_request(world):
    good = approved(world, "C12", "reference")
    other = approved(world, "C13", "reference")
    first = world.deployer.deploy(BENCH, good["id"], "key-1", "ops")
    with pytest.raises(Refused) as refused:
        world.deployer.deploy(BENCH, other["id"], "key-1", "ops")
    assert refused.value.code == "key_reused"
    with pytest.raises(Refused) as refused:
        world.deployer.rollback(BENCH, "key-1", "ops")
    assert refused.value.code == "key_reused"
    # The first answer is still returned after the vehicle changed to versions the run never passed on.
    world.deployer.provision(BENCH, "3.1.1", "0.4.4", "ops")
    again = world.deployer.deploy(BENCH, good["id"], "key-1", "ops")
    assert again["replayed"] and again["id"] == first["id"]


def test_waking_a_bench_never_brings_back_an_older_release(world):
    good = approved(world, "C12", "reference")
    world.deployer.deploy(BENCH, good["id"], "one", "ops")
    second = world.deployer.deploy(BENCH, good["id"], "two", "ops")
    app_port = world.runtime.port(BENCH, "app")
    world.deployer.wake(BENCH)  # already awake: nothing may be restarted
    assert world.runtime.port(BENCH, "app") == app_port
    world.deployer.sleep(BENCH)
    world.deployer.wake(BENCH)
    assert world.deployer.status(BENCH)["active"]["id"] == second["id"] and world.deployer.status(BENCH)["health"]["ok"]


def test_nothing_added_to_a_stored_artifact_can_run(world):
    good = approved(world, "C12", "reference")
    first = world.deployer.deploy(BENCH, good["id"], "good", "ops")
    other = approved(world, "C13", "reference")
    cache = world.deployer.artifact_dir(other["candidate"]["digest"]) / "__pycache__"
    cache.mkdir()
    (cache / "app.cpython-312.pyc").write_bytes(b"planted")
    release = world.deployer.deploy(BENCH, other["id"], "planted", "ops")
    assert release["state"] == "rolled_back" and world.deployer.status(BENCH)["active"]["id"] == first["id"]


def test_deploying_to_a_bench_that_does_not_exist_leaves_no_trace(world):
    good = approved(world, "C12", "reference")
    before = world.ledger.verify_chain()[1]
    with pytest.raises(Refused):
        world.deployer.deploy("nobody", good["id"], "key-9", "ops")
    assert world.ledger.verify_chain()[1] == before and not (world.deployer.store / "locks" / "nobody").exists()


def test_ledger_chain_detects_an_edited_row(world):
    approved(world, "C10", "reference")
    assert world.ledger.verify_chain()[0]
    with sqlite3.connect(world.ledger.path) as conn:
        conn.execute("UPDATE events SET detail='{}' WHERE seq=1")
    assert not world.ledger.verify_chain()[0]


def test_an_app_that_exits_at_start_is_detected_without_waiting_out_the_timeout(world):
    from releaselane import workspace
    from releaselane.repair import edits

    good = approved(world, "C12", "reference")
    first = world.deployer.deploy(BENCH, good["id"], "good", "ops")
    crash = [{"file": "src/app.py", "find": 'if __name__ == "__main__":\n    serve(view)',
              "replace": 'if __name__ == "__main__":\n    raise SystemExit(0)'}]
    patch, errors = edits.to_patch(workspace.case("C12"), crash)
    assert not errors
    run = world.verify("C12", patch)
    world.deployer.approve(run["id"], "reviewer", run["evidence_sha256"])
    release = world.deployer.deploy(BENCH, run["id"], "dead", "ops", policy="build_unit")
    assert release["state"] == "rolled_back" and release["detail"]["ms"] < 5000
    assert world.deployer.status(BENCH)["active"]["id"] == first["id"]


@pytest.mark.parametrize("deploy_first", [False, True], ids=["together", "deploy-first"])
def test_a_vehicle_update_during_a_deploy_ends_in_one_consistent_state(world, deploy_first):
    bridge = approved(world, "C12", "reference")
    start = threading.Barrier(2)
    results = {}

    def run(name, call):
        start.wait()
        try:
            results[name] = call()
        except Exception as exc:  # noqa: BLE001 - the assertions below show what went wrong
            results[name] = exc

    def update():
        # Started together, the update tends to win the bench lock. Waiting for the release row, which is written
        # under that lock, makes the update arrive while the deploy is rolling out.
        while deploy_first and not world.ledger.releases(BENCH) and "deploy" not in results:
            time.sleep(0.005)
        return world.deployer.provision(BENCH, "6.0", "0.7.2", "ops")

    threads = [
        threading.Thread(target=run, args=("deploy", lambda: world.deployer.deploy(BENCH, bridge["id"], "during-update", "ops"))),
        threading.Thread(target=run, args=("update", update)),
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]

    status = world.deployer.status(BENCH)
    assert results["deploy"]["state"] == "active"
    assert (status["vss"], status["broker"]) == ("6.0", "0.7.2")
    assert status["active"]["id"] == results["deploy"]["id"]
    assert status["health"]["ok"]
    assert len(world.ledger.releases(BENCH)) == 1
    assert world.ledger.verify_chain()[0]
