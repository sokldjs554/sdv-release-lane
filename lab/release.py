"""Experiment 4: does the release stage keep a bench in a known good state when things go wrong?

Every trial builds its own state directory, so trials do not share benches or ledgers.

    python lab/release.py OUT.json [--runtime process|docker] [--repeat 10]
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from releaselane import workspace
from releaselane.lane import Lane
from releaselane.release.deploy import Refused
from releaselane.repair import edits

BENCH = "bench"
CRASH = [{"file": "src/app.py", "find": 'if __name__ == "__main__":\n    serve(view)', "replace": 'if __name__ == "__main__":\n    raise SystemExit(0)'}]


def tagged(state: Path, role: str) -> int:
    """Processes started for this state directory's bench that are still alive."""
    count = 0
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                env = (entry / "environ").read_bytes()
            except OSError:
                continue
            count += f"LANE_PROC={BENCH}:{role}:".encode() in env and str(state).encode() in env
    return count


class World:
    """A fresh lane with a healthy release on a VSS 5.1 bench."""

    def __init__(self, runtime: str):
        self.dir = tempfile.TemporaryDirectory(prefix="lane-rel-")
        self.state = Path(self.dir.name)
        self.runtime = runtime
        self.lane = Lane(self.state, runtime)
        self.d = self.lane.deployer
        self.d.provision(BENCH, "5.1", "0.6.1", "lab")
        self.good = self.ready("C12", self.lane.candidate_patch("C12", "reference"))
        self.first = self.d.deploy(BENCH, self.good["id"], "first", "lab")
        assert self.first["state"] == "active", self.first

    def ready(self, case: str, patch: str) -> dict:
        run = self.lane.verify(case, patch, actor="lab")
        self.d.approve(run["id"], "reviewer", run["evidence_sha256"])
        return run

    def healthy_on(self, release_id: int) -> bool:
        status = self.d.status(BENCH)
        return bool(status["active"] and status["active"]["id"] == release_id and status["health"]["ok"])

    def close(self) -> None:
        self.d.sleep(BENCH)
        self.dir.cleanup()


def t_healthy(w: World):
    second = w.d.deploy(BENCH, w.good["id"], "second", "lab")
    return second["state"] == "active" and w.healthy_on(second["id"]), {"deploy_ms": second["detail"]["ms"]}


def t_replay(w: World):
    rows = [w.d.deploy(BENCH, w.good["id"], "same-key", "lab") for _ in range(5)]
    count = len(w.lane.ledger.read("SELECT id FROM releases WHERE key='same-key'"))
    return count == 1 and [r["replayed"] for r in rows] == [False, True, True, True, True], {}


def t_concurrent_same_key(w: World):
    out: list = []
    threads = [threading.Thread(target=lambda: out.append(w.d.deploy(BENCH, w.good["id"], "burst", "lab"))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    rows = w.lane.ledger.read("SELECT id FROM releases WHERE key='burst'")
    return len(rows) == 1 and sum(not r["replayed"] for r in out) == 1 and len(out) == 8, {}


def t_concurrent_distinct(w: World):
    out: list = []
    threads = [threading.Thread(target=lambda k=k: out.append(w.d.deploy(BENCH, w.good["id"], f"k{k}", "lab"))) for k in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    last = max(r["id"] for r in out)
    apps = 1 if w.runtime == "docker" else tagged(w.state, "app")
    return all(r["state"] == "active" for r in out) and w.healthy_on(last) and apps == 1, {}


def t_bad_release(w: World):
    """A wrong fix that only the legacy gate approves reaches the bench; the bench check must catch it."""
    bad = w.ready("C12", w.lane.candidate_patch("C12", "C12/new-contract-only".split("/")[1]))
    release = w.d.deploy(BENCH, bad["id"], "bad", "lab", policy="build_unit")
    ok = release["state"] == "rolled_back" and w.healthy_on(w.first["id"])
    return ok, {"deploy_ms": release["detail"]["ms"], "rollback_ms": release["detail"]["rollback_ms"]}


def t_lane_refuses_bad(w: World):
    bad = w.ready("C12", w.lane.candidate_patch("C12", "new-contract-only"))
    try:
        w.d.deploy(BENCH, bad["id"], "bad-lane", "lab")
    except Refused as exc:
        return exc.code == "held" and w.healthy_on(w.first["id"]), {}
    return False, {}


def t_dead_on_start(w: World):
    patch, errors = edits.to_patch(workspace.case("C12"), CRASH)
    assert not errors
    dead = w.ready("C12", patch)
    release = w.d.deploy(BENCH, dead["id"], "dead", "lab", policy="build_unit")
    return (release["state"] == "rolled_back" and w.healthy_on(w.first["id"]),
            {"detect_ms": release["detail"]["ms"], "rollback_ms": release["detail"]["rollback_ms"]})


def _crash(w: World, point: str):
    code = ("import sys; from releaselane.lane import Lane; "
            "l = Lane(sys.argv[1], sys.argv[3]); l.deployer.deploy('bench', sys.argv[2], 'crash', 'lab')")
    done = subprocess.run([sys.executable, "-c", code, str(w.state), w.good["id"], w.runtime],
                          env={**os.environ, "RELEASELANE_CRASH_AT": point}, capture_output=True, timeout=120)
    stuck = w.lane.ledger.read("SELECT state FROM releases WHERE key='crash'")
    restarted = Lane(w.state, w.runtime).deployer
    report = restarted.recover()
    after = w.lane.ledger.one("SELECT state FROM releases WHERE key='crash'")
    # Recovery stops everything the dead server left behind; the bench comes back when it is next used.
    left = 0 if w.runtime == "docker" else tagged(w.state, "app") + tagged(w.state, "vehicle")
    restarted.wake(BENCH)
    apps = 1 if w.runtime == "docker" else tagged(w.state, "app")
    ok = (done.returncode == -9 and stuck and stuck[0]["state"] == "starting" and after["state"] == "interrupted"
          and "error" not in report[0] and left == 0 and w.healthy_on(w.first["id"]) and apps == 1)
    return ok, {}


def t_crash_before_start(w: World):
    return _crash(w, "starting")


def t_crash_after_start(w: World):
    return _crash(w, "verifying")


def t_tampered_artifact(w: World):
    other = w.ready("C13", w.lane.candidate_patch("C13", "reference"))
    target = next(w.d.artifact_dir(other["candidate"]["digest"]).rglob("app.py"))
    target.write_text(target.read_text() + "\n# changed after verification\n")
    release = w.d.deploy(BENCH, other["id"], "tampered", "lab")
    return release["state"] == "rolled_back" and w.healthy_on(w.first["id"]), {}


def t_injected_cache(w: World):
    other = w.ready("C13", w.lane.candidate_patch("C13", "reference"))
    cache = w.d.artifact_dir(other["candidate"]["digest"]) / "__pycache__"
    cache.mkdir()
    (cache / "app.cpython-312.pyc").write_bytes(b"not what was verified")
    release = w.d.deploy(BENCH, other["id"], "injected", "lab")
    return release["state"] == "rolled_back" and w.healthy_on(w.first["id"]), {}


def t_unexpected_error(w: World):
    real, calls = w.lane.runtime.start_app, []

    def broken(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("unexpected failure inside the runtime")
        return real(*args, **kwargs)

    w.lane.runtime.start_app = broken
    try:
        release = w.d.deploy(BENCH, w.good["id"], "boom", "lab")
    finally:
        w.lane.runtime.start_app = real
    return release["state"] == "rolled_back" and w.healthy_on(w.first["id"]), {}


def t_key_reused(w: World):
    other = w.ready("C13", w.lane.candidate_patch("C13", "reference"))
    try:
        w.d.deploy(BENCH, other["id"], "first", "lab")
    except Refused as exc:
        return exc.code == "key_reused" and w.healthy_on(w.first["id"]), {}
    return False, {}


def t_wrong_bench(w: World):
    only_new = w.ready("C07", w.lane.candidate_patch("C07", "reference"))
    try:
        w.d.deploy(BENCH, only_new["id"], "wrong-bench", "lab")
    except Refused as exc:
        return exc.code == "not_verified_for_bench" and w.healthy_on(w.first["id"]), {}
    return False, {}


def t_stale_approval(w: World):
    run = w.lane.verify("C12", w.lane.candidate_patch("C12", "reference"), actor="lab")
    try:
        w.d.approve(run["id"], "reviewer", "0" * 64)
    except Refused as exc:
        stale = exc.code == "stale"
    else:
        stale = False
    try:
        w.d.deploy(BENCH, run["id"], "unapproved", "lab")
    except Refused as exc:
        return stale and exc.code == "not_approved", {}
    return False, {}


def t_ledger_tamper(w: World):
    before = w.lane.ledger.verify_chain()[0]
    with sqlite3.connect(w.lane.ledger.path) as conn:
        conn.execute("UPDATE events SET actor='someone-else' WHERE seq=2")
    return before and not w.lane.ledger.verify_chain()[0], {}


LABELS = {"deploy_ms": "배포", "detect_ms": "실패 감지", "rollback_ms": "복구"}
TRIALS = [
    (t_healthy, "정상 수정안 배포", "운영 중, 상태 점검 통과"),
    (t_replay, "같은 요청 키로 5번 연속 요청", "배포 1번, 나머지 4번은 처음 결과 반환"),
    (t_concurrent_same_key, "같은 요청 키로 8개 동시 요청", "배포 1번"),
    (t_concurrent_distinct, "서로 다른 요청 6개 동시 도착", "하나씩 처리, 앱 프로세스 1개, 마지막 릴리스 정상"),
    (t_lane_refuses_bad, "기존 차량에서 틀리는 수정안을 ReleaseLane 판정으로 배포 요청", "보류라 거부, 기존 릴리스 유지"),
    (t_bad_release, "같은 수정안을 빌드+단위 테스트 판정으로 배포", "시험 차량 점검 실패 후 이전 릴리스로 자동 복구"),
    (t_dead_on_start, "기동 직후 종료하는 앱 배포", "응답 없음 감지 후 이전 릴리스로 자동 복구"),
    (t_crash_before_start, "새 앱 기동 전에 배포 프로세스 강제 종료", "재시작 시 중단으로 기록, 남은 프로세스 없음, 다시 쓸 때 이전 릴리스 정상"),
    (t_crash_after_start, "새 앱 기동 후 점검 전에 강제 종료", "재시작 시 새 앱 제거, 남은 프로세스 없음, 다시 쓸 때 이전 릴리스 정상"),
    (t_tampered_artifact, "검증 뒤 저장된 산출물 변조", "해시 불일치로 기동하지 않고 이전 릴리스 유지"),
    (t_injected_cache, "검증 뒤 산출물 폴더에 인터프리터 캐시 파일 추가", "해시 불일치로 기동하지 않고 이전 릴리스 유지"),
    (t_unexpected_error, "배포 도중 실행 계층에서 예상하지 못한 예외", "릴리스를 복구됨으로 끝내고 이전 릴리스 정상"),
    (t_key_reused, "이미 쓴 요청 키로 다른 실행을 배포 요청", "거부, 기존 릴리스 유지"),
    (t_wrong_bench, "새 계약에서만 검증된 수정안을 기존 계약 차량에 배포 요청", "거부"),
    (t_stale_approval, "다른 증거 지문으로 승인, 승인 없이 배포", "둘 다 거부"),
    (t_ledger_tamper, "원장 한 줄을 직접 수정", "해시 사슬 검사가 실패로 바뀜"),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--runtime", default="process")
    parser.add_argument("--repeat", type=int, default=10)
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    trials = []
    for func, title, expect in TRIALS:
        if args.only and func.__name__ not in args.only.split(","):
            continue
        passed, timings, failures = 0, {}, []
        for index in range(args.repeat):
            world = World(args.runtime)
            try:
                ok, measured = func(world)
            except Exception as exc:  # a crash of the trial itself is a failed trial, not a lost one
                ok, measured = False, {}
                failures.append(f"{index}: {type(exc).__name__}: {exc}"[:200])
            finally:
                world.close()
            passed += bool(ok)
            for key, value in measured.items():
                timings.setdefault(key, []).append(value)
        note = " · ".join(f"{LABELS[k]} 중앙값 {statistics.median(v):.0f} ms" for k, v in timings.items())
        trials.append({"id": func.__name__, "title": title, "expect": expect, "runs": args.repeat, "passed": passed,
                       "ok": passed == args.repeat, "note": note, "failures": failures})
        print(func.__name__, f"{passed}/{args.repeat}", note, failures[:1], flush=True)
    result = {"runtime": args.runtime, "repeat": args.repeat, "trials": trials,
              "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
              "note": "시험마다 새 상태 폴더와 새 가상 차량에서 시작했습니다. 한 대의 컴퓨터, 프로세스 한 벌에서의 결과입니다."}
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    main()
