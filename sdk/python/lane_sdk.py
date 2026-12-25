"""Small runtime for vehicle-data apps written in Python.

An app defines `view(vehicle) -> dict`. The runtime answers GET /view with it and
logs every signal read as one JSON line, which is what the lane later uses to
connect a wrong output to the contract change behind it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class SignalError(Exception):
    """A signal could not be read. `kind` is not_found, no_value or broker."""

    def __init__(self, kind: str, path: str, message: str = ""):
        self.kind, self.path = kind, path
        super().__init__(message or f"{kind}: {path}")


@dataclass(frozen=True)
class SignalInfo:
    datatype: str
    unit: str | None


def log(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), file=sys.stderr, flush=True)


class Vehicle:
    """Signals of the connected Databroker."""

    def __init__(self, host: str, port: int):
        from kuksa_client.grpc import VSSClient

        self._client = VSSClient(host, port, ensure_startup_connection=False)
        self._client.connect()
        self._lock = threading.Lock()

    def _call(self, method: str, path: str):
        from kuksa_client.grpc import VSSClientError

        try:
            with self._lock:
                return getattr(self._client, method)([path])[path]
        except VSSClientError as exc:
            reason = str(exc.error.get("reason", ""))
            missing = exc.error.get("code") in (404, 5) or "not_found" in reason.lower()
            kind = "not_found" if missing else "broker"
            log("read_failed", path=path, kind=kind, message=str(exc.error))
            raise SignalError(kind, path) from None

    def get(self, path: str):
        """Current value of a signal. Raises SignalError if it does not exist or has no value yet."""
        point = self._call("get_current_values", path)
        if point is None or point.value is None:
            log("read_failed", path=path, kind="no_value")
            raise SignalError("no_value", path)
        log("read", path=path, value=point.value)
        return point.value

    def describe(self, path: str) -> SignalInfo:
        """Datatype and unit the connected vehicle declares for a signal."""
        meta = self._call("get_metadata", path)
        info = SignalInfo(meta.data_type.name.lower(), meta.unit)
        log("describe", path=path, datatype=info.datatype, unit=info.unit)
        return info


class FakeVehicle:
    """In-memory stand-in for unit tests. `info` maps a path to (datatype, unit)."""

    def __init__(self, values: dict, info: dict | None = None):
        self._values, self._info = values, info or {}

    def get(self, path: str):
        if path not in self._values:
            raise SignalError("not_found", path)
        return self._values[path]

    def describe(self, path: str) -> SignalInfo:
        if path not in self._info:
            raise SignalError("not_found", path)
        return SignalInfo(*self._info[path])


def serve(view) -> None:
    host, port = os.environ.get("KUKSA_ADDRESS", "127.0.0.1:55555").rsplit(":", 1)
    vehicle = Vehicle(host, int(port))

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/healthz":
                return self._reply(200, {"status": "ok"})
            if self.path != "/view":
                return self._reply(404, {"error": {"kind": "route", "path": self.path}})
            try:
                self._reply(200, view(vehicle))
            except SignalError as exc:
                self._reply(503, {"error": {"kind": exc.kind, "path": exc.path}})
            except Exception as exc:  # the app's own bug: report it instead of dropping the connection
                log("app_error", type=type(exc).__name__, message=str(exc))
                self._reply(500, {"error": {"kind": "app", "message": f"{type(exc).__name__}: {exc}"}})

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((os.environ.get("LISTEN_HOST", "127.0.0.1"), int(os.environ.get("PORT", "8080"))), Handler)
    log("ready", broker=f"{host}:{port}")
    server.serve_forever()
