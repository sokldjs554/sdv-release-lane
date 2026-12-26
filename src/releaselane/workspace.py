"""Cases, app source trees and patches."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(os.environ.get("RELEASELANE_ROOT", Path(__file__).resolve().parents[2]))
MANIFEST = "AppManifest.json"
_SRC = re.compile(r"/releases/download/v([\d.]+)/")


class LaneError(ValueError):
    """Input the lane refuses. The message is shown to the user as is."""


@dataclass(frozen=True)
class App:
    name: str
    title: str
    language: str
    sources: tuple[str, ...]
    tests: tuple[str, ...]
    view: dict

    @property
    def editable(self) -> tuple[str, ...]:
        return (*self.sources, *self.tests, MANIFEST)


@dataclass(frozen=True)
class Case:
    id: str
    app: str
    title: str
    trap: str
    from_vss: str
    to_vss: str
    from_broker: str = "0.6.1"
    to_broker: str = "0.7.2"
    overlay: str | None = None
    bridge: bool = False

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@lru_cache
def app(name: str) -> App:
    data = tomllib.loads((ROOT / "apps" / name / "app.toml").read_text())
    return App(data["name"], data["title"], data["language"], tuple(data["sources"]), tuple(data["tests"]), data["view"])


@lru_cache
def cases() -> dict[str, Case]:
    rows = json.loads((ROOT / "corpus/cases.json").read_text())["cases"]
    return {r["id"]: Case(r["id"], r["app"], r["title"], r["trap"], r["from"], r["to"],
                          r.get("broker_from", "0.6.1"), r.get("broker_to", "0.7.2"),
                          r.get("overlay"), r.get("bridge", False)) for r in rows}


ADHOC = re.compile(r"^([a-z][a-z-]{1,30})@([0-9.]{1,8})\+kdb([0-9.]{1,8})$")


def home(app_name: str) -> tuple[str, str]:
    """The contract and broker an app in `apps/` is written for."""
    for row in cases().values():
        if row.app == app_name and not row.overlay:
            return row.from_vss, row.from_broker
    raise LaneError(f"앱 {app_name}가 없습니다.")


def case(case_id: str) -> Case:
    """A prepared case (`C07`) or a free combination (`trip-summary@6.1+kdb0.7.2`)."""
    if case_id in cases():
        return cases()[case_id]
    match = ADHOC.fullmatch(case_id)
    if not match:
        raise LaneError(f"사례 {case_id}가 없습니다.")
    name, to_vss, to_broker = match.groups()
    from_vss, from_broker = home(name)
    from . import toolchain

    if to_vss not in toolchain.CONTRACTS or to_broker not in toolchain.BROKERS:
        raise LaneError(f"지원하지 않는 버전 조합입니다: {case_id}")
    if toolchain.CONTRACTS.index(to_vss) < toolchain.CONTRACTS.index(from_vss):
        raise LaneError("이전 계약으로 되돌리는 조합은 다루지 않습니다.")
    return Case(case_id, name, f"VSS {from_vss} → {to_vss}, Databroker {from_broker} → {to_broker}",
                "직접 고른 조합", from_vss, to_vss, from_broker, to_broker)


def apps() -> list[str]:
    return sorted({row.app for row in cases().values()})


def files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts
                  and "__pycache__" not in p.parts)


def tree_digest(root: Path, everything: bool = False) -> str:
    """Content digest of a folder. `everything` is for built artifacts: every file counts, including caches an
    interpreter would load and the executable bit, so nothing that runs can change under an approved digest."""
    digest = hashlib.sha256()
    names = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) if everything else files(root)
    for name in names:
        content = (root / name).read_bytes()
        mode = "x" if everything and os.access(root / name, os.X_OK) else ""
        digest.update(f"{name}\0{mode}{len(content)}\0".encode() + content)
    return digest.hexdigest()


def checkout(case_: Case, dest: Path) -> Path:
    """Materialise the case's starting source as its own Git repository."""
    shutil.copytree(ROOT / "apps" / case_.app, dest, ignore=shutil.ignore_patterns("app.toml", "__pycache__"))
    if case_.overlay:
        shutil.copytree(ROOT / "corpus/overlays" / case_.overlay, dest, dirs_exist_ok=True)
    set_contract(dest, case_.from_vss)
    git(dest, "init", "-q", "-b", "main")
    git(dest, "add", "-A")
    git(dest, "commit", "-q", "-m", f"{case_.app} on VSS {case_.from_vss}")
    return dest


def git(cwd: Path, *args: str, stdin: str | None = None) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CEILING_DIRECTORIES": str(Path(cwd).parent),
           "GIT_AUTHOR_NAME": "releaselane", "GIT_AUTHOR_EMAIL": "lane@localhost",
           "GIT_COMMITTER_NAME": "releaselane", "GIT_COMMITTER_EMAIL": "lane@localhost",
           "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
           # `git commit` otherwise starts a background maintenance process that writes into .git while it is copied.
           "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false",
           "GIT_CONFIG_KEY_1": "gc.auto", "GIT_CONFIG_VALUE_1": "0"}
    done = subprocess.run(["git", *args], cwd=cwd, env=env, input=stdin, capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise LaneError(f"git {args[0]}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def diff(root: Path) -> str:
    git(root, "add", "-A", "-N")
    return git(root, "diff", "--no-color", "--no-ext-diff", "HEAD")


def changed_files(root: Path) -> list[str]:
    git(root, "add", "-A", "-N")
    return git(root, "diff", "--name-only", "HEAD").split()


def apply_patch(root: Path, patch: str) -> None:
    if not patch.strip():
        return
    if len(patch.encode()) > 200_000:
        raise LaneError("패치가 200KB를 넘습니다.")
    for line in patch.splitlines():
        if line.startswith(("new file mode 12", "old mode", "new mode", "Binary files", "GIT binary patch")):
            raise LaneError("심볼릭 링크, 권한 변경, 바이너리 패치는 받지 않습니다.")
    git(root, "apply", "--whitespace=nowarn", "-", stdin=patch if patch.endswith("\n") else patch + "\n")


# --- manifest -----------------------------------------------------------------

def manifest(root: Path) -> dict:
    try:
        data = json.loads((root / MANIFEST).read_text())
        config = next(i["config"] for i in data["interfaces"] if i["type"] == "vehicle-signal-interface")
        api = next((i["config"]["api"] for i in data["interfaces"] if i["type"] == "databroker-client"), None)
        contract = _SRC.search(config["src"])
        points = config["datapoints"]["required"]
        # Velocitas: `optional: true` means the app can work without the datapoint being present in the system.
        return {"contract": contract[1] if contract else None, "api": api, "paths": [d["path"] for d in points],
                "optional": [d["path"] for d in points if d.get("optional") is True]}
    except (OSError, ValueError, KeyError, StopIteration, TypeError) as exc:
        raise LaneError(f"{MANIFEST}를 읽을 수 없습니다: {type(exc).__name__}") from None


def vss_url(version: str) -> str:
    from . import toolchain
    return toolchain.LOCK["vss"][version]["url"]


def set_contract(root: Path, version: str) -> None:
    path = root / MANIFEST
    text = path.read_text()
    path.write_text(re.sub(r'"src": "[^"]*vehicle_signal_specification[^"]*"', f'"src": "{vss_url(version)}"', text))


def revision() -> str:
    """The commit this platform and its corpus were run from, so a recorded run names the code that produced it."""
    # Set at image build (CI) or by the host at run time (Render names the deployed commit in RENDER_GIT_COMMIT).
    for name in ("RELEASELANE_REVISION", "RENDER_GIT_COMMIT"):
        pinned = os.environ.get(name, "")
        if re.fullmatch(r"[0-9a-f]{7,40}", pinned):
            return pinned
    try:
        git = ["git", "-C", str(ROOT)]
        head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=True)
        dirty = subprocess.run([*git, "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True,
                               timeout=10, check=True).stdout.strip()
        return head.stdout.strip() + ("+modified" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"
