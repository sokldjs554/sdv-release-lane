"""Turn a source tree into a runnable artifact, recording every build stage."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .. import proc, toolchain, workspace
from ..contract import cpp_model, vss

SDK = workspace.ROOT / "sdk"
CXX = os.environ.get("CXX", "g++")
CXXFLAGS = ["-std=c++17", "-O1", "-Wall", "-Wextra", "-fdiagnostics-color=never"]
_sdk_lock = threading.Lock()


@dataclass
class Stage:
    name: str
    status: str  # pass | fail | skipped
    ms: int = 0
    log: str = ""
    tests: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)


@dataclass
class Artifact:
    label: str
    contract: str
    language: str
    bundle: Path
    stages: list[Stage]
    source_digest: str
    digest: str | None = None
    api: str | None = None

    @property
    def argv(self) -> list[str]:
        return [sys.executable, "app.py"] if self.language == "python" else ["./app"]

    def stage(self, name: str) -> Stage:
        return next(s for s in self.stages if s.name == name)

    @property
    def runnable(self) -> bool:
        return self.stage("build").status == "pass"

    def as_dict(self) -> dict:
        return {"label": self.label, "contract": self.contract, "language": self.language, "digest": self.digest,
                "api": self.api, "source_digest": self.source_digest, "stages": [s.__dict__ for s in self.stages]}


@lru_cache
def compiler() -> str:
    return subprocess.run([CXX, "--version"], capture_output=True, text=True).stdout.splitlines()[0]


@lru_cache
def _pkg_config() -> tuple[list[str], list[str]]:
    def query(flag: str) -> list[str]:
        return subprocess.run(["pkg-config", flag, "grpc++", "protobuf"], capture_output=True, text=True,
                              check=True).stdout.split()
    return query("--cflags"), query("--libs")


def cpp_sdk() -> Path:
    """Build the gRPC runtime once per SDK source, compiler and flags."""
    sources = sorted(p for p in (SDK / "cpp").rglob("*") if p.is_file())
    key = hashlib.sha256(("\0".join([compiler(), *CXXFLAGS])).encode())
    for path in sources:
        key.update(path.relative_to(SDK).as_posix().encode() + b"\0" + path.read_bytes())
    home = toolchain.cache_dir() / "sdk" / key.hexdigest()[:16]
    with _sdk_lock:
        if (home / "liblane.a").is_file():
            return home
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home.parent) as name:
            work = Path(name)
            proto_root = SDK / "cpp/proto"
            protos = [str(p.relative_to(proto_root)) for p in sorted(proto_root.rglob("*.proto"))]
            plugin = shutil.which("grpc_cpp_plugin")
            if not plugin:
                raise workspace.LaneError("grpc_cpp_plugin이 없습니다. C++ 앱 빌드에는 protobuf-compiler-grpc가 필요합니다.")
            # Ubuntu 22.04 (and so Google Colab) ships protoc 3.12, which reads `optional` only with this flag.
            # Later versions accept it and ignore it.
            subprocess.run(["protoc", "--experimental_allow_proto3_optional", f"-I{proto_root}", f"--cpp_out={work}",
                            f"--grpc_out={work}", f"--plugin=protoc-gen-grpc={plugin}", *protos], check=True)
            units = [*sorted(work.rglob("*.cc")), SDK / "cpp/src/runtime.cpp"]
            cflags, _ = _pkg_config()
            jobs, objects = [], []
            for i, unit in enumerate(units):
                objects.append(f"o{i}.o")
                jobs.append(subprocess.Popen([CXX, *CXXFLAGS, "-w", f"-I{work}", f"-I{SDK / 'cpp/include'}", *cflags,
                                              "-c", str(unit), "-o", objects[-1]], cwd=work))
                if len(jobs) % (os.cpu_count() or 2) == 0:
                    [j.wait() for j in jobs]
            if any(j.wait() for j in jobs):
                raise RuntimeError("C++ SDK build failed")
            subprocess.run([CXX, *CXXFLAGS, f"-I{SDK / 'cpp/include'}", "-c", str(SDK / "cpp/src/json.cpp"),
                            "-o", "json.o"], cwd=work, check=True)
            subprocess.run(["ar", "rcsD", "liblanecore.a", "json.o"], cwd=work, check=True)
            subprocess.run(["ar", "rcsD", "liblane.a", *objects], cwd=work, check=True)
            staged = Path(tempfile.mkdtemp(dir=home.parent))
            for lib in ("liblanecore.a", "liblane.a"):
                shutil.copy2(work / lib, staged / lib)
            os.replace(staged, home)
    return home


def model_header(contract: str) -> Path:
    text = cpp_model.generate(vss.load(contract), contract)
    name = hashlib.sha256(text.encode()).hexdigest()[:16]
    path = toolchain.cache_dir() / "model" / name / "vss_model.hpp"
    if not path.is_file():
        toolchain._write_atomic(path, text.encode())
    return path.parent


def _digest(bundle: Path) -> str:
    return "sha256:" + workspace.tree_digest(bundle, everything=True)


def _python(app: workspace.App, src: Path, bundle: Path, home: Path) -> list[Stage]:
    env = proc.clean_env(home, PYTHONPATH=os.pathsep.join([str(src / "src"), str(SDK / "python")]))
    check = ("import ast,sys\n"
             "for f in sys.argv[1:]: compile(open(f,encoding='utf-8').read(), f, 'exec')\n"
             "import app\nassert callable(app.view), 'app.view is not callable'")
    build = proc.run([sys.executable, "-c", check, *app.sources, *app.tests], src, env, 30)
    if not build.ok:
        return [Stage("build", "fail", build.ms, build.output), Stage("unit", "skipped")]
    for name in app.sources:
        shutil.copy2(src / name, bundle / Path(name).name)
    shutil.copy2(SDK / "python/lane_sdk.py", bundle / "lane_sdk.py")
    unit = proc.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", "-q", "--tb=short",
                     "--rootdir", str(src), *app.tests], src, env, 60)
    tests = [{"name": m[2], "ok": m[1] == "PASSED"} for m in
             re.finditer(r"^(PASSED|FAILED|ERROR) \S+?::(\w+)", unit.output, re.M)]
    return [Stage("build", "pass", build.ms, build.output or "구문 검사와 모듈 적재 통과"),
            Stage("unit", "pass" if unit.ok and tests else "fail", unit.ms, unit.output, tests)]


def _cpp(app: workspace.App, src: Path, bundle: Path, home: Path, contract: str) -> list[Stage]:
    sdk, model = cpp_sdk(), model_header(contract)
    _, libs = _pkg_config()
    env = proc.clean_env(home, SOURCE_DATE_EPOCH="0")
    include = [f"-I{SDK / 'cpp/include'}", f"-I{model}", "-Isrc", f"-ffile-prefix-map={model}=.",
               f"-ffile-prefix-map={src}=."]
    units = [n for n in app.sources if n.endswith(".cpp")]
    build = proc.run([CXX, *CXXFLAGS, *include, *units, "-o", str(bundle / "app"), f"-L{sdk}", "-llane", "-llanecore",
                      *libs], src, env, 180)
    if not build.ok:
        return [Stage("build", "fail", build.ms, build.output), Stage("unit", "skipped")]
    log = build.output or "경고 없이 컴파일됨"
    logic = [n for n in units if Path(n).name != "main.cpp"]
    binary = home / "unit"
    compiled = proc.run([CXX, *CXXFLAGS, *include, *app.tests, *logic, "-o", str(binary), f"-L{sdk}", "-llanecore"],
                        src, env, 120)
    if not compiled.ok:
        return [Stage("build", "pass", build.ms, log), Stage("unit", "fail", compiled.ms, compiled.output)]
    unit = proc.run([str(binary)], src, env, 20)
    tests = [{"name": m[2], "ok": m[1] == "PASSED"} for m in re.finditer(r"^(PASSED|FAILED) (\w+)", unit.output, re.M)]
    return [Stage("build", "pass", build.ms, log),
            Stage("unit", "pass" if unit.ok and tests else "fail", compiled.ms + unit.ms, unit.output, tests)]


def _contract(root: Path, contract: str) -> tuple[Stage, str | None]:
    """Static check: does the build contract contain every datapoint the manifest requires?

    A datapoint marked `optional: true` may be absent: an app that serves two VSS releases lists the old signal so.
    """
    try:
        declared = workspace.manifest(root)
    except workspace.LaneError as exc:
        return Stage("contract", "fail", log=str(exc), issues=[{"kind": "manifest"}]), None
    known, issues = vss.load(contract), []
    for path in declared["paths"]:
        if path not in known:
            if path in declared["optional"]:
                continue
            issues.append({"kind": "missing", "path": path, "message": f"{path}: VSS {contract}에 없음"})
        elif known[path].deprecation:
            issues.append({"kind": "deprecated", "path": path, "message": f"{path}: {known[path].deprecation}"})
    log = "\n".join(i["message"] for i in issues) or f"필요 신호 {len(declared['paths']) - len(declared['optional'])}개가 모두 VSS {contract}에 있음"
    return Stage("contract", "fail" if issues else "pass", log=log, issues=issues), declared["api"]


def build(app: workspace.App, source: Path, contract: str, label: str, out: Path) -> Artifact:
    """Compile `source` against `contract`. Works on a private copy and never touches `source`."""
    source_digest = workspace.tree_digest(source)
    src, bundle, home = out / "src", out / "bundle", out / "home"
    for directory in (bundle, home):
        directory.mkdir(parents=True)
    shutil.copytree(source, src, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    for name in (*app.sources, *app.tests):
        if not (src / name).is_file() or (src / name).is_symlink():
            stages = [Stage("build", "fail", log=f"{name} 파일이 없습니다."), Stage("unit", "skipped")]
            break
    else:
        stages = _python(app, src, bundle, home) if app.language == "python" else _cpp(app, src, bundle, home, contract)
    static, api = _contract(src, contract)
    stages.append(static)
    artifact = Artifact(label, contract, app.language, bundle, stages, source_digest, api=api)
    if artifact.runnable:
        (bundle / "release.json").write_text(json.dumps(
            {"app": app.name, "contract": contract, "source": source_digest}, sort_keys=True) + "\n")
        artifact.digest = _digest(bundle)
    return artifact
