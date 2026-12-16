"""Read what a configured F´ build directory (``fprime-util generate``) says the deployment is built from.

The source-tree analysis predicts the build's configuration assembly (:mod:`config_registry`). A build directory
records the outcome instead:

* ``CMakeCache.txt``: framework path, project root, library locations, platform and toolchain;
* the configuration copies CMake writes into the build cache: one file per configuration file name, holding the content
  of the registration that won (``cmake/config_assembler.cmake``);
* the topology module's ``fpp-import-list`` and ``fpp-source-list``: the exact FPP files the topology is analyzed with.

:func:`reconcile` compares the build's configuration copies with the source-tree prediction, so the analysis uses what
the build used and reports where the two disagree.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from .config_registry import CONFIG_SUFFIXES, ConfigRegistry, Registration

if TYPE_CHECKING:  # pragma: no cover
    from .project import ProjectLayout

_SKIP = {"CMakeFiles", "sub-build-info-cache", ".git"}
_SKIP_TOP = {"bin", "lib", "build-artifacts", "dict"}  # build outputs, only at the top of the build dir
_CACHE_LINE = re.compile(r"^([A-Za-z_][\w.-]*):[A-Z]+=(.*)$")
_TOPOLOGY_DEF = re.compile(r"^\s*(?:deployment\s+)?topology\s+\w+", re.M)


class BuildDirError(ValueError):
    pass


@dataclass
class BuildCheck:
    """One configuration file where the build and the source-tree prediction differ."""

    kind: str  # "resolution" (build used another source file) | "stale" (copy matches no source) | "missing"
    name: str  # configuration file name
    build_copy: str
    used: Optional[str]  # source file the build copy matches (None when stale)
    predicted: Optional[str]  # source file the source-tree resolution picks


@dataclass
class BuildInfo:
    path: Path
    cache: dict[str, str] = field(default_factory=dict)
    config_copies: dict[str, Path] = field(default_factory=dict)  # file name -> build-cache copy
    topology_sources: list[Path] = field(default_factory=list)  # the topology module's own .fpp files
    topology_imports: list[Path] = field(default_factory=list)  # everything it imports (config as build copies)
    notes: list[str] = field(default_factory=list)

    @property
    def framework_path(self) -> Optional[Path]:
        return _path(self.cache.get("FPRIME_FRAMEWORK_PATH"))

    @property
    def project_root(self) -> Optional[Path]:
        return _path(self.cache.get("FPRIME_PROJECT_ROOT"))

    @property
    def library_locations(self) -> list[Path]:
        raw = self.cache.get("FPRIME_LIBRARY_LOCATIONS", "")
        return [Path(p).resolve() for p in re.split(r"[;:]", raw) if p.strip()]

    @property
    def toolchain(self) -> Optional[str]:
        return self.cache.get("FPRIME_TOOLCHAIN_NAME") or None

    @property
    def platform(self) -> Optional[str]:
        return self.cache.get("FPRIME_PLATFORM") or self.cache.get("FPRIME_CACHED_PLATFORM") or None

    def fpp_files(self) -> list[Path]:
        return [*self.topology_imports, *self.topology_sources]


def _path(v: Optional[str]) -> Optional[Path]:
    return Path(v).resolve() if v and v.strip() else None


def find_auto(project_root: Path, toolchain: Optional[str]) -> Optional[Path]:
    """``build-fprime-automatic-<toolchain>`` under the project root, as ``fprime-util generate`` creates it."""
    for name in ([toolchain] if toolchain else []) + ["native"]:
        d = project_root / f"build-fprime-automatic-{name}"
        if (d / "CMakeCache.txt").is_file():
            return d.resolve()
    return None


def load(path: str | Path) -> BuildInfo:
    d = Path(path).resolve()
    cache_file = d / "CMakeCache.txt"
    if not cache_file.is_file():
        raise BuildDirError(f"{d} is not a configured build directory (no CMakeCache.txt); run `fprime-util generate` first")
    info = BuildInfo(d)
    for line in cache_file.read_text(errors="ignore").splitlines():
        m = _CACHE_LINE.match(line)
        if m:
            info.cache[m.group(1)] = m.group(2)
    if "FPRIME_FRAMEWORK_PATH" not in info.cache:
        raise BuildDirError(f"{d} is not an F´ build directory (CMakeCache.txt has no FPRIME_FRAMEWORK_PATH)")
    return info


def _read_list(f: Path) -> list[Path]:
    try:
        text = f.read_text(errors="ignore")
    except OSError:
        return []
    return [Path(p.strip()) for p in re.split(r"[;\n]", text) if p.strip()]


def index(info: BuildInfo, deployment_dir: Path, config_names: set[str]) -> None:
    """Find the build-cache configuration copies and the deployment topology's FPP lists."""
    dep = deployment_dir.resolve()
    candidates: list[tuple[int, Path, list[Path]]] = []
    for dirpath, dirnames, filenames in os.walk(info.path):
        here = Path(dirpath)
        dirnames[:] = [n for n in dirnames if n not in _SKIP and not n.startswith(".") and not (here == info.path and n in _SKIP_TOP)]
        for f in filenames:
            if f in config_names and Path(f).suffix in CONFIG_SUFFIXES:
                p = here / f
                if f in info.config_copies and info.config_copies[f] != p:
                    info.notes.append(f"The build directory holds two copies of {f}: {info.config_copies[f]} and {p}")
                info.config_copies.setdefault(f, p)
        if "fpp-source-list" in filenames:
            srcs = _read_list(here / "fpp-source-list")
            mine = [s for s in srcs if dep == s.resolve() or dep in s.resolve().parents]
            if mine:
                topo = sum(1 for s in mine if s.is_file() and _TOPOLOGY_DEF.search(s.read_text(errors="ignore")))
                candidates.append((topo, here, srcs))
    if candidates:
        candidates.sort(key=lambda c: (c[0], -len(c[1].parts)), reverse=True)
        _, mod, srcs = candidates[0]
        info.topology_sources = srcs
        info.topology_imports = _read_list(mod / "fpp-import-list")
    else:
        info.notes.append(f"The build directory has no FPP lists for {dep}; the FPP files are collected from the source tree")


def _same(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def reconcile(info: BuildInfo, registry: ConfigRegistry) -> list[BuildCheck]:
    """Make ``registry`` name the file the build used for each configuration file, and report where it differs.

    * build copy equal to the predicted winner: nothing to report;
    * equal to another registration of that name: the build resolved the override differently; that registration
      becomes the winner;
    * equal to none: the copy is stale (a source changed since the build was configured) or comes from a registration
      the source tree scan did not find; the build copy itself becomes the winner.
    """
    checks: list[BuildCheck] = []
    for name, cf in registry.files.items():
        copy = info.config_copies.get(name)
        if copy is None:
            continue
        predicted = cf.winner.path
        if _same(copy, predicted):
            continue
        match = next((r for r in reversed(cf.replaced) if _same(copy, r.path)), None)
        if match is not None:
            cf.chain.remove(match)
            cf.chain.append(match)
            checks.append(BuildCheck("resolution", name, str(copy), str(match.path), str(predicted)))
        else:
            cf.chain.append(Registration(copy.resolve(), copy.parent, "build", True, "build_cache"))
            checks.append(BuildCheck("stale", name, str(copy), None, str(predicted)))
    return checks


def source_for(path: Path, registry: ConfigRegistry, info: BuildInfo) -> Path:
    """The source file a build-cache configuration copy came from (the copy itself when it matches none)."""
    p = path.resolve()
    if info.config_copies.get(p.name, Path()).resolve() != p:
        return p
    cf = registry.files.get(p.name)
    return cf.winner.path if cf else p
