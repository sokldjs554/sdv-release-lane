"""HTTP API of the workbench.

Two modes. `public` (default) executes only source the repository already contains: prepared
patches and model proposals produced from fixed prompts. `local` also accepts a patch or edited
files from the person at the keyboard, which means running their code, so it is off by default,
answers only to local host names, and refuses requests that another web site makes on the user's behalf.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import __version__, catalog, toolchain, workspace
from ..contract import diff as contract_diff
from ..contract import vss
from ..impact import analyze
from ..lane import Lane
from ..matrix import runner
from ..release import gate
from ..repair import llm, loop
from .jobs import Busy, Jobs, RateLimit

SESSION = re.compile(r"[a-f0-9]{16}")
KEY = re.compile(r"[A-Za-z0-9_.:-]{6,80}")
LOCAL_HOSTS = "localhost,127.0.0.1,[::1]"


@dataclass
class Settings:
    mode: str = field(default_factory=lambda: os.environ.get("RELEASELANE_MODE", "public"))
    token: str | None = field(default_factory=lambda: os.environ.get("RELEASELANE_TOKEN") or None)
    cors: str | None = field(default_factory=lambda: os.environ.get("RELEASELANE_CORS") or None)
    benches: int = field(default_factory=lambda: int(os.environ.get("RELEASELANE_BENCHES", "4")))
    # Host names this server answers to. Local mode runs the user's code, so it must not answer to a name an
    # outside page can point at 127.0.0.1 (DNS rebinding). Public mode runs only repository code and takes any name.
    hosts: str | None = field(default_factory=lambda: os.environ.get("RELEASELANE_HOSTS") or None)
    # Deploying with the two weaker gates is a demonstration of what they let through. It can be switched off.
    legacy_gates: bool = field(default_factory=lambda: os.environ.get("RELEASELANE_LEGACY_GATES", "1") != "0")
    web: Path = field(default_factory=lambda: workspace.ROOT / "web")

    @property
    def local(self) -> bool:
        return self.mode == "local"

    @property
    def allowed_hosts(self) -> set[str] | None:
        names = self.hosts or (LOCAL_HOSTS if self.local else "*")
        return None if names.strip() == "*" else {n.strip().lower() for n in names.split(",") if n.strip()}

    @property
    def max_environments(self) -> int:
        return len(runner.ALL) if self.local else 8


def create_app(lane: Lane | None = None, settings: Settings | None = None, model="env") -> FastAPI:
    """`model` is an LLM client, None for no model, or "env" to read RELEASELANE_LLM_* variables."""
    settings = settings or Settings()
    if settings.mode not in ("public", "local"):
        raise ValueError("RELEASELANE_MODE must be public or local")
    lane = lane or Lane()
    model = llm.from_env() if model == "env" else (model or None)
    jobs = Jobs()
    limits = RateLimit(60 if settings.local else 20)
    reads = RateLimit(600 if settings.local else 240)
    live_proposals: dict[str, dict] = {}
    proposal_numbers = itertools.count(1)
    chain_check = {"at": 0.0, "value": (True, 0)}
    secret = _secret(lane.state)
    bench_used: dict[str, float] = {}
    bench_lock = threading.Lock()
    started = time.time()
    app = FastAPI(title="ReleaseLane", version=__version__, docs_url="/api/docs", redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.state.lane, app.state.jobs, app.state.settings = lane, jobs, settings

    @app.exception_handler(workspace.LaneError)
    async def lane_error(_: Request, exc: workspace.LaneError):
        code = getattr(exc, "code", "invalid")
        return JSONResponse({"error": {"code": code, "message": str(exc)}}, status_code=409 if code != "invalid" else 400)

    @app.exception_handler(Busy)
    async def busy(_: Request, exc: Busy):
        return JSONResponse({"error": {"code": "busy", "message": str(exc)}}, status_code=429)

    def hostname(value: str) -> str:
        value = value.strip().lower()
        if value.startswith("["):  # IPv6 literal, with or without a port
            return value.split("]")[0] + "]"
        return value.split(":", 1)[0]

    @app.middleware("http")
    async def headers(request: Request, call_next):
        api = request.url.path.startswith("/api/")
        allowed = settings.allowed_hosts
        if allowed is not None and hostname(request.headers.get("host", "")) not in allowed:
            return JSONResponse({"error": {"code": "host", "message": "이 주소로는 접근할 수 없습니다."}}, status_code=400)
        origin = request.headers.get("origin")
        if api and origin and request.method not in ("GET", "HEAD", "OPTIONS"):
            # A browser sends Origin with every cross-site write. Only this server's own pages, or the one
            # origin named in RELEASELANE_CORS, may change state.
            # A port forwarder may rewrite Origin or Host (GitHub Codespaces does), so the browser's own verdict counts
            # too: Sec-Fetch-Site is set by the browser and a page cannot forge it.
            own = (origin.split("://", 1)[-1].lower() == request.headers.get("host", "").lower()
                   or request.headers.get("sec-fetch-site", "").lower() == "same-origin")
            if not own and origin != settings.cors:
                return JSONResponse({"error": {"code": "origin", "message": "다른 사이트에서 온 요청입니다."}}, status_code=403)
        if api and not reads.allow(client(request)):
            return JSONResponse({"error": {"code": "rate", "message": "요청이 너무 잦습니다. 잠시 뒤 다시 시도해 주세요."}},
                                status_code=429)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        if api:
            response.headers["Cache-Control"] = "no-store"
            if settings.cors:
                response.headers["Access-Control-Allow-Origin"] = settings.cors
                response.headers["Access-Control-Allow-Headers"] = "content-type, authorization, x-lane-session"
                response.headers["Vary"] = "Origin"
        return response

    @app.options("/api/{rest:path}", include_in_schema=False)
    def preflight(rest: str):
        return Response(status_code=204 if settings.cors else 404)

    def client(request: Request) -> str:
        """The peer address. Behind a reverse proxy the server is started with RELEASELANE_TRUST_PROXY=1, and the
        web server then fills this in from the proxy's header; a header sent by the client is never read here."""
        return request.client.host if request.client else "?"

    def writer(request: Request) -> str:
        """Every state-changing call passes here: optional token, then the rate limit."""
        if settings.token:
            given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(given.encode(), settings.token.encode()):
                raise HTTPException(401, "토큰이 필요합니다.")
        who = client(request)
        if not limits.allow(who):
            raise HTTPException(429, "요청이 너무 잦습니다. 1분 뒤 다시 시도해 주세요.")
        return "developer" if settings.local else "visitor:" + hashlib.sha256(who.encode()).hexdigest()[:8]

    def bench_name(request: Request) -> str:
        if settings.local:
            return "bench"
        session = request.headers.get("x-lane-session", "")
        if not SESSION.fullmatch(session):
            raise HTTPException(400, "세션 값이 필요합니다.")
        # The session value is the visitor's only key to their bench, and bench names appear in the public ledger,
        # so the name is a keyed hash of it rather than the value itself.
        return "s_" + hmac.new(secret, session.encode(), hashlib.sha256).hexdigest()[:16]

    def touch(bench: str) -> None:
        """Keep at most `settings.benches` benches running; the least recently used one is put to sleep."""
        with bench_lock:
            bench_used[bench] = time.time()
            idle = sorted(bench_used, key=bench_used.get)[: max(0, len(bench_used) - settings.benches)]
            for name in idle:
                del bench_used[name]
        for name in idle:
            lane.deployer.sleep(name)

    def lane_view(case: workspace.Case) -> dict:
        data = catalog.base(case.id)
        sources = [{k: v for k, v in p.items() if k != "patch"} for p in catalog.patches(case.id).values()]
        sources += [{k: v for k, v in p.items() if k != "patch"} for p in catalog.recorded_proposals(case.id).values()]
        sources += [{k: v for k, v in p.items() if k != "patch"} for p in live_proposals.values() if p["lane"] == case.id]
        return {"lane": catalog.lane_summary(case), "analysis": data["analysis"], "files": data["files"],
                "sources": sources, "editable": list(workspace.app(case.app).editable),
                "environments": [e.id for e in runner.ALL]}

    def resolve(case: workspace.Case, source: dict) -> tuple[str, dict]:
        """Turn the request's source into a patch. Public mode accepts only patches the server already holds."""
        if not isinstance(source, dict):
            raise workspace.LaneError("수정안 형식이 잘못되었습니다.")
        kind = source.get("kind", "none")
        if kind == "none":
            return "", {"kind": "none"}
        if kind in ("catalog", "recorded_proposal", "live_proposal"):
            pool = {"catalog": catalog.patches(case.id), "recorded_proposal": catalog.recorded_proposals(case.id),
                    "live_proposal": {k: v for k, v in live_proposals.items() if v["lane"] == case.id}}[kind]
            row = pool.get(str(source.get("id")))
            if row is None:
                raise workspace.LaneError("이 레인에 없는 수정안입니다.")
            return row["patch"], {k: row.get(k) for k in ("kind", "id", "model", "arm", "attempt") if row.get(k) is not None}
        if not settings.local:
            raise HTTPException(403, "공개 서버는 저장소에 있는 수정안만 실행합니다. 직접 작성한 코드는 로컬 모드에서 실행하세요.")
        if kind == "patch":
            patch = str(source.get("patch", ""))
            if len(patch) > 200_000:
                raise workspace.LaneError("패치가 너무 큽니다.")
            return patch, {"kind": "manual"}
        if kind == "files":
            return files_to_patch(case, source.get("files") or {}), {"kind": "manual"}
        raise workspace.LaneError("알 수 없는 수정안 종류입니다.")

    def files_to_patch(case: workspace.Case, files: dict) -> str:
        allowed = set(workspace.app(case.app).editable)
        with tempfile.TemporaryDirectory(prefix="lane-edit-") as name:
            root = workspace.checkout(case, Path(name) / "co")
            for path, content in files.items():
                if path not in allowed or not isinstance(content, str) or len(content) > 100_000:
                    raise workspace.LaneError(f"편집할 수 없는 파일입니다: {path}")
                (root / path).write_text(content)
            return workspace.diff(root)

    # --- read ------------------------------------------------------------------

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    @app.get("/api/meta")
    def meta():
        return {"version": __version__, "mode": settings.mode, "live": True, "runtime": lane.runtime.name,
                "token_required": bool(settings.token), "started_at": started, "revision": workspace.revision(),
                "limits": {"environments": settings.max_environments, "free_editing": settings.local},
                "model": {"available": model is not None, "name": getattr(model, "model", None)},
                "policies": gate.LABELS, "apps": [{"name": n, "title": workspace.app(n).title,
                                                  "language": workspace.app(n).language,
                                                  "home": dict(zip(("vss", "broker"), workspace.home(n), strict=True))}
                                                 for n in workspace.apps()],
                **catalog.toolchain_view()}

    @app.get("/api/lanes")
    def lanes():
        rows = []
        for case in workspace.cases().values():
            report = catalog.base(case.id)["analysis"]
            rows.append({**catalog.lane_summary(case), "impact": report["impact"],
                         "changes": len(report["changes"]), "files": report["files"]})
        return {"lanes": rows}

    @app.get("/api/lanes/{lane_id}")
    def lane_detail(lane_id: str):
        return lane_view(workspace.case(lane_id))

    @app.post("/api/lanes/{lane_id}/preview")
    def preview(lane_id: str, request: Request, body: dict = Body(...)):
        patch, origin = resolve(workspace.case(lane_id), body.get("source") or {})
        return {"patch": patch, "sha256": hashlib.sha256(patch.encode()).hexdigest(), "origin": origin}

    @app.get("/api/contracts/diff")
    def contracts_diff(old: str = Query(alias="from"), new: str = Query(alias="to"), q: str = "", limit: int = 200):
        if old not in toolchain.CONTRACTS or new not in toolchain.CONTRACTS:
            raise workspace.LaneError("지원하지 않는 계약 버전입니다.")
        changes = contract_diff.compare(vss.load(old), vss.load(new))
        counts: dict[str, int] = {}
        for change in changes:
            counts[f"{change.kind}:{change.impact}"] = counts.get(f"{change.kind}:{change.impact}", 0) + 1
        needle = q.strip().lower()
        rows = [c for c in changes if needle in c.before.path.lower()] if needle else changes
        rows = sorted(rows, key=lambda c: ({"silent": 0, "loud": 1, "none": 2}[c.impact], c.before.path))
        return {"from": old, "to": new, "total": len(changes), "counts": counts, "matched": len(rows),
                "changes": [c.as_dict() for c in rows[: max(1, min(limit, 500))]]}

    @app.get("/api/fleet")
    def fleet(to_vss: str = Query(alias="vss"), broker: str = "0.7.2"):
        if to_vss not in toolchain.CONTRACTS or broker not in toolchain.BROKERS:
            raise workspace.LaneError("지원하지 않는 버전입니다.")
        return {"vss": to_vss, "broker": broker, "apps": analyze.fleet(to_vss, broker)}

    @app.get("/api/experiments")
    def experiments():
        out = {}
        for path in sorted((workspace.ROOT / "evidence").glob("*.json")):
            if path.stat().st_size < 3_000_000:
                out[path.stem] = json.loads(path.read_text())
        return out

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        found = jobs.get(job_id)
        if found is None:
            raise HTTPException(404, "작업이 없습니다.")
        return found

    @app.get("/api/runs")
    def runs(limit: int = 30):
        rows = lane.ledger.read("SELECT id, case_id, evidence, decision, artifact, created_at, actor FROM runs "
                                "ORDER BY created_at DESC LIMIT ?", (max(1, min(limit, 100)),))
        return {"runs": rows}

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: str):
        run = lane.ledger.run(run_id)
        if run is None:
            raise HTTPException(404, "실행 기록이 없습니다.")
        approval = lane.ledger.one("SELECT actor, at, evidence FROM approvals WHERE run_id=?", (run_id,))
        return {**run, "approval": approval, "stored": True}

    @app.get("/api/ledger")
    def ledger_view(limit: int = 100):
        if time.monotonic() - chain_check["at"] > 5:  # re-hashing the whole chain on every request would not scale
            chain_check.update(at=time.monotonic(), value=lane.ledger.verify_chain())
        intact, count = chain_check["value"]
        return {"intact": intact, "events": count, "recent": lane.ledger.events(max(1, min(limit, 300)))}

    # --- write -----------------------------------------------------------------

    @app.post("/api/lanes/{lane_id}/runs", status_code=202)
    def start_run(lane_id: str, body: dict = Body(...), actor: str = Depends(writer)):
        case = workspace.case(lane_id)
        patch, origin = resolve(case, body.get("source") or {})
        wanted = [runner.Environment.parse(str(e)) for e in (body.get("environments") or [])][:32]
        base_envs = {runner.Environment(case.from_vss, case.from_broker), *runner.required(case)}
        extra = [e for e in dict.fromkeys(wanted) if e not in base_envs]
        if len(base_envs) + len(extra) > settings.max_environments:
            raise workspace.LaneError(f"한 번에 실행할 수 있는 조합은 {settings.max_environments}개까지입니다.")

        def work(report):
            def progress(stage, cells):
                report(stage, None if cells is None else [
                    {"artifact": c["artifact"], "env": c["env"], "status": c["status"], "stage": c["stage"]} for c in cells])
            run = lane.verify(case.id, patch, extra, actor, progress, origin)
            return {"run_id": run["id"], "decision": run["gate"]["decision"]}

        return jobs.submit("verify", case.id, work)

    @app.post("/api/lanes/{lane_id}/proposals", status_code=202)
    def propose(lane_id: str, body: dict = Body(default={}), actor: str = Depends(writer)):
        if model is None:
            raise HTTPException(409, "이 서버에는 모델이 연결되어 있지 않습니다. 기록된 제안을 사용하세요.")
        case = workspace.case(lane_id)
        arm = body.get("arm", "loop")
        if arm not in loop.ARMS:
            raise workspace.LaneError("알 수 없는 제안 방식입니다.")

        def work(report):
            def attempt(row):
                report("attempt", {"attempt": row["attempt"], "decision": row["decision"], "ms": row["ms"],
                                   "apply_errors": row["apply_errors"], "reasons": row.get("reasons", [])})
            result = loop.repair(case, model, arm, attempt)
            made = []
            for row in result["attempts"]:
                if row["error"] or row["apply_errors"] or not row["patch"] or row.get("repeat"):
                    continue
                key = f"live-{next(proposal_numbers)}"
                while len(live_proposals) >= 50:
                    live_proposals.pop(next(iter(live_proposals)))
                live_proposals[key] = {
                    "id": key, "kind": "live_proposal", "lane": case.id, "model": result["model"], "arm": arm,
                    "attempt": row["attempt"], "title": row["explanation"][:200], "patch": row["patch"],
                    "sha256": hashlib.sha256(row["patch"].encode()).hexdigest(), "ms": row["ms"]}
                made.append(key)
            errors = [a["error"] for a in result["attempts"] if a["error"]]
            return {"proposals": made, "attempts": len(result["attempts"]), "errors": errors,
                    "tokens": {"in": result["input_tokens"], "out": result["output_tokens"]}, "usd": result["usd"]}

        return jobs.submit("propose", case.id, work)

    @app.post("/api/runs/{run_id}/approve")
    def approve(run_id: str, body: dict = Body(...), actor: str = Depends(writer)):
        lane.deployer.approve(run_id, actor, str(body.get("evidence_sha256", "")))
        return {"approved": True, "actor": actor}

    @app.get("/api/bench")
    def bench(request: Request):
        name = bench_name(request)
        if lane.ledger.one("SELECT name FROM benches WHERE name=?", (name,)) is None:
            return {"exists": False, "name": name, "runtime": lane.runtime.name, "releases": []}
        touch(name)
        lane.deployer.wake(name)
        return {"exists": True, **lane.deployer.status(name), "releases": lane.ledger.releases(name, 30)}

    @app.post("/api/bench")
    def provision(request: Request, body: dict = Body(...), actor: str = Depends(writer)):
        name = bench_name(request)
        lane.deployer.provision(name, str(body.get("vss")), str(body.get("broker")), actor)
        touch(name)
        return bench(request)

    @app.post("/api/bench/deploy")
    def deploy_run(request: Request, body: dict = Body(...), actor: str = Depends(writer)):
        name, key = bench_name(request), str(body.get("key", ""))
        if not KEY.fullmatch(key):
            raise workspace.LaneError("요청 키 형식이 잘못되었습니다.")
        policy = body.get("policy", "lane")
        if policy not in gate.POLICIES:
            raise workspace.LaneError("알 수 없는 판정 방식입니다.")
        if policy != "lane" and not settings.legacy_gates:
            raise HTTPException(403, "이 서버는 ReleaseLane 판정으로만 배포합니다.")
        if not lane.deployer.exists(name):
            raise workspace.LaneError("시험 차량을 먼저 준비하세요.")
        touch(name)
        lane.deployer.wake(name)
        release = lane.deployer.deploy(name, str(body.get("run_id")), key, actor, policy, wait=False)
        return {"release": release, "bench": bench(request)}

    @app.post("/api/bench/rollback")
    def rollback(request: Request, body: dict = Body(...), actor: str = Depends(writer)):
        name, key = bench_name(request), str(body.get("key", ""))
        if not KEY.fullmatch(key):
            raise workspace.LaneError("요청 키 형식이 잘못되었습니다.")
        if not lane.deployer.exists(name):
            raise workspace.LaneError("시험 차량을 먼저 준비하세요.")
        touch(name)
        lane.deployer.wake(name)
        release = lane.deployer.rollback(name, key, actor)
        return {"release": release, "bench": bench(request)}

    if settings.web.is_dir():
        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(settings.web / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/", StaticFiles(directory=settings.web), name="web")
    return app


def _secret(state: Path) -> bytes:
    """A random key kept with the server's state, so bench names stay the same across restarts."""
    path = Path(state) / "secret"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        staging = path.with_name(f"secret.{os.getpid()}")
        staging.touch(mode=0o600)
        staging.write_bytes(os.urandom(32))
        os.replace(staging, path)
    return path.read_bytes()


def default_app() -> FastAPI:
    """Entry point for `uvicorn releaselane.service.app:default_app --factory`."""

    lane = Lane()
    lane.deployer.recover()
    return create_app(lane)
