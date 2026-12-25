"""Classify what a VSS upgrade does to a consumer.

The useful distinction for an app is not "breaking or not" but *how it breaks*:
  loud    the read fails (path removed, provider retired it)
  silent  the read still succeeds and the number means something else
  none    spelling or additive changes that no consumer can observe
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .vss import Signal

# Factor that converts a value in the old unit to the new unit.
SCALE = {("km", "m"): 1000.0, ("m", "km"): 0.001, ("s", "min"): 1 / 60, ("min", "s"): 60.0}
_INT = {"int8": (True, 8), "int16": (True, 16), "int32": (True, 32), "int64": (True, 64),
        "uint8": (False, 8), "uint16": (False, 16), "uint32": (False, 32), "uint64": (False, 64)}
_FLOAT = {"float", "double"}


@dataclass
class Change:
    kind: str
    impact: str
    before: Signal
    after: Signal | None = None
    detail: str = ""
    successors: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"path": self.before.path, "kind": self.kind, "impact": self.impact, "detail": self.detail,
                "before": self.before.as_dict(), "after": self.after.as_dict() if self.after else None,
                "successors": self.successors}


def _words(path: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", path)}


def _shared_stem(left: str, right: str) -> bool:
    pairs = ((a, b) for a in _words(left) for b in _words(right))
    return any(len(a) > 4 and a[:5] == b[:5] for a, b in pairs)


def successors(old: Signal, new: dict[str, Signal], known: frozenset[str] = frozenset(), limit: int = 4) -> list[dict]:
    """Rank replacement candidates. These are leads for a reviewer, never an automatic rename.

    `known` holds the old contract's paths: a sibling that appeared together with
    the removal is a better lead than one that always existed.
    """
    ranked = []
    parent = old.path.rsplit(".", 1)[0]
    old_words, old_leaf = _words(old.path), old.path.rsplit(".", 1)[-1]
    notice = old.deprecation
    for path, signal in new.items():
        if signal.deprecation or path == old.path:
            continue
        reasons = []
        leaf = path.rsplit(".", 1)[-1]
        words = _words(path)
        overlap = len(words & old_words) / len(words | old_words)
        text = SequenceMatcher(None, old.description.lower(), signal.description.lower()).ratio() \
            if overlap >= 0.3 else 0.0
        score = 0.45 * overlap + 0.35 * text
        if leaf == old_leaf:
            score += 0.12
            reasons.append("같은 신호 이름")
        if signal.datatype == old.datatype and (signal.unit or "").lower() == (old.unit or "").lower():
            score += 0.08
            reasons.append("타입·단위 동일")
        sibling = path.rsplit(".", 1)[0] == parent
        if notice and (sibling or overlap >= 0.5) and re.search(rf"\b{re.escape(leaf)}\b", notice):
            score += 0.35
            reasons.append("폐기 안내문에 언급")
        if sibling and known and path not in known and _shared_stem(leaf, old_leaf):
            score += 0.25
            reasons.append("같은 분기에 새로 추가")
        if text > 0.8:
            reasons.append("설명문 유사")
        if score >= 0.5:
            ranked.append({"path": path, "score": round(score, 3), "reasons": reasons,
                           "datatype": signal.datatype, "unit": signal.unit, "description": signal.description,
                           "allowed": list(signal.allowed)})
    ranked.sort(key=lambda r: (-r["score"], r["path"]))
    return ranked[:limit]


def _datatype(before: str, after: str) -> tuple[str, str]:
    if before in _INT and after in _FLOAT:
        return "silent", f"{before} → {after}: 정수로 받으면 소수부가 버려진다"
    if before in _FLOAT and after in _INT:
        return "silent", f"{before} → {after}: 소수 해상도가 사라진다"
    if before in _INT and after in _INT:
        (s1, b1), (s2, b2) = _INT[before], _INT[after]
        widened = (s1 == s2 and b2 >= b1) or (s2 and not s1 and b2 > b1)
        return ("none", f"{before} → {after}: 넓은 범위") if widened else ("silent", f"{before} → {after}: 범위 변경")
    if before in _FLOAT and after in _FLOAT:
        return "none", f"{before} → {after}"
    return "loud", f"{before} → {after}: 호환되지 않는 타입"


def compare(old: dict[str, Signal], new: dict[str, Signal], only: set[str] | None = None) -> list[Change]:
    changes = []
    known = frozenset(old)
    for path in sorted(only if only is not None else old):
        before = old.get(path)
        if before is None:
            continue
        after = new.get(path)
        if after is None:
            changes.append(Change("removed", "loud", before, None, "신호가 삭제됨",
                                  successors(before, new, known) if only is not None else []))
            continue
        if after.deprecation and not before.deprecation:
            changes.append(Change("deprecated", "loud", before, after, after.deprecation,
                                  successors(after, new, known) if only is not None else []))
        if before.datatype != after.datatype:
            impact, detail = _datatype(before.datatype, after.datatype)
            changes.append(Change("datatype", impact, before, after, detail))
        if before.unit != after.unit:
            if (before.unit or "").lower() == (after.unit or "").lower():
                changes.append(Change("unit_spelling", "none", before, after, f"{before.unit} → {after.unit}: 표기만 변경"))
            else:
                factor = SCALE.get((before.unit, after.unit))
                scale = f", 값이 {factor:g}배" if factor else ""
                changes.append(Change("unit", "silent", before, after, f"{before.unit} → {after.unit}{scale}"))
        if before.allowed != after.allowed:
            lost = sorted(set(before.allowed) - set(after.allowed))
            changes.append(Change("allowed", "silent" if lost else "none", before, after,
                                  f"허용값 제거: {', '.join(lost)}" if lost else "허용값 추가"))
    return changes
