import json
import shutil
import subprocess

import pytest

from fprime_sizer import provenance
from fprime_sizer.cli import main
from conftest import MINI

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def _repo(path, files):
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return path


def test_commit_tag_and_only_read_files_count_as_modified(tmp_path):
    repo = _repo(tmp_path / "proj", {"a.fpp": "1", "b.fpp": "2", "notes.txt": "x"})
    _git(repo, "tag", "v1")
    (repo / "a.fpp").write_text("changed")
    (repo / "notes.txt").write_text("changed, but never read")
    (repo / "new.fpp").write_text("untracked input")
    info = provenance.collect([repo / "a.fpp", repo / "b.fpp", repo / "new.fpp"])
    [r] = info["repos"]
    assert r["tag"] == "v1" and r["files"] == 3 and len(r["commit"]) == 12
    assert r["modified"] == ["a.fpp", "new.fpp"] and info["modified_inputs"] == 2


def test_nested_repository_is_reported_separately(tmp_path):
    outer = _repo(tmp_path / "outer", {"top.fpp": "1"})
    inner = _repo(outer / "lib" / "inner", {"x/comp.fpp": "1"})
    info = provenance.collect([outer / "top.fpp", inner / "x" / "comp.fpp"])
    assert sorted(r["path"] for r in info["repos"]) == sorted([str(outer.resolve()), str(inner.resolve())])


def test_files_outside_git_are_ignored(tmp_path):
    (tmp_path / "loose.fpp").write_text("1")
    assert provenance.collect([tmp_path / "loose.fpp"]) == {"repos": [], "modified_inputs": 0}


def test_report_records_the_source_and_flags_edited_inputs(tmp_path):
    proj = tmp_path / "mini"
    shutil.copytree(MINI, proj)
    _git(proj, "init", "-q")
    _git(proj, "add", "-A")
    _git(proj, "-c", "user.name=t", "commit", "-q", "-m", "init")
    _git(proj, "tag", "rel-1")
    dep = proj / "project" / "Deploy"
    out = tmp_path / "r.json"
    assert main(["analyze", str(dep), "--fail-on", "never", "-q", "--json", str(out)]) == 0
    build = json.loads(out.read_text())["build"]
    assert build["tag"] == "rel-1" and build["modified_inputs"] == 0
    cfg = proj / "project" / "config" / "MiniCfg.hpp"
    cfg.write_text(cfg.read_text() + "\n// local tweak\n")
    assert main(["analyze", str(dep), "--fail-on", "never", "-q", "--json", str(out)]) == 0
    build = json.loads(out.read_text())["build"]
    assert build["modified_inputs"] == 1 and build["repos"][0]["modified"] == ["project/config/MiniCfg.hpp"]
    assert main(["analyze", str(dep), "--fail-on", "never", "-q", "--no-provenance", "--json", str(out)]) == 0
    assert json.loads(out.read_text())["build"]["repos"] == []
