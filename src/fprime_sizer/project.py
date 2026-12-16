"""Locate the F´ framework, project config and the FPP sources of a deployment."""

from __future__ import annotations

import configparser
import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional

if TYPE_CHECKING:  # pragma: no cover
    from .config_registry import ConfigRegistry

SKIP_DIR_NAMES = {
    ".git", "test", "tests", "docs", "node_modules", "__pycache__", ".venv", "venv",
    "FppTestProject", "fprime-venv", "logs", "site-packages",
}


def _skip_dir(parent: Path, name: str) -> bool:
    """Directories that never hold deployment sources: build trees, hidden dirs, templates, Python virtualenvs."""
    if name in SKIP_DIR_NAMES or name.startswith(("build-", ".")) or _is_template_name(name):
        return True
    return (parent / name / "pyvenv.cfg").is_file()


@dataclass
class ProjectLayout:
    deployment_dir: Path
    fprime_root: Optional[Path]
    project_root: Path
    config_dir: Optional[Path]
    library_dirs: list[Path] = field(default_factory=list)
    settings_file: Optional[Path] = None
    notes: list[str] = field(default_factory=list)
    toolchain: Optional[str] = None
    override_dirs: list[Path] = field(default_factory=list)  # CONFIGURATION_OVERRIDES dirs, nearest deployment first
    library_config_dirs: list[Path] = field(default_factory=list)  # library default config dirs
    _registry: Any = field(default=None, repr=False, compare=False)
    build: Any = field(default=None, repr=False, compare=False)  # build_dir.BuildInfo of a configured build, if any
    build_checks: list[Any] = field(default_factory=list, repr=False, compare=False)  # build_dir.BuildCheck list

    def config_registry(self) -> "ConfigRegistry":
        """Which file supplies each configuration file name, as the F´ build assembles it (computed once)."""
        if self._registry is None:
            from . import build_dir
            from .config_registry import build
            self._registry = build(self)
            if self.build is not None:
                # What the build actually used wins over the prediction; the differences are reported.
                build_dir.index(self.build, self.deployment_dir, set(self._registry.files))
                self.build_checks = build_dir.reconcile(self.build, self._registry)
        return self._registry

    @property
    def default_config_dir(self) -> Optional[Path]:
        if self.fprime_root and (self.fprime_root / "default" / "config").is_dir():
            return self.fprime_root / "default" / "config"
        return None

    def config_search_dirs(self) -> list[Path]:
        """Config dirs in priority order: build overrides, project config, library defaults, F´ defaults."""
        dirs: list[Path] = []
        for d in [*self.override_dirs, self.config_dir, *self.library_config_dirs, self.default_config_dir]:
            if d and d.is_dir() and d not in dirs:
                dirs.append(d)
        return dirs


def _find_settings(start: Path) -> Optional[Path]:
    for d in [start, *start.parents]:
        f = d / "settings.ini"
        if f.is_file():
            return f
    return None


def _looks_like_fprime(path: Path) -> bool:
    return (path / "Fw").is_dir() and (path / "Svc").is_dir() and (path / "default" / "config").is_dir()


def discover(
    deployment_dir: str | Path,
    fprime_root: Optional[str | Path] = None,
    project_root: Optional[str | Path] = None,
    config_dir: Optional[str | Path] = None,
    libraries: Iterable[str | Path] = (),
    build_dir: Optional[str | Path] = None,
    auto_build_dir: bool = False,
) -> ProjectLayout:
    """Locate the deployment's sources.

    ``build_dir``: a configured F´ build directory; its CMakeCache.txt framework path, project root and libraries take
    precedence over settings.ini (explicit arguments still win). ``auto_build_dir``: use the project's
    ``build-fprime-automatic-<toolchain>`` when it exists.
    """
    from . import build_dir as bd

    dep = Path(deployment_dir).resolve()
    notes: list[str] = []
    settings = _find_settings(dep)
    cfg_fprime = cfg_project = cfg_config = None
    cfg_libs: list[Path] = []
    toolchain: Optional[str] = None
    if settings:
        parser = configparser.ConfigParser()
        parser.read(settings)
        sec = parser["fprime"] if parser.has_section("fprime") else {}
        base = settings.parent
        toolchain = (sec.get("default_toolchain") or "").strip() or None

        def rel(v: str) -> Path:
            return (base / v.strip()).resolve()

        if sec.get("framework_path"):
            cfg_fprime = rel(sec["framework_path"])
        if sec.get("project_root"):
            cfg_project = rel(sec["project_root"])
        if sec.get("config_directory"):
            cfg_config = rel(sec["config_directory"])
        for key in ("library_locations", "library_location"):
            if sec.get(key):
                cfg_libs += [rel(v) for v in sec[key].replace(":", "\n").split() if v.strip()]

    build: Optional["bd.BuildInfo"] = bd.load(build_dir) if build_dir else None
    if build is None and auto_build_dir:
        guess = cfg_project or (settings.parent if settings else None)
        found = bd.find_auto(Path(project_root).resolve() if project_root else guess, toolchain) if (project_root or guess) else None
        if found:
            build = bd.load(found)
            if (cfg_fprime and build.framework_path and build.framework_path != cfg_fprime) or (
                    guess and build.project_root and build.project_root != guess.resolve()):
                notes.append(f"Ignoring build directory {found}: it was configured for another framework or project root "
                             "than settings.ini names (re-run `fprime-util generate`, or pass --build-dir to use it)")
                build = None
            else:
                notes.append(f"Using build directory {found} (auto-detected; --no-build-dir to analyze the source tree only)")
    if build is not None:
        for what, mine, theirs in (("framework path", cfg_fprime, build.framework_path), ("project root", cfg_project, build.project_root)):
            if mine and theirs and mine != theirs:
                notes.append(f"settings.ini {what} {mine} differs from the build directory's {theirs}; using the build's")
        cfg_fprime = build.framework_path or cfg_fprime
        cfg_project = build.project_root or cfg_project
        cfg_libs = build.library_locations or cfg_libs
        toolchain = build.toolchain or toolchain

    root = Path(fprime_root).resolve() if fprime_root else cfg_fprime
    if root is None:
        for cand in [dep, *dep.parents]:
            for sub in ("lib/fprime", "fprime", "."):
                if _looks_like_fprime(cand / sub):
                    root = (cand / sub).resolve()
                    break
            if root:
                break
    if root is not None and not _looks_like_fprime(root):
        notes.append(f"{root} does not look like an F´ checkout (missing Fw/, Svc/ or default/config/)")
    if root is None and os.environ.get("FPRIME_FRAMEWORK_PATH"):
        root = Path(os.environ["FPRIME_FRAMEWORK_PATH"]).resolve()

    proj = Path(project_root).resolve() if project_root else (cfg_project or (settings.parent if settings else dep))
    conf = Path(config_dir).resolve() if config_dir else cfg_config
    if conf is None and (proj / "config").is_dir() and proj != root:
        conf = proj / "config"
    libs = [Path(lib).resolve() for lib in libraries] or cfg_libs
    if not _is_deployment_dir(dep):
        inner = _find_deployment_dirs(dep, [p for p in (root, *libs) if p])
        if len(inner) == 1:
            dep = inner[0]
            notes.append(f"Using deployment {dep} (the only one under the given directory)")
        elif len(inner) > 1:
            names = ", ".join(str(d.relative_to(dep)) for d in sorted(inner))
            raise ValueError(f"{dep} contains {len(inner)} deployments ({names}); pass the one to analyze as the deployment argument")
    if conf is None:
        conf = _find_config_dir(proj, [p for p in (root, *libs) if p])
        if conf:
            notes.append(f"Using project config dir {conf} (auto-detected; override with --config-dir)")
    overrides, lib_cfg = _find_config_dirs(dep, proj, root, libs)
    layout = ProjectLayout(dep, root, proj, conf, libs, settings, notes, toolchain, overrides, lib_cfg)
    layout.build = build
    return layout


def _find_config_dirs(dep: Path, proj: Path, root: Optional[Path], libs: list[Path]) -> tuple[list[Path], list[Path]]:
    """Dirs registered with ``register_fprime_config``: (CONFIGURATION_OVERRIDES dirs, library default dirs).

    Dirs inside another deployment are ignored: they configure that deployment, not this one.
    """
    bases = [proj] + [r for r in (root, *libs) if r and proj not in r.parents and r != proj]
    skip_roots = [root] if root else []
    deployments: dict[Path, bool] = {}

    def is_dep(p: Path) -> bool:
        if p not in deployments:
            deployments[p] = _is_deployment_dir(p)
        return deployments[p]

    def foreign(d: Path) -> bool:
        for a in [d, *d.parents]:
            if a == proj or a in proj.parents:
                break
            if a != dep and a not in dep.parents and dep not in a.parents and is_dep(a):
                return True
        return False

    overrides: list[Path] = []
    defaults: list[Path] = []
    for base in bases:
        for dirpath, dirnames, filenames in os.walk(base):
            d = Path(dirpath).resolve()
            dirnames[:] = [n for n in dirnames if not _skip_dir(d, n)]
            if "CMakeLists.txt" not in filenames or any(r in d.parents for r in skip_roots):
                continue
            try:
                text = (d / "CMakeLists.txt").read_text(errors="ignore")
            except OSError:
                continue
            if "register_fprime_config" not in text or foreign(d):
                continue
            if "CONFIGURATION_OVERRIDES" in text:
                if d not in overrides:
                    overrides.append(d)
            elif d not in defaults:
                defaults.append(d)

    def closeness(d: Path) -> int:
        return len(os.path.commonpath([str(d), str(dep)]).split(os.sep))

    overrides.sort(key=closeness, reverse=True)
    defaults.sort(key=closeness, reverse=True)
    return overrides, defaults


def _find_deployment_dirs(base: Path, avoid: list[Path]) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, _ in os.walk(base):
        d = Path(dirpath).resolve()
        dirnames[:] = [n for n in dirnames if not _skip_dir(d, n) and (d / n).resolve() not in avoid]
        if _is_deployment_dir(d):
            found.append(d)
            dirnames[:] = []
    return found


def _find_config_dir(proj: Path, avoid: list[Path]) -> Optional[Path]:
    """A dir under the project (usually `config/`, but e.g. `config-myproject/`) holding F´'s AcConstants.fpp override."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(proj):
        d = Path(dirpath).resolve()
        dirnames[:] = [n for n in dirnames if not _skip_dir(d, n) and (d / n).resolve() not in avoid]
        if "AcConstants.fpp" in filenames:
            found.append(d)
    return min(found, key=lambda p: (len(p.parts), p.name != "config")) if found else None


def _platform_key(path: Path) -> Optional[tuple[str, ...]]:
    """For `.../cmake/platform/<name>/<rest>` return `<rest>`; F´ builds select one <name>."""
    parts = path.parts
    for i in range(len(parts) - 3):
        if parts[i] == "cmake" and parts[i + 1] == "platform":
            return parts[i + 3:]
    return None


_DEPLOYMENT_DEF = re.compile(r"^\s*(?:deployment\s+topology\b|system\s+\w+\s*:)", re.M)


def _is_deployment_dir(path: Path) -> bool:
    """A deployment has a Top/ dir holding a topology, or .fpp files declaring a deployment topology/system."""
    top = path / "Top"
    try:
        if top.is_dir():
            for f in top.glob("*.fpp"):
                if "topology" in f.read_text(errors="ignore"):
                    return True
        for f in path.glob("*.fpp"):
            if _DEPLOYMENT_DEF.search(f.read_text(errors="ignore")):
                return True
    except OSError:
        pass
    return False


def _is_template_name(name: str) -> bool:
    """Cookiecutter/Jinja templates (``{{cookiecutter.name}}``) are scaffolding, not FPP."""
    return "{{" in name or "{%" in name


def _walk_fpp(root: Path, skip: set[Path], deployment: Path, excludes: list[str]) -> list[Path]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        keep = []
        for name in dirnames:
            sub = (d / name).resolve()
            if _skip_dir(d, name):
                continue
            if sub in skip:
                continue
            # Other deployments define their own topologies (and may clash): skip them,
            # unless the deployment we analyze lives inside.
            if sub != deployment and deployment not in sub.parents and sub not in deployment.parents and _is_deployment_dir(sub):
                continue
            keep.append(name)
        dirnames[:] = keep
        for f in filenames:
            if f.endswith(".fpp") and not _is_template_name(f):
                p = (d / f).resolve()
                if any(fnmatch.fnmatch(str(p), pat) for pat in excludes):
                    continue
                out.append(p)
    return out


_INCLUDE = re.compile(r'^\s*include\s+"([^"]+)"', re.M)
def _included_fpp(files: list[Path]) -> set[Path]:
    """.fpp files pulled in by an ``include "x.fpp"`` directive; they are fragments, not standalone inputs."""
    inc: set[Path] = set()
    for f in files:
        try:
            text = f.read_text(errors="ignore")
        except OSError:
            continue
        for rel in _INCLUDE.findall(text):
            if rel.endswith(".fpp"):
                inc.add((f.parent / rel).resolve())
    return inc


def collect_fpp_files(layout: ProjectLayout, excludes: Iterable[str] = (), extra: Iterable[str | Path] = ()) -> list[Path]:
    """All FPP files needed to analyze the deployment, with config overrides applied."""
    excludes = list(excludes)
    dep = layout.deployment_dir
    files: list[Path] = []
    roots: list[Path] = []
    if layout.fprime_root:
        roots.append(layout.fprime_root)
    roots += layout.library_dirs
    if layout.project_root not in roots:
        roots.append(layout.project_root)
    if dep not in roots and not any(r in dep.parents for r in roots):
        roots.append(dep)

    seen: set[Path] = set()
    for r in roots:
        # nested roots (e.g. lib/fprime inside the project) are walked separately
        skip = {o for o in roots if o != r and r in o.parents}
        if layout.config_dir and r != layout.config_dir:
            skip.add(layout.config_dir)
        for f in _walk_fpp(r, skip, dep, excludes):
            if f not in seen:
                seen.add(f)
                files.append(f)

    # A build selects a single platform: when several cmake/platform/<name>/ trees define
    # the same file (Platform/PlatformTypes.fpp), keep the one from the last root
    # (libraries/project override the framework).
    chosen: dict[tuple[str, ...], Path] = {}
    for f in files:
        key = _platform_key(f)
        if key is not None:
            chosen[key] = f
    files = [f for f in files if (k := _platform_key(f)) is None or chosen[k] == f]

    # Configuration files: keep only the file the F´ build would use for each name (CONFIGURATION_OVERRIDES and a
    # settings.ini config_directory replace same-named files as a whole; see config_registry).
    reg = layout.config_registry()
    losers = reg.losers()
    files = [f for f in files if f not in losers]
    included = _included_fpp(files)
    files = [f for f in files if f not in included]
    if layout.config_dir and layout.config_dir.is_dir():
        cfg = layout.config_dir.resolve()
        for p in sorted(cfg.rglob("*.fpp")):
            p = p.resolve()
            cf = reg.chain_of(p)
            if p in seen or p in losers or p in files or _is_template_name(p.name):
                continue
            if cf is None and any(m == cfg or m in cfg.parents or cfg in m.parents for m in reg.modules):
                continue  # in a registered config module but not listed: not part of the build
            files.append(p)
    for e in extra:
        p = Path(e).resolve()
        if p not in seen:
            files.append(p)
    return files


def collect_cpp_files(layout: ProjectLayout) -> list[Path]:
    """C++ sources of the deployment (for DividerSet, configure() calls, ...)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(layout.deployment_dir):
        dirnames[:] = [d for d in dirnames if not _skip_dir(Path(dirpath), d)]
        for f in filenames:
            if f.endswith((".cpp", ".hpp", ".cc", ".h")):
                out.append(Path(dirpath) / f)
    return out
