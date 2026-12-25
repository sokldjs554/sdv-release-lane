"""Find where an app's source, tests and manifest name vehicle signals."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from .. import workspace

_PATH = re.compile(r"Vehicle(?:\.\w+)+")
_CPP_NAME = re.compile(r"\b(?:\w+::)+\w+")
_CPP_ALIAS = re.compile(r"\bnamespace\s+(\w+)\s*=\s*((?:\w+::)*\w+)\s*;")
_CPP_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_API = re.compile(r"lane::Api::(\w+)")
API_NAMES = {"SdvDatabrokerV1": "sdv.databroker.v1", "KuksaValV1": "kuksa.val.v1", "KuksaValV2": "kuksa.val.v2"}


def _python(text: str) -> list[tuple[int, str, bool]]:
    """(line, path, exact). Module-level string constants and f-strings are folded."""
    tree = ast.parse(text)
    constants: dict[str, str] = {}

    def resolve(node) -> tuple[str, bool] | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value, True
        if isinstance(node, ast.Name) and node.id in constants:
            return constants[node.id], True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = resolve(node.left), resolve(node.right)
            return (left[0] + right[0], left[1] and right[1]) if left and right else None
        if isinstance(node, ast.JoinedStr):
            out, exact = "", True
            for part in node.values:
                inner = part.value if isinstance(part, ast.FormattedValue) else part
                piece = resolve(inner)
                out += piece[0] if piece else "*"
                exact = exact and bool(piece) and piece[1]
            return out, exact
        return None

    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = resolve(node.value)
            if value and value[1]:
                constants[node.targets[0].id] = value[0]

    found, inner = [], set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.JoinedStr, ast.BinOp)):
            inner.update(id(child) for child in ast.walk(node) if child is not node)
    for node in ast.walk(tree):
        if id(node) in inner or not isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)):
            continue
        value = resolve(node)
        if value and value[0].startswith("Vehicle."):
            found.append((node.lineno, value[0], value[1]))
    return found


def _cpp(text: str) -> tuple[list[tuple[int, str, bool]], list[tuple[int, str]]]:
    blank = _CPP_COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)
    aliases = {m[1]: m[2] for m in _CPP_ALIAS.finditer(blank)}
    found, apis = [], []
    for match in _CPP_NAME.finditer(blank):
        line = blank.count("\n", 0, match.start()) + 1
        head, _, rest = match[0].partition("::")
        name = f"{aliases[head]}::{rest}" if head in aliases else match[0]
        if name.startswith("vss::Vehicle"):
            found.append((line, name.removeprefix("vss::").replace("::", "."), True))
        api = _API.fullmatch(match[0])
        if api:
            apis.append((line, API_NAMES.get(api[1], api[1])))
    for match in re.finditer(r'"(Vehicle(?:\.\w+)+)"', blank):
        found.append((blank.count("\n", 0, match.start()) + 1, match[1], True))
    return found, apis


def scan(app: workspace.App, root: Path) -> dict:
    """References to signals and to the Databroker API, with file and line."""
    references, apis, problems = [], [], []
    for name in (*app.sources, *app.tests):
        path = root / name
        if not path.is_file():
            continue
        text = path.read_text(errors="replace")
        lines = text.splitlines()
        try:
            found, api = (_python(text), []) if name.endswith(".py") else _cpp(text)
        except SyntaxError as exc:
            problems.append({"file": name, "line": exc.lineno or 1, "message": f"구문 오류로 분석하지 못함: {exc.msg}"})
            continue
        origin = "test" if name in app.tests else "source"
        for line, signal, exact in found:
            references.append({"path": signal, "file": name, "line": line, "text": lines[line - 1].strip(),
                               "origin": origin, "exact": exact})
        apis += [{"api": api_name, "file": name, "line": line, "text": lines[line - 1].strip()} for line, api_name in api]
    manifest = root / workspace.MANIFEST
    if manifest.is_file():
        for number, line in enumerate(manifest.read_text(errors="replace").splitlines(), 1):
            match = re.search(r'"path":\s*"(Vehicle[\w.]+)"', line)
            if match:
                references.append({"path": match[1], "file": workspace.MANIFEST, "line": number, "text": line.strip(),
                                   "origin": "manifest", "exact": True})
    seen, unique = set(), []
    for ref in sorted(references, key=lambda r: (r["file"], r["line"], r["path"])):
        key = (ref["file"], ref["line"], ref["path"])
        if key not in seen:
            seen.add(key)
            unique.append(ref)
    return {"references": unique, "apis": apis, "problems": problems}


def expand(reference: dict, contract: dict) -> list[str]:
    """Signal paths a reference can mean under a contract. Wildcards come from unresolved f-strings."""
    if reference["exact"]:
        return [reference["path"]] if reference["path"] in contract else []
    pattern = re.compile(re.escape(reference["path"]).replace(r"\*", r"\w+"))
    return [path for path in contract if pattern.fullmatch(path)]


def dumps(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)
