"""A small bounded job queue: one verification at a time, progress readable while it runs."""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor


class Busy(RuntimeError):
    pass


class Jobs:
    def __init__(self, workers: int = 1, waiting: int = 6, keep: int = 200):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="lane-job")
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, dict] = OrderedDict()
        self._waiting, self._keep = waiting, keep

    def submit(self, kind: str, subject: str, work) -> dict:
        """`work(report)` runs on the worker; `report(stage, detail)` records progress."""
        with self._lock:
            if sum(j["state"] == "queued" for j in self._jobs.values()) >= self._waiting:
                raise Busy("대기 중인 작업이 많습니다. 잠시 뒤 다시 실행해 주세요.")
            job = {"id": uuid.uuid4().hex[:12], "kind": kind, "subject": subject, "state": "queued", "stage": None,
                   "progress": [], "result": None, "error": None, "queued_at": time.time(), "started_at": None,
                   "finished_at": None}
            self._jobs[job["id"]] = job
            while len(self._jobs) > self._keep:
                oldest = next(iter(self._jobs))
                if self._jobs[oldest]["state"] in ("queued", "running"):
                    break
                del self._jobs[oldest]

        def report(stage: str, detail=None) -> None:
            with self._lock:
                job["stage"] = stage
                job["progress"].append({"stage": stage, "detail": detail, "at": round(time.time() - job["started_at"], 3)})

        def run() -> None:
            with self._lock:
                job.update(state="running", started_at=time.time())
            try:
                result = work(report)
                with self._lock:
                    job.update(state="done", result=result)
            except Exception as exc:  # the job record is the error channel
                with self._lock:
                    job.update(state="error", error=f"{type(exc).__name__}: {exc}"[:500])
            finally:
                with self._lock:
                    job["finished_at"] = time.time()

        self._pool.submit(run)
        return self.get(job["id"])

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            ahead = 0
            for other in self._jobs.values():
                if other is job:
                    break
                ahead += other["state"] in ("queued", "running")
            return {**job, "progress": list(job["progress"]), "ahead": ahead if job["state"] == "queued" else 0}


class RateLimit:
    """Sliding window per client. Keeps the public demo usable when one visitor hammers it."""

    def __init__(self, limit: int, seconds: float = 60, clients: int = 2000):
        self.limit, self.seconds, self.clients = limit, seconds, clients
        self._hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(client, deque())
            self._hits.move_to_end(client)
            while len(self._hits) > self.clients:
                self._hits.popitem(last=False)
            while hits and now - hits[0] > self.seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True
