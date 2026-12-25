"""Generate a typed C++ signal model, so a removed signal is a compile error with a line number."""

from __future__ import annotations

import re

from .vss import Signal

_TYPES = {"boolean": "bool", "string": "std::string", "float": "float", "double": "double",
          **{f"{s}int{b}": f"std::{s}int{b}_t" for s in ("", "u") for b in (8, 16, 32, 64)}}


def _identifier(name: str) -> str:
    return re.sub(r"\W", "_", name)


def generate(contract: dict[str, Signal], version: str) -> str:
    tree: dict = {}
    for signal in contract.values():
        if signal.datatype not in _TYPES:  # arrays and structs are outside the SDK's scope
            continue
        *branches, leaf = signal.path.split(".")
        node = tree
        for name in branches:
            node = node.setdefault(name, {})
        node[leaf] = signal

    lines = ["// Generated from COVESA VSS " + version + ". Do not edit.", "#pragma once", "#include <string>",
             '#include "lane/vehicle.hpp"', "namespace vss {"]

    def emit(node: dict, depth: int) -> None:
        pad = "  " * depth
        for name, child in node.items():
            if isinstance(child, dict):
                lines.append(f"{pad}namespace {_identifier(name)} {{")
                emit(child, depth + 1)
                lines.append(f"{pad}}}")
            else:
                note = f'[[deprecated("VSS {version}")]] ' if child.deprecation else ""
                lines.append(f'{pad}{note}inline constexpr lane::Signal<{_TYPES[child.datatype]}> '
                             f'{_identifier(name)}{{"{child.path}", "{child.unit or ""}"}};')

    emit(tree, 0)
    return "\n".join([*lines, "}  // namespace vss", ""])
