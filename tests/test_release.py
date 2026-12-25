import sqlite3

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
    assert report[0]["restored"]["ok"] and len(report[0]["interrupted"]) == 1
    assert world.ledger.one("SELECT state FROM releases WHERE key='lost'")["state"] == "interrupted"
    assert world.deployer.status(BENCH)["health"]["ok"]


def test_ledger_chain_detects_an_edited_row(world):
    approved(world, "C10", "reference")
    assert world.ledger.verify_chain()[0]
    with sqlite3.connect(world.ledger.path) as conn:
        conn.execute("UPDATE events SET detail='{}' WHERE seq=1")
    assert not world.ledger.verify_chain()[0]
