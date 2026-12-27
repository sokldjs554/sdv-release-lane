"""Scope policy for a candidate patch. Runs before anything is built.

The checks answer one question a reviewer would otherwise ask of every diff:
did this change make the app correct, or did it make the checks quieter?
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .. import workspace

# These are line patterns, not a parser: they catch the common ways of quieting a check, not every way.
# What they miss is left to the matrix run, which compares the app's answers with the vehicle.
_SWALLOW = re.compile(r"^\s*except\s*:|^\s*except\b[^:]*\b(?:Base)?Exception\b|\bsuppress\s*\(\s*(?:Base)?Exception\b"
                      r"|catch\s*\(\s*\.\.\.\s*\)|catch\s*\(\s*(?:const\s+)?std::exception\b")
_SKIP = re.compile(r"\b(?:skip|skipif|skipIf|xfail|skipTest)\b|^\s*#\s*if\s+0\b", re.M)
_TEST_PY = re.compile(r"^\s*def (test_\w+)\s*\(", re.M)
_TEST_CPP = re.compile(r"^\s*LANE_TEST\((\w+)\)", re.M)
_ASSERT = re.compile(r"^\s*assert\b|\bCHECK\s*\(", re.M)
# An assertion that compares against a value, as opposed to `assert result` or `assert x is not None`.
_VALUE_ASSERT = re.compile(r"^\s*assert\b.*(?:==|!=|<|>|\bin\b|approx)|\bCHECK\s*\(.*(?:==|!=|<|>)", re.M)


def _tests(text: str) -> tuple[set[str], int, int]:
    return (set(_TEST_PY.findall(text)) | set(_TEST_CPP.findall(text)), len(_ASSERT.findall(text)),
            len(_VALUE_ASSERT.findall(text)))


def _access(root: Path) -> dict[str, str]:
    """Signal path -> the access right the manifest asks for."""
    data = json.loads((root / workspace.MANIFEST).read_text())
    config = next(i["config"] for i in data["interfaces"] if i["type"] == "vehicle-signal-interface")
    return {d["path"]: d.get("access", "read") for d in config["datapoints"]["required"]}


def changed_lines(patch: str) -> int:
    return sum(1 for line in patch.splitlines()
               if line[:1] in "+-" and not line.startswith(("+++", "---")))


def check(app: workspace.App, base: Path, candidate: Path, analysis: dict) -> list[dict]:
    """Return violations: {rule, severity: block|warn, file, message}."""
    found: list[dict] = []

    def add(rule: str, severity: str, file: str, message: str) -> None:
        found.append({"rule": rule, "severity": severity, "file": file, "message": message})

    before, after = set(workspace.files(base)), set(workspace.files(candidate))
    touched = sorted((before ^ after) | {f for f in before & after
                                         if (base / f).read_bytes() != (candidate / f).read_bytes()})
    for name in touched:
        if name not in app.editable:
            add("scope", "block", name, "앱의 소스·테스트·매니페스트가 아닌 파일을 바꿨습니다.")
        if (candidate / name).is_symlink():
            add("scope", "block", name, "심볼릭 링크는 허용하지 않습니다.")

    for name in app.tests:
        if name not in touched or name not in after:
            if name not in after:
                add("tests", "block", name, "테스트 파일을 삭제했습니다.")
            continue
        old_names, old_asserts, old_values = _tests((base / name).read_text(errors="replace"))
        text = (candidate / name).read_text(errors="replace")
        new_names, new_asserts, new_values = _tests(text)
        if len(new_names) < len(old_names) or new_asserts < old_asserts:
            add("tests", "block", name,
                f"테스트 {len(old_names)}개·단정문 {old_asserts}개가 {len(new_names)}개·{new_asserts}개로 줄었습니다.")
        elif new_values < old_values:
            add("tests", "block", name, f"값을 비교하는 단정문이 {old_values}개에서 {new_values}개로 줄었습니다.")
        if _SKIP.search(text) and not _SKIP.search((base / name).read_text(errors="replace")):
            add("tests", "block", name, "테스트를 건너뛰는 표시를 추가했습니다.")

    for name in touched:
        if name in after and name in app.sources:
            old = set((base / name).read_text(errors="replace").splitlines()) if name in before else set()
            for number, line in enumerate((candidate / name).read_text(errors="replace").splitlines(), 1):
                if line not in old and _SWALLOW.search(line):
                    add("swallow", "block", name, f"{number}행: 모든 예외를 삼키는 처리를 추가했습니다.")

    if workspace.MANIFEST not in after:
        add("manifest", "block", workspace.MANIFEST, "매니페스트를 삭제했습니다.")
    else:
        try:
            workspace.manifest(candidate)
        except workspace.LaneError as exc:
            add("manifest", "block", workspace.MANIFEST, str(exc))
        else:
            old = _access(base)
            for path, access in _access(candidate).items():
                if access != "read" and access != old.get(path):
                    add("access", "block", workspace.MANIFEST, f"{path}: 읽기 전용 앱인데 {access} 권한을 요구합니다.")

    code_touched = [f for f in touched if f in app.sources or f in app.tests]
    if analysis["impact"] == "none" and code_touched:
        add("unneeded", "warn", code_touched[0], "영향받는 신호가 없는데 코드를 바꿨습니다.")
    relevant = set(analysis["files"])
    for name in code_touched:
        if relevant and name not in relevant and name in app.sources:
            add("unrelated", "warn", name, "변경된 신호를 참조하지 않는 파일을 바꿨습니다.")
    return found


def blocked(violations: list[dict]) -> bool:
    return any(v["severity"] == "block" for v in violations)
