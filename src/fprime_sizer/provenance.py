"""Where the analyzed sources came from: git commit, tag and uncommitted edits of each repository read.

Only files the analysis actually read count as "modified", so unrelated local changes (build trees, editor
settings) are not reported. Everything degrades to nothing when git or a repository is unavailable.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Iterable, Optional


def _git(repo: Path, *args: str, strip: bool = True) -> Optional[str]:
    try:
        out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() if strip else out.stdout


def _repo_root(path: Path) -> Optional[Path]:
    root = _git(path if path.is_dir() else path.parent, "rev-parse", "--show-toplevel")
    return Path(root).resolve() if root else None


def _modified(root: Path) -> set[Path]:
    """Files with staged, unstaged or untracked changes in ``root`` (not descending into submodules)."""
    # Not stripped: each entry starts with a two-letter status that can begin with a space (" M file").
    out = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=all", strip=False)
    if not out:
        return set()
    files, entries = set(), out.split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        status, rel = e[:2], e[3:]
        if status[0] in "RC":  # rename/copy: the original path follows
            i += 1
        files.add((root / rel).resolve())
    return files


def collect(files: Iterable[Path]) -> dict[str, Any]:
    """Per-repository commit, tag, branch and modified inputs for the given input files."""
    by_root: dict[Path, list[Path]] = {}
    roots: list[Path] = []  # known repository roots, deepest first, so a submodule wins over its parent
    no_repo: set[Path] = set()
    for f in files:
        f = Path(f).resolve()
        parent = f.parent
        root = next((r for r in roots if r == parent or r in parent.parents), None)
        if root is not None and root != parent:
            # A nested repository (submodule) between root and parent would be missed: ask git when one could exist.
            if any((d / ".git").exists() for d in parent.parents if d != root and root in d.parents) or (parent / ".git").exists():
                root = None
        if root is None and parent not in no_repo:
            root = _repo_root(parent)
            if root is None:
                no_repo.add(parent)
            elif root not in roots:
                roots.append(root)
                roots.sort(key=lambda p: -len(p.parts))
        if root is not None:
            by_root.setdefault(root, []).append(f)
    repos = []
    for root, used in sorted(by_root.items(), key=lambda kv: -len(kv[1])):
        commit = _git(root, "rev-parse", "HEAD")
        if commit is None:
            continue
        used_set = set(used)
        modified = sorted(str(p.relative_to(root)) for p in _modified(root) if p in used_set)
        repos.append({
            "path": str(root),
            "commit": commit[:12],
            "tag": _git(root, "describe", "--tags", "--exact-match", "HEAD"),
            # no --dirty: changes to files the analysis did not read are irrelevant; see "modified"
            "describe": _git(root, "describe", "--tags", "--always"),
            "branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD"),
            "files": len(used),
            "modified": modified,
        })
    return {"repos": repos, "modified_inputs": sum(len(r["modified"]) for r in repos)}
