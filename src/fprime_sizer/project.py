"""Locate the F´ framework, project config and the FPP sources of a deployment."""

from __future__ import annotations

import configparser
import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

SKIP_DIR_NAMES = {
    ".git", "test", "tests", "docs", "node_modules", "__pycache__", ".venv", "venv",
    "FppTestProject", "fprime-venv", "logs",
}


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

    @property
    def default_config_dir(self) -> Optional[Path]:
        if self.fprime_root and (self.fprime_root / "default" / "config").is_dir():
            return self.fprime_root / "default" / "config"
        return None

    def config_search_dirs(self) -> list[Path]:
        """Config dirs in priority order (project override first)."""
        dirs = []
        if self.config_dir and self.config_dir.is_dir():
            dirs.append(self.config_dir)
        if self.default_config_dir:
            dirs.append(self.default_config_dir)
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
) -> ProjectLayout:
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
    if conf is None:
        conf = _find_config_dir(proj, [p for p in (root, *libs) if p])
        if conf:
            notes.append(f"Using project config dir {conf} (auto-detected; override with --config-dir)")
    return ProjectLayout(dep, root, proj, conf, libs, settings, notes, toolchain)


def _find_deployment_dirs(base: Path, avoid: list[Path]) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, _ in os.walk(base):
        d = Path(dirpath).resolve()
        dirnames[:] = [n for n in dirnames
                       if n not in SKIP_DIR_NAMES and not n.startswith(("build-", ".")) and (d / n).resolve() not in avoid]
        if _is_deployment_dir(d):
            found.append(d)
            dirnames[:] = []
    return found


def _find_config_dir(proj: Path, avoid: list[Path]) -> Optional[Path]:
    """A dir under the project (usually `config/`, but e.g. `config-myproject/`) holding F´'s AcConstants.fpp override."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(proj):
        d = Path(dirpath).resolve()
        dirnames[:] = [n for n in dirnames
                       if n not in SKIP_DIR_NAMES and not n.startswith(("build-", ".")) and (d / n).resolve() not in avoid]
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


def _is_deployment_dir(path: Path) -> bool:
    """Heuristic: a deployment has a Top/ dir holding a topology definition."""
    top = path / "Top"
    if not top.is_dir():
        return False
    for f in top.glob("*.fpp"):
        try:
            if "topology" in f.read_text(errors="ignore"):
                return True
        except OSError:
            pass
    return False


def _walk_fpp(root: Path, skip: set[Path], deployment: Path, excludes: list[str]) -> list[Path]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        keep = []
        for name in dirnames:
            sub = (d / name).resolve()
            if name in SKIP_DIR_NAMES or name.startswith("build-") or name.startswith("."):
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
            if f.endswith(".fpp"):
                p = (d / f).resolve()
                if any(fnmatch.fnmatch(str(p), pat) for pat in excludes):
                    continue
                out.append(p)
    return out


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

    # Config: project config dir overrides same-named files from default/config and from
    # framework/library trees (e.g. Svc/Subtopologies/CdhCore/CdhCoreConfig/CdhCoreConfig.fpp).
    default_cfg = layout.default_config_dir
    if layout.config_dir and layout.config_dir.is_dir() and default_cfg and layout.config_dir != default_cfg:
        cfg = layout.config_dir.resolve()
        override = {p.name for p in cfg.rglob("*.fpp")}
        upstream = [r.resolve() for r in ([layout.fprime_root] if layout.fprime_root else []) + list(layout.library_dirs)]
        files = [f for f in files
                 if not (f.name in override and f.parent != cfg and any(u in f.parents for u in upstream))]
        for p in sorted(layout.config_dir.rglob("*.fpp")):
            if p.resolve() not in seen:
                files.append(p.resolve())
    for e in extra:
        p = Path(e).resolve()
        if p not in seen:
            files.append(p)
    return files


def collect_cpp_files(layout: ProjectLayout) -> list[Path]:
    """C++ sources of the deployment (for DividerSet, configure() calls, ...)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(layout.deployment_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith("build-") and not d.startswith(".")]
        for f in filenames:
            if f.endswith((".cpp", ".hpp", ".cc", ".h")):
                out.append(Path(dirpath) / f)
    return out
