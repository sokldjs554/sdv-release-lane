import time

from fastapi.testclient import TestClient

from releaselane.service.app import Settings, create_app

SESSION = {"x-lane-session": "0123456789abcdef"}


def client(lane, **settings):
    return TestClient(create_app(lane, Settings(**settings), model=None), base_url="http://localhost")


def finish(api, job):
    for _ in range(200):
        state = api.get(f"/api/jobs/{job['id']}").json()
        if state["state"] in ("done", "error"):
            return state
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_catalog_and_change_analysis(lane):
    api = client(lane)
    assert api.get("/api/meta").json()["mode"] == "public"
    assert len(api.get("/api/lanes").json()["lanes"]) == 14
    detail = api.get("/api/lanes/C07").json()
    assert detail["analysis"]["impact"] == "silent" and any(s["id"] == "C07/reference" for s in detail["sources"])
    custom = api.get("/api/lanes/trip-summary@6.1+kdb0.7.2").json()
    assert custom["lane"]["required"] == ["vss6.1+kdb0.7.2"]
    diff = api.get("/api/contracts/diff", params={"from": "5.1", "to": "6.0", "q": "TraveledDistance"}).json()
    assert {c["kind"] for c in diff["changes"]} == {"datatype", "unit"}
    assert api.get("/api/lanes/nope").status_code == 400


def test_verify_approve_deploy_over_http(lane):
    api = client(lane)
    body = {"source": {"kind": "catalog", "id": "C12/reference"}, "environments": ["vss6.1+kdb0.7.2"]}
    done = finish(api, api.post("/api/lanes/C12/runs", json=body).json())
    assert done["state"] == "done" and any(p["stage"] == "cells" for p in done["progress"])
    run = api.get(f"/api/runs/{done['result']['run_id']}").json()
    assert run["gate"]["decision"] == "approve" and len(run["environments"]) == 3

    assert api.post("/api/bench", json={"vss": "5.1", "broker": "0.6.1"}, headers=SESSION).json()["exists"]
    request = {"run_id": run["id"], "key": "req-000001"}
    assert api.post("/api/bench/deploy", json=request, headers=SESSION).json()["error"]["code"] == "not_approved"
    assert api.post(f"/api/runs/{run['id']}/approve", json={"evidence_sha256": "f" * 64}).status_code == 409
    assert api.post(f"/api/runs/{run['id']}/approve", json={"evidence_sha256": run["evidence_sha256"]}).json()["approved"]
    first = api.post("/api/bench/deploy", json=request, headers=SESSION).json()
    again = api.post("/api/bench/deploy", json=request, headers=SESSION).json()
    assert first["release"]["state"] == "active" and first["bench"]["health"]["ok"] and again["release"]["replayed"]
    ledger = api.get("/api/ledger").json()
    assert ledger["intact"] and ledger["events"] >= 5


def test_public_mode_runs_only_code_from_the_repository(lane):
    api = client(lane)
    for source in ({"kind": "patch", "patch": "x"}, {"kind": "files", "files": {"src/app.py": "import os"}}):
        assert api.post("/api/lanes/C07/runs", json={"source": source}).status_code == 403
    assert api.post("/api/lanes/C07/runs", json={"source": {"kind": "catalog", "id": "C01/reference"}}).status_code == 400
    assert api.post("/api/lanes/C07/proposals", json={}).status_code == 409  # no model connected
    assert api.get("/api/bench").status_code == 400  # no session header
    assert api.post("/api/lanes/C07/runs", json={"source": {"kind": "none"}, "environments": ["vss9+kdb1"]}).status_code == 400


def test_local_mode_accepts_edited_files(lane):
    api = client(lane, mode="local")
    files = api.get("/api/lanes/C07").json()["files"]
    files["src/app.py"] = files["src/app.py"].replace("round(vehicle.get(ODOMETER), 1)", "round(vehicle.get(ODOMETER) / 1000, 1)") \
                                             .replace("round(vehicle.get(TRIP), 1)", "round(vehicle.get(TRIP) / 1000, 1)")
    done = finish(api, api.post("/api/lanes/C07/runs", json={"source": {"kind": "files", "files": files}}).json())
    run = api.get(f"/api/runs/{done['result']['run_id']}").json()
    assert run["candidate"]["stages"][1]["status"] == "fail"  # the unit tests still feed kilometres
    assert api.post("/api/lanes/C07/runs", json={"source": {"kind": "files", "files": {"../x": "1"}}}).status_code == 400


def test_token_and_rate_limit(lane):
    api = client(lane, token="secret")
    body = {"source": {"kind": "none"}}
    assert api.post("/api/lanes/C10/runs", json=body).status_code == 401
    assert api.post("/api/lanes/C10/runs", json=body, headers={"authorization": "Bearer secret"}).status_code == 202
    open_api = client(lane)
    codes = [open_api.post("/api/runs/none/approve", json={"evidence_sha256": "x"}).status_code for _ in range(25)]
    assert codes.count(429) == 5


def test_security_headers(lane):
    response = client(lane).get("/api/meta")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_local_mode_answers_only_to_local_names_and_its_own_pages(lane):
    api = client(lane, mode="local")
    body = {"source": {"kind": "none"}}
    # DNS rebinding: an outside page reaches 127.0.0.1 under its own host name.
    assert api.post("/api/lanes/C10/runs", json=body, headers={"host": "evil.example:8000"}).status_code == 400
    assert api.get("/", headers={"host": "evil.example"}).status_code == 400
    # A cross-site request that does reach the right host is refused by its Origin.
    assert api.post("/api/lanes/C10/runs", json=body, headers={"origin": "https://evil.example"}).status_code == 403
    assert api.post("/api/lanes/C10/runs", json=body, headers={"origin": "http://localhost"}).status_code == 202
    # Behind a port forwarder Origin and Host differ even for the server's own page; the browser still says which it is.
    forwarded = {"origin": "http://localhost:8000"}
    write = "/api/lanes/C10/preview"
    assert api.post(write, json=body, headers=forwarded).status_code == 403
    assert api.post(write, json=body, headers={**forwarded, "sec-fetch-site": "cross-site"}).status_code == 403
    assert api.post(write, json=body, headers={**forwarded, "sec-fetch-site": "same-origin"}).status_code == 200
    assert client(lane, mode="local", hosts="lab.internal").get("/api/meta", headers={"host": "lab.internal"}).status_code == 200
    assert client(lane).get("/api/meta", headers={"host": "anything.example"}).status_code == 200  # public mode


def test_a_forwarding_header_from_the_client_does_not_reset_the_rate_limit(lane):
    api = client(lane)
    codes = [api.post("/api/runs/none/approve", json={"evidence_sha256": "x"}, headers={"x-forwarded-for": f"10.0.0.{n}"}).status_code
             for n in range(25)]
    assert codes.count(429) == 5


def test_the_public_ledger_does_not_reveal_a_visitors_session(lane):
    api = client(lane)
    assert api.post("/api/bench", json={"vss": "5.1", "broker": "0.6.1"}, headers=SESSION).json()["exists"]
    text = api.get("/api/ledger").text
    assert SESSION["x-lane-session"] not in text and "provision" in text
    other = {"x-lane-session": "fedcba9876543210"}
    assert not api.get("/api/bench", headers=other).json()["exists"]
    assert api.post("/api/bench/deploy", json={"run_id": "x", "key": "req-000001"}, headers=other).status_code == 400
    assert api.get("/api/bench", headers=SESSION).json()["exists"]  # the same session finds its bench again


def test_malformed_requests_are_answered_not_crashed(lane):
    api = client(lane)
    assert api.post("/api/lanes/C07/runs", json={"source": "catalog"}).status_code == 400
    assert api.post("/api/bench/deploy", json={"run_id": "x", "key": "req-000001\n"}, headers=SESSION).status_code == 400
    assert api.get("/api/lanes/trip-summary@6.1+kdb0.7.2%0A").status_code == 400
    assert client(lane, legacy_gates=False).post(
        "/api/bench/deploy", json={"run_id": "x", "key": "req-000001", "policy": "build_unit"}, headers=SESSION).status_code == 403
