"""Read integer sizing constants from F´ C++ config headers (``config/*Cfg.hpp``)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

from . import cppexpr

# Header keys the rules care about, and the file they normally live in.
KNOWN_KEYS = {
    "CMD_DISPATCHER_DISPATCH_TABLE_SIZE": "CommandDispatcherImplCfg.hpp",
    "CMD_DISPATCHER_SEQUENCER_TABLE_SIZE": "CommandDispatcherImplCfg.hpp",
    "TLMCHAN_NUM_TLM_HASH_SLOTS": "TlmChanImplCfg.hpp",
    "TLMCHAN_HASH_BUCKETS": "TlmChanImplCfg.hpp",
    "TLMCHAN_MAX_ENTRIES_PER_RUN": "TlmChanImplCfg.hpp",
    "PRMDB_NUM_DB_ENTRIES": "PrmDbImplCfg.hpp",
    "BUFFERMGR_MAX_NUM_BINS": "BufferManagerComponentImplCfg.hpp",
    "TELEM_ID_FILTER_SIZE": "EventManagerCfg.hpp",
    "FILEDOWNLINK_INTERNAL_BUFFER_SIZE": "FileDownlinkCfg.hpp",
    "STATIC_MEMORY_ALLOCATION_SIZE": "StaticMemoryConfig.hpp",
    "STORE_RECORDS": "StaticPrmDbConfig.hpp",
}

_ENUM_BLOCK = re.compile(r"\benum\b[^{;]*\{([^}]*)\}", re.S)
_ENUM_MEMBER = re.compile(r"^\s*([A-Za-z_]\w*)\s*=\s*(.+?)\s*$", re.S)

_PATTERNS = [
    # static const T NAME = expr;   constexpr T NAME = expr;
    re.compile(r"(?:static\s+)?(?:const|constexpr)\s+[\w:]+\s+([A-Za-z_]\w*)\s*=\s*([^;]+);"),
    # #define NAME expr
    re.compile(r"^\s*#\s*define\s+([A-Z][A-Z0-9_]+)\s+([^\n]+?)\s*$", re.M),
]


def read_raw(dirs: list[Path]) -> dict[str, tuple[str, str]]:
    """Return {NAME: (expr, file)}; earlier dirs override later ones (project before default)."""
    raw: dict[str, tuple[str, str]] = {}
    for d in reversed(dirs):  # default first, project overrides
        for f in sorted(list(d.glob("*.hpp")) + list(d.glob("*.h"))):
            try:
                text = cppexpr.strip_comments(f.read_text(errors="ignore"))
            except OSError:
                continue
            for body in _ENUM_BLOCK.findall(text):
                for member in cppexpr.split_args(body):
                    m = _ENUM_MEMBER.match(member)
                    if m:
                        raw[m.group(1)] = (m.group(2).strip(), str(f))
            for pat in _PATTERNS:
                for name, expr in pat.findall(text):
                    if name.endswith("_HPP_") or name.endswith("_H_") or name.endswith("_HPP__"):
                        continue
                    raw[name] = (expr.strip(), str(f))
    return raw


def read_config(dirs: list[Path], fallback: Callable[[str], Optional[int]]) -> tuple[dict[str, int], dict[str, str]]:
    """Evaluate every integer constant we can; ``fallback`` resolves FPP constants."""
    raw = read_raw(dirs)
    values: dict[str, int] = {}
    sources: dict[str, str] = {}
    resolving: set[str] = set()

    def resolve(name: str) -> Optional[int]:
        short = name.split(".")[-1]
        if short in values:
            return values[short]
        if short in raw and short not in resolving:
            resolving.add(short)
            v = cppexpr.evaluate(raw[short][0], resolve)
            resolving.discard(short)
            if v is not None:
                values[short] = v
                sources[short] = raw[short][1]
                return v
        return fallback(name)

    for name in raw:
        resolve(name)
    return values, sources
