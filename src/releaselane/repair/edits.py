"""Apply model or reviewer edits to a checkout. The Git diff is computed afterwards, never trusted from a model."""

from __future__ import annotations

import difflib
import tempfile
from pathlib import Path, PurePosixPath

from .. import workspace


def apply(root: Path, edits: list[dict]) -> list[str]:
    """Replace one unique snippet per edit: exact text first, then whole lines ignoring indentation.

    Returns the reasons for edits that were not applied.
    """
    errors = []
    for number, edit in enumerate(edits, 1):
        name = edit["file"]
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or any(part.lower() == ".git" for part in path.parts) or not name
                or len(name) > 200 or not name.isprintable()):
            errors.append(f"수정 {number}: 허용하지 않는 경로 {name!r}")
            continue
        target = root / name
        if not edit["find"]:
            if target.exists():
                errors.append(f"수정 {number}: {name}은 이미 있습니다. 바꿀 부분을 find에 적어야 합니다.")
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(edit["replace"])
            except OSError:
                errors.append(f"수정 {number}: {name}을 만들 수 없습니다.")
            continue
        if not target.is_file() or target.is_symlink():
            errors.append(f"수정 {number}: {name} 파일이 없습니다.")
            continue
        text = target.read_text()
        count = text.count(edit["find"])
        if count == 1:
            target.write_text(text.replace(edit["find"], edit["replace"]))
            continue
        relaxed = _relaxed(text, edit["find"], edit["replace"]) if count == 0 else None
        if relaxed is None and count == 0 and "\\n" in edit["find"] and "\n" not in edit["find"]:
            # The model wrote line breaks as the two characters backslash-n. Read them as line breaks, in both fields.
            find, replace = (value.replace("\\n", "\n").replace("\\t", "\t") for value in (edit["find"], edit["replace"]))
            relaxed = text.replace(find, replace) if text.count(find) == 1 else _relaxed(text, find, replace)
        if relaxed is None:
            errors.append(f"수정 {number}: {name}에서 find 구문이 {count}번 일치합니다. 정확히 한 번이어야 합니다."
                          + _nearest(text, edit["find"]))
            continue
        target.write_text(relaxed)
    return errors


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _relaxed(text: str, find: str, replace: str) -> str | None:
    """Match whole lines ignoring indentation and trailing spaces. Models rarely reproduce indentation exactly.

    Returns the new text when exactly one place matches, with the replacement shifted to the file's indentation.
    """
    wanted = [line.strip() for line in find.strip("\n").split("\n")]
    lines = text.split("\n")
    if not any(wanted):
        return None
    starts = [i for i in range(len(lines) - len(wanted) + 1)
              if all(lines[i + k].strip() == wanted[k] for k in range(len(wanted)))]
    if len(starts) != 1:
        return None
    start = starts[0]
    shift = _indent(lines[start]) - _indent(find.strip("\n").split("\n")[0])
    new = []
    for line in replace.strip("\n").split("\n"):
        if not line.strip():
            new.append("")
        elif shift >= 0:
            new.append(" " * shift + line)
        else:
            new.append(line[min(-shift, _indent(line)):])
    return "\n".join(lines[:start] + new + lines[start + len(wanted):])


def _nearest(text: str, find: str) -> str:
    """Tell the author which line of `find` is not in the file and what the file has instead."""
    present = {line.strip() for line in text.split("\n")}
    for line in find.split("\n"):
        if line.strip() and line.strip() not in present:
            close = difflib.get_close_matches(line.strip(), sorted(present), n=1, cutoff=0.5)
            hint = f" 파일에 있는 가장 비슷한 줄: {close[0]!r}" if close else ""
            return f" 파일에 없는 줄: {line.strip()!r}.{hint}"
    return _break(text, find)


def _break(text: str, find: str) -> str:
    """Every line of `find` is in the file, but not as one run of consecutive lines: say where the run breaks."""
    wanted = [line.strip() for line in find.strip("\n").split("\n")]
    lines = [line.strip() for line in text.split("\n")]
    best = (0, 0)
    for start in (i for i, line in enumerate(lines) if line == wanted[0]):
        length = 0
        while length < len(wanted) and start + length < len(lines) and lines[start + length] == wanted[length]:
            length += 1
        best = max(best, (length, start))
    length, start = best
    if not 0 < length < len(wanted):
        return ""
    actual = lines[start + length] if start + length < len(lines) else "(파일 끝)"
    return (f" find는 파일에 연속으로 있는 줄이어야 합니다. find의 {length + 1}번째 줄은 {wanted[length]!r}인데 "
            f"파일의 그 자리에는 {actual!r}가 있습니다. 줄을 건너뛰지 말고, 쉼표 같은 문장 부호까지 그대로 적으세요.")


def to_patch(case: workspace.Case, edits: list[dict]) -> tuple[str, list[str]]:
    """Git diff of the edits against the case's starting source."""
    with tempfile.TemporaryDirectory(prefix="lane-edit-") as name:
        root = workspace.checkout(case, Path(name) / "co")
        errors = apply(root, edits)
        return workspace.diff(root), errors
