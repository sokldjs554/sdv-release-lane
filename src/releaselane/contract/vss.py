"""Read a released VSS JSON tree as a flat signal contract."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from functools import lru_cache

from .. import toolchain


@dataclass(frozen=True)
class Signal:
    path: str
    kind: str
    datatype: str
    unit: str | None = None
    allowed: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    description: str = ""
    comment: str = ""
    deprecation: str = ""

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", ())}


def _walk(children: dict, prefix: str = ""):
    for name, node in children.items():
        path = prefix + name
        if "children" in node:
            yield from _walk(node["children"], path + ".")
        elif node.get("datatype"):
            yield Signal(
                path=path, kind=node["type"], datatype=node["datatype"], unit=node.get("unit"),
                allowed=tuple(str(v) for v in node.get("allowed", ())), minimum=node.get("min"),
                maximum=node.get("max"), description=node.get("description", "").strip(),
                comment=node.get("comment", "").strip(), deprecation=node.get("deprecation", "").strip(),
            )


def parse(text: str) -> dict[str, Signal]:
    return {signal.path: signal for signal in _walk(json.loads(text))}


@lru_cache(maxsize=16)
def load(version: str) -> dict[str, Signal]:
    return parse(toolchain.vss_file(version).read_text())
