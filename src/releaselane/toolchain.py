"""Pinned upstream inputs: COVESA VSS releases and KUKSA Databroker binaries.

Every file is addressed by the SHA-256 in toolchain.lock.json, so a replaced
upstream asset stops the lane instead of silently changing an experiment.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import tempfile
import urllib.request
from pathlib import Path

LOCK = json.loads((Path(__file__).parent / "toolchain.lock.json").read_text())
CONTRACTS = tuple(LOCK["vss"])
BROKERS = tuple(LOCK["broker"])


class ToolchainError(RuntimeError):
    pass


def cache_dir() -> Path:
    return Path(os.environ.get("RELEASELANE_CACHE", Path.home() / ".cache" / "releaselane"))


def _write_atomic(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _download(entry: dict, path: Path) -> bytes:
    if path.is_file():
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() == entry["sha256"]:
            return data
    with urllib.request.urlopen(entry["url"], timeout=60) as response:
        data = response.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != entry["sha256"]:
        raise ToolchainError(f"{entry['url']} has sha256 {actual}, expected {entry['sha256']}")
    _write_atomic(path, data)
    return data


def vss_file(version: str) -> Path:
    if version not in LOCK["vss"]:
        raise ToolchainError(f"VSS {version} is not in toolchain.lock.json")
    path = cache_dir() / "vss" / f"{version}.json"
    _download(LOCK["vss"][version], path)
    return path


def broker_binary(version: str) -> Path:
    if version not in LOCK["broker"]:
        raise ToolchainError(f"Databroker {version} is not in toolchain.lock.json")
    entry = LOCK["broker"][version]
    data = _download(entry, cache_dir() / "broker" / f"{version}.tar.gz")
    # The directory name carries the archive hash, so a changed lock never reuses an old binary.
    binary = cache_dir() / "broker" / f"{version}-{entry['sha256'][:12]}" / "databroker"
    if not binary.is_file():
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            member = next(m for m in archive if m.isfile() and Path(m.name).name == "databroker")
            _write_atomic(binary, archive.extractfile(member).read(), 0o755)
    return binary


def fetch_all() -> list[dict]:
    rows = [{"kind": "vss", "version": v, "path": str(vss_file(v))} for v in CONTRACTS]
    rows += [{"kind": "broker", "version": v, "path": str(broker_binary(v))} for v in BROKERS]
    return rows


_BOUNDS = ("min", "max", "default")


def broker_model(version: str) -> tuple[Path, list[str]]:
    """VSS file in the form Databroker accepts, plus the paths that had to be changed.

    The released VSS 5.1 JSON writes `max: 0.0` on two int16 signals. Every pinned Databroker
    refuses that file ("floating point `0.0`, expected i16"). KUKSA's bundled copy of 5.1
    differs from the release in exactly those two values, so the same correction is applied here.
    """
    source = vss_file(version)
    tree = json.loads(source.read_text())
    changed: list[str] = []

    def visit(children: dict, prefix: str) -> None:
        for name, node in children.items():
            if "children" in node:
                visit(node["children"], prefix + name + ".")
            elif "int" in node.get("datatype", ""):
                for key in _BOUNDS:
                    value = node.get(key)
                    if isinstance(value, float) and value.is_integer():
                        node[key] = int(value)
                        changed.append(f"{prefix}{name}.{key}")

    visit(tree, "")
    if not changed:
        return source, []
    path = cache_dir() / "vss" / f"{version}.databroker.json"
    if not path.is_file():
        _write_atomic(path, json.dumps(tree).encode())
    return path, changed
