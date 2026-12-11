from pathlib import Path

import pytest

from conftest import FIXTURES

fpp = pytest.importorskip("fpp")

from fprime_sizer import prune
from fprime_sizer.fpp_loader import FppError, load
from fprime_sizer.project import collect_fpp_files, discover

DEP = FIXTURES / "prune" / "proj" / "Dep"


def _names(paths):
    return sorted(p.name for p in paths)


def test_prune_keeps_reachable_and_drops_unused():
    layout = discover(DEP)
    files = collect_fpp_files(layout)
    res = prune.prune(files, prune.default_roots(layout, files))
    kept = {p.relative_to(FIXTURES / "prune").as_posix() for p in res.kept}
    assert "lib/Used/Comp/Comp.fpp" in kept
    assert "lib/Used/Types/Types.fpp" in kept  # constant referenced by the used component
    assert "fw/Svc/Timer.fpp" in kept
    assert _names(res.dropped) == ["Clash.fpp", "Comp.fpp"]


def test_load_succeeds_only_with_pruning():
    layout = discover(DEP)
    dep = load(layout)
    assert "Lib.worker" in dep.instances
    assert any("Skipped 2" in n for n in dep.notes)
    with pytest.raises(FppError):
        load(layout, prune_unused=False)


def test_unparseable_files_are_kept(tmp_path):
    good = tmp_path / "good.fpp"
    good.write_text("module A { constant x = 1 }\n")
    bad = tmp_path / "bad.fpp"
    bad.write_text("module B { constant = }\n")
    res = prune.prune([good, bad], roots=[good])
    assert bad in res.kept
