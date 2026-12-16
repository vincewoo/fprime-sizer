"""--build-dir: configuration and FPP inputs read as built, and disagreements with the source tree reported."""

import shutil
from pathlib import Path

import pytest
from conftest import FIXTURES

from fprime_sizer import build_dir
from fprime_sizer.project import discover


@pytest.fixture()
def project(tmp_path):
    """The overrides fixture plus a fake build directory laid out like `fprime-util generate` leaves it."""
    root = tmp_path / "overrides"
    shutil.copytree(FIXTURES / "overrides", root)
    fw, proj = root / "fw", root / "proj"
    b = proj / "build-fprime-automatic-native"
    (b / "F-Prime" / "default" / "config").mkdir(parents=True)
    (b / "F-Prime" / "Svc" / "Sub" / "SubConfig").mkdir(parents=True)
    (b / "Dep" / "Top").mkdir(parents=True)
    (b / "CMakeCache.txt").write_text(
        f"FPRIME_FRAMEWORK_PATH:PATH={fw}\nFPRIME_PROJECT_ROOT:PATH={proj}\nFPRIME_LIBRARY_LOCATIONS:STRING=\n"
        "FPRIME_TOOLCHAIN_NAME:INTERNAL=native\nFPRIME_PLATFORM:INTERNAL=Linux\n")
    cfg = b / "F-Prime" / "default" / "config"
    # what CMake copies: the winning registration of each name
    shutil.copy(proj / "config" / "AcConstants.fpp", cfg / "AcConstants.fpp")
    shutil.copy(proj / "config" / "TlmChanImplCfg.hpp", cfg / "TlmChanImplCfg.hpp")
    shutil.copy(proj / "Dep" / "DepConfig" / "CommandDispatcherImplCfg.hpp", cfg / "CommandDispatcherImplCfg.hpp")
    shutil.copy(fw / "default" / "config" / "PrmDbImplCfg.hpp", cfg / "PrmDbImplCfg.hpp")
    shutil.copy(proj / "Dep" / "DepConfig" / "SubConfig.fpp", b / "F-Prime" / "Svc" / "Sub" / "SubConfig" / "SubConfig.fpp")
    (b / "Dep" / "Top" / "fpp-source-list").write_text(str(proj / "Dep" / "Top" / "topology.fpp"))
    (b / "Dep" / "Top" / "fpp-import-list").write_text(
        f"{cfg / 'AcConstants.fpp'};{b / 'F-Prime' / 'Svc' / 'Sub' / 'SubConfig' / 'SubConfig.fpp'};{fw / 'Svc' / 'Sub' / 'Sub.fpp'}")
    return root


def _load(proj, **kw):
    from fprime_sizer.fpp_loader import load

    return load(discover(proj / "Dep", **kw))


def test_auto_detected_build_agrees_with_source_tree(project):
    proj = project / "proj"
    d = _load(proj, auto_build_dir=True)
    assert d.build_dir and d.build_dir.endswith("build-fprime-automatic-native")
    assert d.build_checks == []
    assert d.fpp_files == 4  # exactly the build's lists
    # configuration copies are reported as the source files they came from
    assert d.config_sources["FW_COM_BUFFER_MAX_SIZE"]["display"] == "config/AcConstants.fpp"
    assert d.config_sources["CMD_DISPATCHER_DISPATCH_TABLE_SIZE"]["display"] == "Dep/DepConfig/CommandDispatcherImplCfg.hpp"
    assert _load(proj).build_dir is None  # auto-detection is opt-in in the API (the CLI turns it on)


def test_build_resolving_overrides_differently_wins_and_is_reported(project):
    proj = project / "proj"
    cfg = proj / "build-fprime-automatic-native" / "F-Prime" / "default" / "config"
    shutil.copy(proj / "config" / "CommandDispatcherImplCfg.hpp", cfg / "CommandDispatcherImplCfg.hpp")
    d = _load(proj, build_dir=proj / "build-fprime-automatic-native")
    assert d.config["CMD_DISPATCHER_DISPATCH_TABLE_SIZE"] == 120
    assert d.config_sources["CMD_DISPATCHER_DISPATCH_TABLE_SIZE"]["display"] == "config/CommandDispatcherImplCfg.hpp"
    [c] = d.build_checks
    assert (c["kind"], c["used"], c["predicted"]) == ("resolution", "config/CommandDispatcherImplCfg.hpp",
                                                      "Dep/DepConfig/CommandDispatcherImplCfg.hpp")
    from fprime_sizer.analysis import analyze

    assert any(f.rule == "K001" and f.target == "CommandDispatcherImplCfg.hpp" for f in analyze(d).findings)


def test_stale_build_copy_is_used_and_flagged(project):
    proj = project / "proj"
    f = proj / "config" / "TlmChanImplCfg.hpp"
    f.write_text(f.read_text().replace("= 300", "= 64"))  # edited after the build was configured
    d = _load(proj, auto_build_dir=True)
    assert d.config["TLMCHAN_HASH_BUCKETS"] == 300  # what the last build compiled
    assert d.config_sources["TLMCHAN_HASH_BUCKETS"]["display"].startswith("build-fprime-automatic-native/")
    from fprime_sizer.analysis import analyze

    assert any(f.rule == "K002" and f.target == "TlmChanImplCfg.hpp" for f in analyze(d).findings)


def test_build_dir_must_be_configured(tmp_path):
    with pytest.raises(build_dir.BuildDirError):
        build_dir.load(tmp_path)


def test_auto_detection_ignores_a_build_for_another_project(project):
    proj = project / "proj"
    cache = proj / "build-fprime-automatic-native" / "CMakeCache.txt"
    cache.write_text(cache.read_text().replace(f"FPRIME_PROJECT_ROOT:PATH={proj}", "FPRIME_PROJECT_ROOT:PATH=/elsewhere"))
    lay = discover(proj / "Dep", auto_build_dir=True)
    assert lay.build is None and any("Ignoring build directory" in n for n in lay.notes)


def test_cli_flags(project, capsys):
    from fprime_sizer.cli import main

    proj = project / "proj"
    assert main(["analyze", str(proj / "Dep"), "--no-build-dir", "-q", "--fail-on", "never"]) == 0
    assert main(["analyze", str(proj / "Dep"), "--build-dir", str(Path(proj / "nope")), "-q"]) == 2
    assert main(["analyze", str(proj / "Dep"), "--build-dir", str(proj), "--no-build-dir", "-q"]) == 2
