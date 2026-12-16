"""Which file supplies each F´ configuration file, the way the F´ build decides it.

F´ v4 assembles a deployment's configuration from ``register_fprime_config`` calls (cmake/API.cmake,
cmake/config_assembler.cmake):

* only files listed under ``HEADERS``, ``SOURCES``, ``AUTOCODER_INPUTS`` or ``CONFIGURATION_OVERRIDES`` are configuration;
  other files sitting in a config directory are not;
* a ``CONFIGURATION_OVERRIDES`` entry replaces the **whole file** of the same file name registered earlier, so a value is
  never merged key by key across files;
* registrations are processed platform -> framework (``default/config``, subtopology configs) -> libraries -> project,
  and the last registration of a file name wins.

The analysis reads configuration values only from the winning files, and records the chain of replaced files, so the
report can say where each value comes from and what it overrode.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional

if TYPE_CHECKING:  # pragma: no cover
    from .project import ProjectLayout

CONFIG_SUFFIXES = (".hpp", ".h", ".fpp", ".cpp", ".hh", ".hxx")
HEADER_SUFFIXES = (".hpp", ".h", ".hh", ".hxx")
_LIST_KEYS = {"SOURCES", "HEADERS", "AUTOCODER_INPUTS", "CONFIGURATION_OVERRIDES"}
_OTHER_KEYS = {"DEPENDS", "INTERFACE", "STATIC", "GLOBAL_IMPLICIT_DEPENDENCY", "BASE_CONFIG", "CHOOSES_IMPLEMENTATIONS",
               "EXCLUDE_FROM_ALL", "REQUIRES"}
_TIERS = {"platform": 0, "framework": 1, "library": 2, "project": 3}


@dataclass
class Registration:
    """One file as a configuration module lists it."""

    path: Path
    module: Path  # directory of the CMakeLists.txt (or config directory) that registers it
    tier: str  # platform | framework | library | project
    override: bool  # listed under CONFIGURATION_OVERRIDES
    how: str = "cmake"  # cmake | config_directory | default_dir


@dataclass
class ConfigFile:
    name: str
    chain: list[Registration] = field(default_factory=list)  # first registration ... winner

    @property
    def winner(self) -> Registration:
        return self.chain[-1]

    @property
    def replaced(self) -> list[Registration]:
        return self.chain[:-1]


@dataclass
class ConfigRegistry:
    files: dict[str, ConfigFile] = field(default_factory=dict)
    unregistered: list[Path] = field(default_factory=list)  # headers in config modules that no call lists
    notes: list[str] = field(default_factory=list)
    modules: list[Path] = field(default_factory=list)

    def add(self, reg: Registration) -> None:
        name = reg.path.name
        cf = self.files.get(name)
        if cf is None:
            if reg.override and reg.how == "cmake":
                self.notes.append(f"{reg.path} is a CONFIGURATION_OVERRIDE but no earlier configuration supplies {name} "
                                  "(the F´ build rejects this)")
            self.files[name] = ConfigFile(name, [reg])
            return
        if any(r.path == reg.path for r in cf.chain):
            return
        if not reg.override and reg.how == "cmake" and cf.winner.how == "cmake":
            self.notes.append(f"{reg.path} registers {name} as a new file, but {cf.winner.path} already supplies it "
                              "(the F´ build rejects this; list it under CONFIGURATION_OVERRIDES)")
        cf.chain.append(reg)

    def winner(self, name: str) -> Optional[Path]:
        cf = self.files.get(name)
        return cf.winner.path if cf else None

    def winning_files(self, suffixes: Iterable[str] = CONFIG_SUFFIXES) -> list[Path]:
        suffixes = tuple(suffixes)
        return [cf.winner.path for cf in self.files.values() if cf.winner.path.suffix in suffixes and cf.winner.path.is_file()]

    def losers(self) -> set[Path]:
        return {r.path.resolve() for cf in self.files.values() for r in cf.replaced}

    def by_module(self) -> list[dict]:
        """Every configuration module found, in processing order, with the files it lists and which of them the build uses."""
        mods: dict[Path, dict] = {}
        for cf in self.files.values():
            for r in cf.chain:
                m = mods.setdefault(r.module, {"dir": r.module, "tier": r.tier, "how": r.how, "files": []})
                m["files"].append({"name": cf.name, "path": r.path, "override": r.override, "used": r is cf.winner,
                                   "replaced_by": None if r is cf.winner else cf.winner.path})
        order = {m: i for i, m in enumerate(self.modules)}
        return sorted(mods.values(), key=lambda m: (_TIERS.get(m["tier"], 9), order.get(m["dir"], -1), str(m["dir"])))

    def chain_of(self, path: Path) -> Optional[ConfigFile]:
        cf = self.files.get(path.name)
        if cf and any(r.path.resolve() == path.resolve() for r in cf.chain):
            return cf
        return None


# ---------------------------------------------------------------------------------------------- CMake parsing
def _strip_cmake_comments(text: str) -> str:
    text = re.sub(r"#\[(=*)\[.*?\]\1\]", " ", text, flags=re.S)
    return re.sub(r'#[^\n]*', "", text)


def _call_iter(text: str, names: tuple[str, ...]) -> list[tuple[str, str]]:
    """(command, body) of every call to one of ``names`` in file order (case-insensitive; parentheses balanced)."""
    out = []
    for m in re.finditer(r"\b(" + "|".join(map(re.escape, names)) + r")\s*\(", text, flags=re.I):
        i, depth, quote = m.end(), 1, False
        start = i
        while i < len(text) and depth:
            c = text[i]
            if c == '"' and text[i - 1] != "\\":
                quote = not quote
            elif not quote:
                depth += c == "("
                depth -= c == ")"
            i += 1
        out.append((m.group(1).lower(), text[start:i - 1]))
    return out


def _calls(text: str, name: str) -> list[str]:
    return [body for _, body in _call_iter(text, (name,))]


def _tokens(body: str) -> list[str]:
    return [a if a is not None and a != "" else b for a, b in re.findall(r'"((?:[^"\\]|\\.)*)"|([^\s"]+)', body)]


_VAR = re.compile(r"\$\{(\w+)\}")


def _glob(base: Path, pattern: str, recurse: bool) -> list[str]:
    pat = Path(pattern)
    root = pat.parent if pat.is_absolute() else base / pat.parent
    try:
        found = root.rglob(pat.name) if recurse else root.glob(pat.name)
        return sorted(str(p) for p in found if p.is_file())
    except (ValueError, OSError):
        return []


def _variables(text: str, d: Path) -> dict[str, list[str]]:
    """``set()``, ``list(APPEND|PREPEND)`` and ``file(GLOB[_RECURSE])`` variables of one CMakeLists.txt, in file order.

    Control flow (if/foreach/function) is not interpreted.
    """
    var: dict[str, list[str]] = {"CMAKE_CURRENT_LIST_DIR": [str(d)], "CMAKE_CURRENT_SOURCE_DIR": [str(d)]}
    for cmd, body in _call_iter(text, ("set", "list", "file")):
        toks = [t for raw in _tokens(body) for t in _expand(raw, var)]
        if cmd == "set" and toks:
            var[toks[0]] = [t for t in toks[1:] if t not in ("CACHE", "PARENT_SCOPE", "FORCE", "INTERNAL", "STRING", "PATH", "FILEPATH")]
        elif cmd == "list" and len(toks) >= 2 and toks[0].upper() in ("APPEND", "PREPEND"):
            old = var.get(toks[1], [])
            var[toks[1]] = old + toks[2:] if toks[0].upper() == "APPEND" else toks[2:] + old
        elif cmd == "file" and len(toks) >= 3 and toks[0].upper() in ("GLOB", "GLOB_RECURSE"):
            rest, files, i = toks[2:], [], 0
            while i < len(rest):
                t = rest[i]
                if t in ("RELATIVE", "LIST_DIRECTORIES"):
                    i += 2
                    continue
                if t not in ("CONFIGURE_DEPENDS", "FOLLOW_SYMLINKS"):
                    files += _glob(d, t, toks[0].upper() == "GLOB_RECURSE")
                i += 1
            var[toks[1]] = files
    return var


def _expand(tok: str, var: dict[str, list[str]]) -> list[str]:
    m = re.fullmatch(r"\$\{(\w+)\}", tok)
    if m:
        return list(var.get(m.group(1), [tok]))
    out = _VAR.sub(lambda mm: ";".join(var[mm.group(1)]) if mm.group(1) in var else mm.group(0), tok)
    return [x for x in out.split(";") if x]


def parse_registrations(cmakelists: Path) -> list[tuple[Path, bool]]:
    """(file, is_override) for every file a CMakeLists.txt's ``register_fprime_config`` calls list.

    Paths may be given literally, relative to the CMakeLists.txt, or through variables set in the same file
    (``set``, ``list(APPEND)``, ``file(GLOB)``). Anything still holding an unresolved ``${...}`` is skipped.
    """
    try:
        text = _strip_cmake_comments(cmakelists.read_text(errors="ignore"))
    except OSError:
        return []
    d = cmakelists.parent
    if "register_fprime_config" not in text:
        return []
    var = _variables(text, d)
    out: list[tuple[Path, bool]] = []
    for body in _calls(text, "register_fprime_config"):
        section: Optional[str] = None
        for tok in (t for raw in _tokens(body) for t in _expand(raw, var)):
            if tok in _LIST_KEYS:
                section = tok
                continue
            if tok in _OTHER_KEYS:
                section = None
                continue
            if section is None or "${" in tok:
                continue
            p = Path(tok)
            p = (p if p.is_absolute() else d / p).resolve()
            out.append((p, section == "CONFIGURATION_OVERRIDES"))
    return out


# ---------------------------------------------------------------------------------------------- discovery
def build(layout: "ProjectLayout") -> ConfigRegistry:
    """Mirror the F´ build's configuration assembly for ``layout``'s deployment."""
    from .project import _is_deployment_dir, _platform_key, _skip_dir

    reg = ConfigRegistry()
    dep = layout.deployment_dir.resolve()
    proj = layout.project_root.resolve()
    root = layout.fprime_root.resolve() if layout.fprime_root else None
    libs = [lib.resolve() for lib in layout.library_dirs]
    bases: list[tuple[Path, str]] = []
    if root:
        bases.append((root, "framework"))
    bases += [(lib, "library") for lib in libs if lib != root]
    bases.append((proj, "project"))
    if not any(b == dep or b in dep.parents for b, _ in bases):
        bases.append((dep, "project"))  # a deployment kept outside the project root
    other_roots = {b for b, _ in bases}

    deployments: dict[Path, bool] = {}

    def foreign(d: Path) -> bool:
        """Config inside another deployment configures that deployment, not this one."""
        for a in [d, *d.parents]:
            if a in other_roots:
                break
            if a not in deployments:
                deployments[a] = _is_deployment_dir(a)
            if a != dep and a not in dep.parents and dep not in a.parents and deployments[a]:
                return True
        return False

    found: list[tuple[int, int, int, Path, list[tuple[Path, bool]]]] = []  # (tier, is_override_module, closeness, dir, files)
    platforms: dict[tuple[str, ...], Path] = {}
    for base, tier in bases:
        for dirpath, dirnames, filenames in os.walk(base):
            d = Path(dirpath).resolve()
            dirnames[:] = sorted(n for n in dirnames if not _skip_dir(d, n) and (d / n).resolve() not in other_roots)
            if "CMakeLists.txt" not in filenames:
                continue
            files = parse_registrations(d / "CMakeLists.txt")
            if not files or foreign(d):
                continue
            t = tier
            key = _platform_key(d / "CMakeLists.txt")
            if key is not None:
                t = "platform"
                if key in platforms:  # a build selects one platform: the last root's wins
                    found = [f for f in found if f[3] != platforms[key]]
                platforms[key] = d
            closeness = len(os.path.commonpath([str(d), str(dep)]).split(os.sep))
            found.append((_TIERS[t], int(any(o for _, o in files)), closeness, d, files))

    found.sort(key=lambda f: (f[0], f[1], f[2]))
    reg.modules = [f[3] for f in found]  # processing order
    tier_name = {v: k for k, v in _TIERS.items()}
    registered_dirs: set[Path] = set()
    default_cfg = layout.default_config_dir.resolve() if layout.default_config_dir else None
    if default_cfg and not any(f[3] == default_cfg for f in found):
        # A framework tree without CMake registration (test fixtures, trimmed checkouts): every file is a default.
        for f in sorted(default_cfg.rglob("*")):
            if f.is_file() and f.suffix in CONFIG_SUFFIXES:
                reg.add(Registration(f.resolve(), default_cfg, "framework", False, "default_dir"))
        registered_dirs.add(default_cfg)
    for tier, _, _, d, files in found:
        registered_dirs.add(d)
        for p, is_override in files:
            reg.add(Registration(p, d, tier_name[tier], is_override))

    cfg = layout.config_dir.resolve() if layout.config_dir and layout.config_dir.is_dir() else None
    if cfg and cfg not in registered_dirs and not any(cfg in d.parents for d in registered_dirs):
        # settings.ini ``config_directory`` without a register_fprime_config call (older layouts): its files replace
        # same-named framework files.
        for f in sorted(cfg.rglob("*")):
            if f.is_file() and f.suffix in CONFIG_SUFFIXES:
                reg.add(Registration(f.resolve(), cfg, "project", True, "config_directory"))
        registered_dirs.add(cfg)

    listed = {r.path for cf in reg.files.values() for r in cf.chain}
    for d in sorted(registered_dirs):
        for f in sorted(d.iterdir()) if d.is_dir() else []:
            if f.is_file() and f.suffix in HEADER_SUFFIXES and f.resolve() not in listed:
                reg.unregistered.append(f.resolve())
    return reg


def from_dirs(dirs: list[Path]) -> ConfigRegistry:
    """A registry from plain directories in priority order (first wins), each file replacing same-named later ones."""
    reg = ConfigRegistry()
    for i, d in enumerate(reversed(dirs)):
        for f in sorted(list(d.glob("*.hpp")) + list(d.glob("*.h"))):
            reg.add(Registration(f.resolve(), d, "project" if i else "framework", bool(i), "config_directory"))
    return reg


def display_path(path: str | Path, layout: Optional["ProjectLayout"]) -> str:
    """A short path for the report: project-relative, or prefixed with the framework / library it is in."""
    p = Path(path)
    if layout is None:
        return str(p)
    cands: list[tuple[Path, str]] = []
    if layout.fprime_root:
        cands.append((layout.fprime_root.resolve(), "fprime"))
    cands += [(lib.resolve(), lib.name) for lib in layout.library_dirs]
    cands.append((layout.project_root.resolve(), ""))
    best: Optional[tuple[int, str]] = None
    for base, label in cands:
        try:
            rel = p.resolve().relative_to(base)
        except ValueError:
            continue
        depth = len(base.parts)
        if best is None or depth > best[0]:
            best = (depth, f"{label}/{rel}" if label else str(rel))
    return best[1] if best else str(p)
