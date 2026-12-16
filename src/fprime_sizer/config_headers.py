"""Read integer sizing constants from F´ C++ config headers (``config/*Cfg.hpp``).

Only the headers the F´ build would use are read (see :mod:`config_registry`): an overriding header replaces the
default header of the same name as a whole, so a key the override leaves out is *not* taken from the default.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Optional

from . import config_registry, cppexpr
from .config_registry import ConfigRegistry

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
    re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Z][A-Z0-9_]+)[ \t]+([^\n]+?)[ \t]*$", re.M),
]


def _strip_comments_keep_lines(code: str) -> str:
    code = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n") or " ", code, flags=re.S)
    return re.sub(r"//[^\n]*", "", code)


def parse_file(f: Path) -> dict[str, tuple[str, int]]:
    """{NAME: (expr, line)} for the integer-looking constants of one header (the last definition wins)."""
    try:
        text = _strip_comments_keep_lines(f.read_text(errors="ignore"))
    except OSError:
        return {}
    out: dict[str, tuple[str, int]] = {}
    line_of = lambda pos: text.count("\n", 0, pos) + 1  # noqa: E731
    for blk in _ENUM_BLOCK.finditer(text):
        pos = blk.start(1)
        for member in cppexpr.split_args(blk.group(1)):
            m = _ENUM_MEMBER.match(member)
            if m:
                at = text.find(m.group(1), pos)
                out[m.group(1)] = (m.group(2).strip(), line_of(at if at >= 0 else blk.start()))
                if at >= 0:
                    pos = at + len(m.group(1))
    for pat in _PATTERNS:
        for m in pat.finditer(text):
            name = m.group(1)
            if name.endswith(("_HPP_", "_H_", "_HPP__")):
                continue
            out[name] = (m.group(2).strip(), line_of(m.start(1)))
    return out


def read_raw(dirs: list[Path]) -> dict[str, tuple[str, str]]:
    """Return {NAME: (expr, file)} for dirs in priority order (first wins), whole files replacing same-named ones."""
    reg = config_registry.from_dirs(dirs)
    return {k: (v[0], v[1]) for k, v in _raw_from_registry(reg).items()}


def _raw_from_registry(reg: ConfigRegistry) -> dict[str, tuple[str, str, int]]:
    raw: dict[str, tuple[str, str, int]] = {}
    for f in reg.winning_files(config_registry.HEADER_SUFFIXES):
        for name, (expr, line) in parse_file(f).items():
            prev = raw.get(name)
            # Two different headers defining one name: prefer the header the framework expects it in.
            if prev and KNOWN_KEYS.get(name) == Path(prev[1]).name:
                continue
            raw[name] = (expr, str(f), line)
    return raw


def resolve(reg: ConfigRegistry, fallback: Callable[[str], Optional[int]]) -> tuple[dict[str, int], dict[str, dict[str, Any]]]:
    """Evaluate every integer constant of the winning headers; ``fallback`` resolves FPP constants.

    Returns (values, sources). A source is ``{file, line, expr, overrides: [{file, line, expr, value}], also: [file]}``.
    ``overrides`` lists the replaced headers of the same name that also define the key, most recent first; ``also``
    lists other winning headers that define the same name (an ambiguity the build would reject or resolve by include
    order).
    """
    raw = _raw_from_registry(reg)
    values: dict[str, int] = {}
    resolving: set[str] = set()

    def ev(name: str) -> Optional[int]:
        short = name.split(".")[-1]
        if short in values:
            return values[short]
        if short in raw and short not in resolving:
            resolving.add(short)
            v = cppexpr.evaluate(raw[short][0], ev)
            resolving.discard(short)
            if v is not None:
                values[short] = v
                return v
        return fallback(name)

    for name in raw:
        ev(name)

    sources: dict[str, dict[str, Any]] = {}
    parsed: dict[Path, dict[str, tuple[str, int]]] = {}

    def parse(p: Path) -> dict[str, tuple[str, int]]:
        if p not in parsed:
            parsed[p] = parse_file(p)
        return parsed[p]

    winners = reg.winning_files(config_registry.HEADER_SUFFIXES)
    for name in values:
        expr, file, line = raw[name]
        src: dict[str, Any] = {"kind": "header", "file": file, "line": line, "expr": expr, "overrides": [], "also": []}
        cf = reg.chain_of(Path(file))
        if cf:
            for r in reversed(cf.replaced):
                old = parse(r.path).get(name)
                if old is None:
                    continue
                v = cppexpr.evaluate(old[0], ev)
                src["overrides"].append({"file": str(r.path), "line": old[1], "expr": old[0], "value": v})
        src["also"] = [str(w) for w in winners if str(w) != file and name in parse(w)]
        sources[name] = src
    return values, sources


def dropped_keys(reg: ConfigRegistry, keys: set[str]) -> list[tuple[str, str, str]]:
    """(key, overriding file, replaced file): keys a replaced default defined that its override no longer defines.

    The F´ build replaces the whole file, so such a key is undefined in the deployment (or comes from elsewhere).
    """
    out = []
    for cf in reg.files.values():
        if not cf.replaced or cf.winner.path.suffix not in config_registry.HEADER_SUFFIXES:
            continue
        now = parse_file(cf.winner.path)
        for r in cf.replaced:
            for k in parse_file(r.path):
                if k in keys and k not in now:
                    out.append((k, str(cf.winner.path), str(r.path)))
    return out


def read_config(dirs: list[Path], fallback: Callable[[str], Optional[int]]) -> tuple[dict[str, int], dict[str, str]]:
    """Evaluate the constants of plain config dirs (priority order, first wins); returns (values, {name: file})."""
    values, sources = resolve(config_registry.from_dirs(dirs), fallback)
    return values, {k: s["file"] for k, s in sources.items()}
