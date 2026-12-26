"""Deploy an approved artifact to a bench, verify it there, and restore the previous release if it is unhealthy.

Rules this module enforces:
- Only a run whose gate approved, and whose human approval carries the same evidence digest, can be deployed.
- Under the lane's own gate, the bench's vehicle versions must be among the environments the run passed.
  The two weaker gates exist to show what they let through; they skip that check by definition, the release
  records which gate was used, and the bench's health check is then the only thing between the patch and the car.
- One request key deploys at most once per bench; a repeat returns the first outcome, and a key reused for
  something else is refused.
- A bench runs one deployment at a time.
- Whatever goes wrong while rolling out, the release ends in a terminal state and the previous one is restored.
- After a crash, `recover` closes unfinished releases and stops their processes; a bench is brought back to its
  last healthy release when it is next used.
"""

from __future__ import annotations

import fcntl
import http.client
import json
import os
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .. import pipeline, workspace
from ..matrix import runner
from . import ledger as ledger_module

PROBES = 3


class Refused(workspace.LaneError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class Deployer:
    def __init__(self, ledger, runtime, store: Path, canary: dict | None = None):
        self.ledger, self.runtime, self.store = ledger, runtime, Path(store)
        self.canary = canary or runner.scenarios("develop")[0]
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / "locks").mkdir(exist_ok=True)
        self._images: dict[str, str] = {}

    # --- artifacts -------------------------------------------------------------

    def artifact_dir(self, digest: str) -> Path:
        return self.store / "artifacts" / digest.removeprefix("sha256:")

    def put_artifact(self, bundle: Path, digest: str) -> None:
        """Store a bundle under its content digest. A stored copy that no longer matches its digest is replaced."""
        target = self.artifact_dir(digest)
        if target.is_dir():
            if "sha256:" + workspace.tree_digest(target, everything=True) == digest:
                return
            shutil.rmtree(target)
        staging = target.with_name(target.name + f".{os.getpid()}.{time.time_ns()}")
        staging.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(bundle, staging)
        if "sha256:" + workspace.tree_digest(staging, everything=True) != digest:
            shutil.rmtree(staging)
            raise workspace.LaneError("아티팩트 내용이 기록된 해시와 다릅니다.")
        try:
            os.replace(staging, target)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)  # another writer stored the same content first

    # --- benches ---------------------------------------------------------------

    @contextmanager
    def _bench_lock(self, bench: str, wait: bool = True):
        with (self.store / "locks" / bench).open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                raise Refused("busy", f"{bench}에서 다른 배포가 진행 중입니다.") from None
            yield

    def provision(self, bench: str, vss: str, broker: str, actor: str) -> dict:
        """Create a bench or change its vehicle versions. The running app keeps running against the new vehicle."""
        environment = runner.Environment.parse(f"vss{vss}+kdb{broker}")
        if not bench.isidentifier() or len(bench) > 32:
            raise workspace.LaneError("벤치 이름은 영문자, 숫자, 밑줄 32자 이내입니다.")
        with self._bench_lock(bench):
            with self.ledger.write() as conn:
                conn.execute("INSERT INTO benches(name,vss,broker,active,updated_at) VALUES(?,?,?,NULL,?) "
                             "ON CONFLICT(name) DO UPDATE SET vss=excluded.vss, broker=excluded.broker, "
                             "updated_at=excluded.updated_at", (bench, vss, broker, ledger_module.now()))
                self.ledger.event(conn, actor, "provision", bench, {"env": environment.id})
            port = self.runtime.start_vehicle(bench, environment, self.canary)
            active = self.ledger.one("SELECT r.* FROM benches b JOIN releases r ON r.id=b.active WHERE b.name=?", (bench,))
            if active:
                try:
                    self._start(bench, active, port)
                except Exception as exc:  # noqa: BLE001 - the status below reports the app as down
                    with self.ledger.write() as conn:
                        self.ledger.event(conn, actor, "provision:app_failed", bench, {"reason": str(exc)[:300]})
        return self.status(bench)

    def wake(self, bench: str) -> None:
        """Restart a bench whose processes were stopped to save memory. The ledger decides what runs."""
        from ..matrix import vehicle

        if not self.exists(bench) or self.runtime.port(bench, "vehicle") is not None:
            return
        with self._bench_lock(bench):
            # Read again under the lock: a deploy may have run, or another request may have woken the bench.
            row = self.ledger.one("SELECT * FROM benches WHERE name=?", (bench,))
            if not row or self.runtime.port(bench, "vehicle") is not None:
                return
            port = self.runtime.start_vehicle(bench, runner.Environment(row["vss"], row["broker"]), self.canary)
            if row["active"]:
                self._restore(bench, row, port, vehicle)

    def exists(self, bench: str) -> bool:
        return self.ledger.one("SELECT name FROM benches WHERE name=?", (bench,)) is not None

    def sleep(self, bench: str) -> None:
        with self._bench_lock(bench):
            self.runtime.stop(bench, "app")
            self.runtime.stop(bench, "vehicle")

    def status(self, bench: str) -> dict:
        row = self.ledger.one("SELECT * FROM benches WHERE name=?", (bench,))
        if not row:
            raise workspace.LaneError(f"벤치 {bench}가 없습니다.")
        active = self.ledger.one("SELECT * FROM releases WHERE id=?", (row["active"],)) if row["active"] else None
        health = self._health(bench, row) if active else None
        return {"name": bench, "vss": row["vss"], "broker": row["broker"], "env": f"vss{row['vss']}+kdb{row['broker']}",
                "active": active and {**active, "detail": json.loads(active["detail"])}, "health": health,
                "runtime": self.runtime.name}

    def _health(self, bench: str, row: dict) -> dict:
        """Smoke check on the bench: the app must answer and agree with the bench's known vehicle state."""
        from ..matrix import vehicle

        release = self.ledger.one("SELECT run_id FROM releases WHERE id=?", (row["active"],)) if row.get("active") else None
        port = self.runtime.port(bench, "app")
        if port is None:
            return {"ok": False, "reason": "앱 프로세스가 없습니다.", "checks": []}
        run = self.ledger.run(release["run_id"]) if release else None
        return self._probe(port, row["vss"], run["case"]["app"] if run else None, vehicle)

    def _probe(self, port: int, vss: str, app_name: str | None, vehicle, alive=None, owner=None) -> dict:
        try:
            runtime_wait(port, alive, owner)
            status, body = runner.fetch(port, "/view")
        except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
            return {"ok": False, "reason": f"응답 없음: {type(exc).__name__}", "checks": []}
        if status != 200:
            error = body.get("error") if isinstance(body, dict) else body
            return {"ok": False, "reason": f"HTTP {status}: {json.dumps(error, ensure_ascii=False)[:200]}", "checks": []}
        if not app_name:
            return {"ok": True, "reason": "", "checks": []}
        _, carried = vehicle.encode(self.canary, vss)
        checks = runner.compare(workspace.app(app_name), self.canary["id"], carried, status, body)
        bad = [c for c in checks if not c["ok"]]
        reason = "; ".join(f"{c['field']}: 기대 {c['expected']}, 실제 {c['actual']}" for c in bad[:3])
        return {"ok": not bad, "reason": reason, "checks": checks}

    # --- deploy ----------------------------------------------------------------

    def _start(self, bench: str, release: dict, vehicle_port: int) -> int:
        run = self.ledger.run(release["run_id"])
        bundle = self.artifact_dir(release["artifact"])
        if not bundle.is_dir() or "sha256:" + workspace.tree_digest(bundle, everything=True) != release["artifact"]:
            raise workspace.LaneError("저장된 아티팩트가 없거나 해시가 다릅니다.")
        language = workspace.app(run["case"]["app"]).language
        if self.runtime.name == "docker":
            image = self.runtime.image(bundle, release["artifact"], language)
            self._images[bench] = image
            return self.runtime.start_app(bench, bundle, language, vehicle_port, image)
        return self.runtime.start_app(bench, bundle, language, vehicle_port)

    def _set(self, release_id: int, state: str, actor: str, **detail) -> None:
        with self.ledger.write() as conn:
            row = conn.execute("SELECT bench, detail FROM releases WHERE id=?", (release_id,)).fetchone()
            merged = {**json.loads(row["detail"]), **detail}
            finished = ledger_module.now() if state in ledger_module.TERMINAL else None
            conn.execute("UPDATE releases SET state=?, detail=?, finished_at=COALESCE(?, finished_at) WHERE id=?",
                         (state, json.dumps(merged, ensure_ascii=False), finished, release_id))
            if state == "active":
                conn.execute("UPDATE benches SET active=?, updated_at=? WHERE name=?",
                             (release_id, ledger_module.now(), row["bench"]))
            self.ledger.event(conn, actor, "release:" + state, f"{row['bench']}#{release_id}", detail)

    def _check(self, conn, bench: str, run_id: str, policy: str) -> tuple[dict, dict]:
        row = conn.execute("SELECT * FROM benches WHERE name=?", (bench,)).fetchone()
        if not row:
            raise Refused("no_bench", f"벤치 {bench}가 없습니다.")
        stored = conn.execute("SELECT data FROM runs WHERE id=?", (run_id,)).fetchone()
        if not stored:
            raise Refused("no_run", "검증 실행 기록이 없습니다.")
        run = json.loads(stored["data"])
        if pipeline.evidence_digest(run) != run["evidence_sha256"]:
            raise Refused("tampered", "검증 기록이 저장 이후 바뀌었습니다.")
        if policy not in run["gates"]:
            raise Refused("no_policy", "알 수 없는 판정 방식입니다.")
        if run["gates"][policy]["decision"] != "approve":
            raise Refused("held", "판정이 보류인 실행은 배포할 수 없습니다.")
        if not run["candidate"]["digest"]:
            raise Refused("no_artifact", "빌드된 아티팩트가 없습니다.")
        approval = conn.execute("SELECT * FROM approvals WHERE run_id=?", (run_id,)).fetchone()
        if not approval or approval["evidence"] != run["evidence_sha256"]:
            raise Refused("not_approved", "이 검증 결과에 대한 사람의 승인이 없습니다.")
        env = f"vss{row['vss']}+kdb{row['broker']}"
        if policy == "lane":
            passed = {c["env"] for c in run["cells"] if c["artifact"] == "candidate" and c["status"] == "pass"}
            if env not in passed:
                raise Refused("not_verified_for_bench", f"이 실행은 {env}에서 통과한 기록이 없습니다.")
        return dict(row), run

    def approve(self, run_id: str, actor: str, evidence: str) -> None:
        with self.ledger.write() as conn:
            stored = conn.execute("SELECT evidence, decision FROM runs WHERE id=?", (run_id,)).fetchone()
            if not stored:
                raise Refused("no_run", "검증 실행 기록이 없습니다.")
            if stored["evidence"] != evidence:
                raise Refused("stale", "승인하려는 검증 결과가 현재 기록과 다릅니다.")
            conn.execute("INSERT OR REPLACE INTO approvals VALUES(?,?,?,?)", (run_id, evidence, actor, ledger_module.now()))
            self.ledger.event(conn, actor, "approve", run_id, {"evidence": evidence})

    def deploy(self, bench: str, run_id: str, key: str, actor: str, policy: str = "lane", wait: bool = True) -> dict:
        """Returns the release row. `replayed` is true when this key already deployed."""
        if not key or len(key) > 100:
            raise workspace.LaneError("요청 키가 필요합니다.")
        if not self.exists(bench):
            raise Refused("no_bench", f"벤치 {bench}가 없습니다.")
        try:
            with self._bench_lock(bench, wait):
                return self._deploy_locked(bench, run_id, key, actor, policy)
        except Refused as exc:
            # Busy with this very request (a retry while the first is still rolling out): report it, do not refuse.
            mine = self._replay(bench, key, "deploy", run_id) if exc.code == "busy" else None
            if mine:
                return mine
            raise

    def _replay(self, bench: str, key: str, kind: str, run_id: str | None = None) -> dict | None:
        """The release this key already produced on this bench, or None. A key means one request, not two."""
        row = self.ledger.one("SELECT * FROM releases WHERE bench=? AND key=?", (bench, key))
        if not row:
            return None
        if row["kind"] != kind or (run_id is not None and row["run_id"] != run_id):
            raise Refused("key_reused", "이 요청 키는 다른 요청에 이미 쓰였습니다.")
        return {**row, "detail": json.loads(row["detail"]), "replayed": True}

    def _deploy_locked(self, bench: str, run_id: str, key: str, actor: str, policy: str) -> dict:
        mine = self._replay(bench, key, "deploy", run_id)
        if mine:
            return mine
        try:
            with self.ledger.write() as conn:
                bench_row, run = self._check(conn, bench, run_id, policy)
                cursor = conn.execute(
                    "INSERT INTO releases(bench,run_id,artifact,kind,state,key,actor,previous,started_at,detail) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (bench, run_id, run["candidate"]["digest"], "deploy", "pending", key, actor, bench_row["active"],
                     ledger_module.now(), json.dumps({"policy": policy, "env": f"vss{bench_row['vss']}+kdb{bench_row['broker']}"})))
                release_id = cursor.lastrowid
                self.ledger.event(conn, actor, "release:pending", f"{bench}#{release_id}",
                                  {"run": run_id, "artifact": run["candidate"]["digest"], "key": key})
        except sqlite3.IntegrityError:
            return {**self._release(bench, key), "replayed": True}
        except Refused as exc:
            with self.ledger.write() as conn:
                self.ledger.event(conn, actor, "release:refused", bench, {"run": run_id, "code": exc.code, "key": key})
            raise
        return {**self._roll_out(bench, bench_row, release_id, actor), "replayed": False}

    def _release(self, bench: str, key: str) -> dict:
        row = self.ledger.one("SELECT * FROM releases WHERE bench=? AND key=?", (bench, key))
        return {**row, "detail": json.loads(row["detail"])}

    def _roll_out(self, bench: str, bench_row: dict, release_id: int, actor: str) -> dict:
        from ..matrix import vehicle

        release = self.ledger.one("SELECT * FROM releases WHERE id=?", (release_id,))
        run = self.ledger.run(release["run_id"])
        start = time.perf_counter()
        vehicle_port = None
        self._set(release_id, "starting", actor)
        _crash_point("starting")
        # Nothing may escape from here: a release that started must end as active, rolled back or failed.
        try:
            vehicle_port = self.runtime.port(bench, "vehicle")
            if vehicle_port is None:
                vehicle_port = self.runtime.start_vehicle(
                    bench, runner.Environment(bench_row["vss"], bench_row["broker"]), self.canary)
            port = self._start(bench, release, vehicle_port)
            health = {"ok": False, "reason": "점검 전"}
            for _ in range(PROBES):
                health = self._probe(port, bench_row["vss"], run["case"]["app"], vehicle,
                                     alive=lambda: self.runtime.port(bench, "app") == port,
                                     owner=lambda: self.runtime.listening(bench, "app"))
                if not health["ok"]:
                    break
            if health["ok"] and self.runtime.port(bench, "app") != port:
                # Something answered on that port, but it is not the process this release started.
                health = {"ok": False, "reason": "앱 프로세스가 기동 직후 종료되었습니다.", "checks": []}
        except Exception as exc:  # noqa: BLE001
            health = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"[:300], "checks": []}
        _crash_point("verifying")
        ms = round((time.perf_counter() - start) * 1000)
        # What actually ran: the runtime, and for containers the image built from the verified bundle.
        ran = {"runtime": self.runtime.name, "image": self._images.pop(bench, None)}
        if health["ok"]:
            self._set(release_id, "active", actor, health=health, ms=ms, **ran)
            return self._release(bench, release["key"])

        log = self.runtime.log(bench, "app")[-1500:]
        try:
            restored = self._restore(bench, bench_row, vehicle_port, vehicle)
        except Exception as exc:  # noqa: BLE001
            restored = {"ok": False, "release": bench_row["active"], "reason": f"{type(exc).__name__}: {exc}"[:300]}
        state = "rolled_back" if restored["ok"] else "failed"
        self._set(release_id, state, actor, health=health, ms=ms, app_log=log, restored=restored,
                  rollback_ms=round((time.perf_counter() - start) * 1000) - ms, **ran)
        return self._release(bench, release["key"])

    def _restore(self, bench: str, bench_row: dict, vehicle_port: int | None, vehicle) -> dict:
        """Bring back the release that was active before. With none, the bench is left without an app."""
        self.runtime.stop(bench, "app")
        previous = self.ledger.one("SELECT * FROM releases WHERE id=?", (bench_row["active"],)) if bench_row["active"] else None
        if not previous:
            return {"ok": True, "release": None, "reason": "이전 릴리스가 없어 앱을 내렸습니다."}
        try:
            if vehicle_port is None:
                vehicle_port = self.runtime.start_vehicle(
                    bench, runner.Environment(bench_row["vss"], bench_row["broker"]), self.canary)
            port = self._start(bench, previous, vehicle_port)
            run = self.ledger.run(previous["run_id"])
            health = self._probe(port, bench_row["vss"], run["case"]["app"], vehicle)
        except Exception as exc:  # noqa: BLE001
            health = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"[:300]}
        return {"ok": health["ok"], "release": previous["id"], "artifact": previous["artifact"], "reason": health["reason"]}

    def rollback(self, bench: str, key: str, actor: str) -> dict:
        """Manual rollback: a new release row that re-deploys the previous healthy artifact."""
        with self._bench_lock(bench):
            mine = self._replay(bench, key, "rollback")
            if mine:
                return mine
            status = self.status(bench)
            current = status["active"]
            if not current or not current["previous"]:
                raise Refused("nothing_to_restore", "되돌릴 이전 릴리스가 없습니다.")
            target = self.ledger.one("SELECT * FROM releases WHERE id=?", (current["previous"],))
            try:
                with self.ledger.write() as conn:
                    cursor = conn.execute(
                        "INSERT INTO releases(bench,run_id,artifact,kind,state,key,actor,previous,started_at,detail) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (bench, target["run_id"], target["artifact"], "rollback", "pending", key, actor,
                         target["previous"], ledger_module.now(), json.dumps({"restores": target["id"], "replaces": current["id"]})))
                    release_id = cursor.lastrowid
                    self.ledger.event(conn, actor, "release:pending", f"{bench}#{release_id}", {"rollback_of": current["id"]})
            except sqlite3.IntegrityError:
                return {**self._release(bench, key), "replayed": True}
            row = self.ledger.one("SELECT * FROM benches WHERE name=?", (bench,))
            return {**self._roll_out(bench, row, release_id, actor), "replayed": False}

    # --- recovery --------------------------------------------------------------

    def recover(self, actor: str = "recovery") -> list[dict]:
        """Run at start-up. Unfinished releases become `interrupted` and every recorded process is stopped.

        Benches are left asleep: `wake` restores a bench from the ledger when it is next used. Starting them all here
        would make start-up time grow with every bench ever created, and one bad bench would keep the server down.
        """
        report = []
        marks = ",".join("?" * len(ledger_module.TERMINAL))
        for bench in self.ledger.read("SELECT * FROM benches"):
            name = bench["name"]
            try:
                with self._bench_lock(name):
                    stuck = self.ledger.read(f"SELECT id FROM releases WHERE bench=? AND state NOT IN ({marks})",
                                             (name, *ledger_module.TERMINAL))
                    for row in stuck:
                        self._set(row["id"], "interrupted", actor, reason="배포 도중 프로세스가 종료됨")
                    self.runtime.stop(name, "app")
                    self.runtime.stop(name, "vehicle")
                    self.runtime.reap(name)
                report.append({"bench": name, "interrupted": [r["id"] for r in stuck], "active": bench["active"]})
            except Exception as exc:  # noqa: BLE001 - one bench must not stop the others from recovering
                with self.ledger.write() as conn:
                    self.ledger.event(conn, actor, "recover:failed", name, {"reason": f"{type(exc).__name__}: {exc}"[:300]})
                report.append({"bench": name, "error": str(exc)[:300]})
        return report


def runtime_wait(port: int, alive=None, owner=None) -> None:
    from .runtime import _wait

    _wait(port, 15, alive, owner)


def _crash_point(name: str) -> None:
    """Test hook: lets the reliability experiment kill the process at a chosen point."""
    if os.environ.get("RELEASELANE_CRASH_AT") == name:
        os.kill(os.getpid(), 9)
