"""Drop .fpp files the deployment can never reach.

Every library checkout contributes all of its .fpp files, but a deployment uses a fraction of them and unused
ones often clash (duplicate base IDs, missing optional dependencies). We parse each file (syntax only), record
the symbols it defines and the names it references, then keep only files reachable from the deployment's own files.
Resolution is deliberately over-approximate: keeping an unneeded file is harmless, dropping a needed one is not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

Path_ = tuple[str, ...]

_SYMBOL_DEFS = {
    "DefAbsType", "DefAliasType", "DefArray", "DefComponent", "DefComponentInstance", "DefConstant", "DefEnum",
    "DefInterface", "DefPort", "DefStateMachine", "DefStruct", "DefTopology", "DefModuleTemplate",
}
_SCOPES = {"DefModule", "DefComponent"}
_CPP_PATH = re.compile(r"\b[A-Za-z_]\w*(?:::[A-Za-z_]\w*)+")


@dataclass
class PruneResult:
    kept: list[Path]
    dropped: list[Path]


class _FileInfo:
    def __init__(self) -> None:
        self.names: set[Path_] = set()  # every definition, modules included (for scope lookup)
        self.symbols: set[Path_] = set()  # definitions a reference can bind to
        self.refs: list[tuple[Path_, Path_]] = []  # (enclosing scope, referenced path)
        self.cpp_paths: set[Path_] = set()


def _qual_path(node) -> Optional[Path_]:
    parts: list[str] = []
    n = node
    while n is not None:
        data = getattr(getattr(n, "name", None), "data", None)
        if data is None:
            return None
        parts.append(str(data))
        n = getattr(n, "qualifier", None)
    return tuple(reversed(parts))


def _expr_path(expr) -> Optional[Path_]:
    kind = getattr(expr, "kind", None)
    kt = type(kind).__name__
    if kt == "Ident":
        v = getattr(kind, "value", None)
        return (str(v),) if v is not None else None
    if kt == "Dot":
        head = _expr_path(getattr(kind, "e", None))
        tail = getattr(getattr(kind, "id", None), "data", None)
        return head + (str(tail),) if head is not None and tail is not None else None
    return None


def _code_text(code) -> str:
    return str(getattr(code, "data", code) or "")


def _scan(node, scope: Path_, info: _FileInfo) -> None:
    t = type(node).__name__
    name = getattr(node, "name", None)
    inner = scope
    if t in _SCOPES and isinstance(name, str):
        inner = scope + (name,)
        info.names.add(inner)
        if t == "DefComponent":
            info.symbols.add(inner)
    elif t in _SYMBOL_DEFS and isinstance(name, str):
        q = scope + (name,)
        info.names.add(q)
        info.symbols.add(q)
    elif t in ("Qualified", "Unqualified"):
        p = _qual_path(node)
        if p:
            info.refs.append((scope, p))
    elif t == "Expr":
        p = _expr_path(node)
        if p:
            info.refs.append((scope, p))
    elif t == "SpecInit":
        for m in _CPP_PATH.findall(_code_text(getattr(node, "code", ""))):
            info.cpp_paths.add(tuple(m.split("::")))
    for c in node.children:
        _scan(c, inner, info)


def _parse(fpp, path: Path) -> Optional[_FileInfo]:
    try:
        tree = fpp.parse(str(path))
    except Exception:
        return None
    if tree.has_errors:
        return None
    info = _FileInfo()
    for unit in tree.units:
        for m in unit.members:
            _scan(m, (), info)
    return info


def _resolve(scope: Path_, path: Path_, names: set[Path_], symbols: set[Path_]) -> Optional[Path_]:
    """FPP scoping: bind the first identifier in the innermost enclosing scope that defines it."""
    for k in range(len(scope), -1, -1):
        if scope[:k] + (path[0],) in names:
            full = scope[:k] + path
            for j in range(len(full), 0, -1):
                if full[:j] in symbols:
                    return full[:j]
            return None
    return None


def prune(files: list[Path], roots: Iterable[Path], keep_names: Iterable[str] = (), cpp_text: str = "") -> PruneResult:
    import fpp  # type: ignore

    infos: dict[Path, Optional[_FileInfo]] = {f: _parse(fpp, f) for f in files}
    names: set[Path_] = set()
    symbols: set[Path_] = set()
    defs: dict[Path_, set[Path]] = {}
    for f, info in infos.items():
        if info is None:
            continue
        names |= info.names
        symbols |= info.symbols
        for q in info.symbols:
            defs.setdefault(q, set()).add(f)

    suffixes: dict[Path_, set[Path_]] = {}
    for q in symbols:
        for i in range(len(q)):
            suffixes.setdefault(q[i:], set()).add(q)

    def by_suffix(p: Path_) -> set[Path_]:
        for j in range(len(p), 0, -1):
            hit = suffixes.get(p[:j])
            if hit:
                return hit
        return set()

    reach: set[Path] = {f for f in roots if f in infos}
    reach |= {f for f, info in infos.items() if info is None}  # unparseable: keep, the full analysis reports it
    pending = list(reach)

    def add(targets: Iterable[Path_]) -> None:
        for q in targets:
            for f in defs.get(q, ()):
                if f not in reach:
                    reach.add(f)
                    pending.append(f)

    for n in keep_names:
        p = tuple(n.replace("::", ".").split("."))
        add(by_suffix(p))
    for m in _CPP_PATH.findall(cpp_text):
        add(by_suffix(tuple(m.split("::"))))

    while pending:
        info = infos[pending.pop()]
        if info is None:
            continue
        for scope, path in info.refs:
            t = _resolve(scope, path, names, symbols)
            if t is not None:
                add([t])
        for p in info.cpp_paths:
            add(by_suffix(p))

    return PruneResult([f for f in files if f in reach], [f for f in files if f not in reach])


def default_roots(layout, files: list[Path], extra: Iterable[str | Path] = ()) -> list[Path]:
    """Files that are always needed: the deployment itself, project/default config, and F´'s Fw/ types."""
    dirs: list[Path] = [layout.deployment_dir.resolve()]
    if layout.config_dir:
        dirs.append(layout.config_dir.resolve())
    if layout.default_config_dir:
        dirs.append(layout.default_config_dir.resolve())
    if layout.fprime_root:
        dirs.append((layout.fprime_root / "Fw").resolve())
    extras = {Path(e).resolve() for e in extra}
    return [f for f in files if f in extras or any(d in f.parents for d in dirs)]
