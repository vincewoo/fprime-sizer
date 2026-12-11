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


def test_template_files_are_never_collected():
    files = collect_fpp_files(discover(DEP))
    assert not any("{{" in str(f) for f in files)
    assert load(discover(DEP)).instances


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_deployment_declared_in_a_single_fpp_is_detected(tmp_path):
    _write(tmp_path, "Deployments/A/A.fpp", "module A {\n  deployment topology A {\n  }\n  system A: A\n}\n")
    _write(tmp_path, "Components/C/C.fpp", "module C { passive component X { } }\n")
    from fprime_sizer.project import _is_deployment_dir

    assert _is_deployment_dir(tmp_path / "Deployments" / "A")
    assert not _is_deployment_dir(tmp_path / "Components" / "C")


def test_ambiguous_repo_root_asks_for_a_deployment(tmp_path):
    _write(tmp_path, "settings.ini", "[fprime]\nproject_root: .\n")
    _write(tmp_path, "Deployments/A/A.fpp", "module A {\n  deployment topology A {\n  }\n}\n")
    _write(tmp_path, "Deployments/B/B.fpp", "module B {\n  deployment topology B {\n  }\n}\n")
    with pytest.raises(ValueError, match="2 deployments.*Deployments/A.*Deployments/B"):
        discover(tmp_path)
    assert discover(tmp_path / "Deployments" / "A").deployment_dir == tmp_path / "Deployments" / "A"


def test_single_deployment_under_root_is_selected(tmp_path):
    _write(tmp_path, "settings.ini", "[fprime]\nproject_root: .\n")
    _write(tmp_path, "Deployments/A/A.fpp", "module A {\n  deployment topology A {\n  }\n}\n")
    assert discover(tmp_path).deployment_dir == tmp_path / "Deployments" / "A"


def test_included_fpp_fragments_are_not_standalone_inputs(tmp_path):
    _write(tmp_path, "settings.ini", "[fprime]\nproject_root: .\n")
    _write(tmp_path, "D/D/topology.fpp",
           'module A {\n  deployment topology A {\n  }\n  include "./link.fpp"\n}\n')
    _write(tmp_path, "D/D/link.fpp", "instance x: M.C base id 0x10\n")
    files = collect_fpp_files(discover(tmp_path / "D" / "D"))
    assert [f.name for f in files] == ["topology.fpp"]


def test_cmake_declared_overrides_replace_library_files(tmp_path):
    _write(tmp_path, "settings.ini", "[fprime]\nproject_root: .\nlibrary_locations: ./lib/samd\n")
    _write(tmp_path, "lib/samd/default/cfg/Pkt.fpp", "module L { constant n = 1 }\n")
    _write(tmp_path, "lib/samd/default/cfg/Other.fpp", "module L { constant m = 1 }\n")
    _write(tmp_path, "lib/samd/default/cfg/CMakeLists.txt",
           'register_fprime_config(\n  lib-cfg\n  AUTOCODER_INPUTS\n    "${CMAKE_CURRENT_LIST_DIR}/Pkt.fpp"\n  INTERFACE\n)\n')
    _write(tmp_path, "D/proj-cfg/Pkt.fpp", "module L { constant n = 2 }\n")
    _write(tmp_path, "D/proj-cfg/CMakeLists.txt",
           'register_fprime_config(\n  proj-cfg\n  CONFIGURATION_OVERRIDES\n    "${CMAKE_CURRENT_LIST_DIR}/Pkt.fpp"\n  INTERFACE\n)\n')
    _write(tmp_path, "D/D/topology.fpp", "module A {\n  deployment topology A {\n  }\n}\n")
    files = collect_fpp_files(discover(tmp_path / "D" / "D"))
    rel = sorted(f.relative_to(tmp_path).as_posix() for f in files)
    assert "D/proj-cfg/Pkt.fpp" in rel and "lib/samd/default/cfg/Pkt.fpp" not in rel
    assert "lib/samd/default/cfg/Other.fpp" in rel


def test_virtualenv_templates_are_not_deployments(tmp_path):
    _write(tmp_path, "settings.ini", "[fprime]\nproject_root: .\n")
    _write(tmp_path, "App/Top/topology.fpp", "module App {\n  topology App {\n  }\n}\n")
    tpl = "lib/python3.12/site-packages/fprime/cookiecutter_templates/dep/{{cookiecutter.deployment_name}}/Top/topology.fpp"
    _write(tmp_path, "proj-venv/pyvenv.cfg", "home = /usr/bin\n")
    _write(tmp_path, "proj-venv/" + tpl, "module X {\n  topology X {\n  }\n}\n")
    _write(tmp_path, "venv2/lib/python3.11/site-packages/pkg/Dep/Top/topology.fpp", "module Y {\n  topology Y {\n  }\n}\n")
    assert discover(tmp_path).deployment_dir == (tmp_path / "App").resolve()


@pytest.mark.parametrize("installed, ok", [
    ("4.0.1", True), ("4.0.2", True), ("4.1.0rc1", True), ("4.0.1.post2", True), ("10.0", True), ("5", True),
    ("3.4.0", False), ("4.0.0", False), ("4", False), (None, True),
])
def test_old_fpp_python_is_rejected_with_a_clear_message(installed, ok):
    from fprime_sizer.fpp_loader import FppError, _check_fpp_version

    if ok:
        _check_fpp_version(installed)
    else:
        with pytest.raises(FppError, match=r"needs 4\.0\.1 or newer"):
            _check_fpp_version(installed)
