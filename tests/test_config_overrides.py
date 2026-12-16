"""Config values come from the file the F´ build uses (register_fprime_config / CONFIGURATION_OVERRIDES)."""

from conftest import FIXTURES

from fprime_sizer import config_registry
from fprime_sizer.project import collect_fpp_files, discover

PROJ = FIXTURES / "overrides" / "proj"


def _dep():
    from fprime_sizer.fpp_loader import load

    return load(discover(PROJ / "Dep"))


def test_registry_winners_follow_build_order():
    reg = discover(PROJ / "Dep").config_registry()
    # framework default -> project config -> deployment config: the last registration wins
    chain = [str(r.path.relative_to(FIXTURES / "overrides")) for r in reg.files["CommandDispatcherImplCfg.hpp"].chain]
    assert chain == ["fw/default/config/CommandDispatcherImplCfg.hpp", "proj/config/CommandDispatcherImplCfg.hpp",
                     "proj/Dep/DepConfig/CommandDispatcherImplCfg.hpp"]
    # another deployment's override does not apply
    assert not any("Other" in str(r.path) for cf in reg.files.values() for r in cf.chain)
    assert any(p.name == "PrmDbImplCfg.hpp" and "proj" in str(p) for p in reg.unregistered)


def test_fpp_config_overrides_replace_whole_files():
    files = {str(f.relative_to(FIXTURES / "overrides")) for f in collect_fpp_files(discover(PROJ / "Dep"))}
    assert "proj/config/AcConstants.fpp" in files and "fw/default/config/AcConstants.fpp" not in files
    assert "proj/Dep/DepConfig/SubConfig.fpp" in files and "fw/Svc/Sub/SubConfig/SubConfig.fpp" not in files


def test_values_and_sources_match_the_build():
    d = _dep()
    assert d.constants["FW_COM_BUFFER_MAX_SIZE"] == 1024
    src = d.config_sources["FW_COM_BUFFER_MAX_SIZE"]
    assert (src["kind"], src["display"], src["line"]) == ("fpp", "config/AcConstants.fpp", 1)
    assert [(o["display"], o["value"]) for o in src["overrides"]] == [("fprime/default/config/AcConstants.fpp", 512)]

    assert d.config["CMD_DISPATCHER_DISPATCH_TABLE_SIZE"] == 80
    src = d.config_sources["CMD_DISPATCHER_DISPATCH_TABLE_SIZE"]
    assert (src["display"], src["line"]) == ("Dep/DepConfig/CommandDispatcherImplCfg.hpp", 2)
    assert [o["value"] for o in src["overrides"]] == [120, 150]

    # an unregistered header in the config dir is ignored, as the build ignores it
    assert d.config["PRMDB_NUM_DB_ENTRIES"] == 25
    assert d.config_sources["PRMDB_NUM_DB_ENTRIES"]["display"] == "fprime/default/config/PrmDbImplCfg.hpp"
    # an override replaces the whole default file: keys it leaves out are not merged back in
    assert "TLMCHAN_MAX_ENTRIES_PER_RUN" not in d.config
    assert any("does not define TLMCHAN_MAX_ENTRIES_PER_RUN" in n for n in d.notes)
    assert any("PrmDbImplCfg.hpp defines PRMDB_NUM_DB_ENTRIES but no register_fprime_config" in n for n in d.notes)


def test_findings_point_at_the_definition():
    from fprime_sizer.analysis import _Analyzer
    from fprime_sizer.hints import Options

    a = _Analyzer(_dep(), Options(), None)
    a.find("T001", "error", "table", "CMD_DISPATCHER_DISPATCH_TABLE_SIZE", "x", "CMD_DISPATCHER_DISPATCH_TABLE_SIZE = 80")
    ref = a.r.findings[-1].config_refs[0]
    assert ref["key"] == "CMD_DISPATCHER_DISPATCH_TABLE_SIZE" and ref["value"] == 80
    assert ref["display"].endswith("DepConfig/CommandDispatcherImplCfg.hpp")


def test_parse_registrations_handles_relative_and_list_dir_paths(tmp_path):
    (tmp_path / "CMakeLists.txt").write_text(
        '# register_fprime_config(Ignored HEADERS Nope.hpp)\n'
        'register_fprime_config(Cfg\n  HEADERS "${CMAKE_CURRENT_LIST_DIR}/A.hpp" B.hpp\n'
        '  CONFIGURATION_OVERRIDES C.fpp\n  DEPENDS Fw_Types\n  INTERFACE)\n')
    regs = {(p.name, o) for p, o in config_registry.parse_registrations(tmp_path / "CMakeLists.txt")}
    assert regs == {("A.hpp", False), ("B.hpp", False), ("C.fpp", True)}


def test_subtopology_instance_sizes_point_at_the_overriding_config():
    d = _dep()
    w = d.instances["Sub.worker"]
    assert w.queue_size == 42  # Dep/DepConfig/SubConfig.fpp overrides the subtopology's own SubConfig.fpp (10)
    q = w.size_sources["queue_size"]
    assert (q["key"], q["display"], q["line"]) == ("SubConfig.QueueDepth", "Dep/DepConfig/SubConfig.fpp", 2)
    assert [(o["display"], o["value"]) for o in q["overrides"]] == [("fprime/Svc/Sub/SubConfig/SubConfig.fpp", 10)]
    # a literal is located at the instance definition
    assert w.size_sources["stack_size"]["key"] is None
    assert w.size_sources["stack_size"]["display"] == "fprime/Svc/Sub/Sub.fpp"
    # the subtopology's config constant is listed with the other configuration values
    assert d.constants["SubConfig.QueueDepth"] == 42
    assert d.config_sources["SubConfig.QueueDepth"]["display"] == "Dep/DepConfig/SubConfig.fpp"


def test_config_modules_are_listed_in_processing_order():
    mods = _dep().config_modules
    assert [m["tier"] for m in mods] == sorted((m["tier"] for m in mods), key=["platform", "framework", "library", "project"].index)
    assert mods[-1]["dir"] == "Dep/DepConfig"  # closest to the deployment: processed last, wins
    sub = next(m for m in mods if m["dir"] == "fprime/Svc/Sub/SubConfig")
    assert sub["files"] == [{"name": "SubConfig.fpp", "display": "fprime/Svc/Sub/SubConfig/SubConfig.fpp", "override": False,
                             "used": False, "replaced_by": "Dep/DepConfig/SubConfig.fpp"}]


def test_constant_lookup_follows_modules(tmp_path):
    from fprime_sizer.fpp_loader import _Loader

    f = tmp_path / "C.fpp"
    f.write_text("module C {\n  module QueueSizes {\n    constant a = 10 # q\n  }\n  module StackSizes {\n    constant a = 64 * 1024\n  }\n"
                 "  enum E { X = 1 }\n}\nconstant TOP = 3 @< top\n")
    defs = _Loader.constant_defs(object.__new__(_Loader), f)
    assert defs == {"C.QueueSizes.a": ("10", 3), "C.StackSizes.a": ("64 * 1024", 6), "TOP": ("3", 10)}


def test_registrations_through_cmake_variables_and_globs(tmp_path):
    (tmp_path / "hdr").mkdir()
    for n in ("A.hpp", "B.hpp"):
        (tmp_path / "hdr" / n).write_text("")
    (tmp_path / "C.fpp").write_text("")
    (tmp_path / "CMakeLists.txt").write_text(
        'set(OVR "${CMAKE_CURRENT_LIST_DIR}/C.fpp")\n'
        'file(GLOB HDRS CONFIGURE_DEPENDS "${CMAKE_CURRENT_LIST_DIR}/hdr/*.hpp")\n'
        'LIST(APPEND OVR extra/D.hpp)\n'
        'register_fprime_config(Cfg CONFIGURATION_OVERRIDES ${OVR} HEADERS ${HDRS} "${UNKNOWN}/x.hpp" INTERFACE)\n')
    regs = {(p.relative_to(tmp_path).as_posix(), o) for p, o in config_registry.parse_registrations(tmp_path / "CMakeLists.txt")}
    assert regs == {("C.fpp", True), ("extra/D.hpp", True), ("hdr/A.hpp", False), ("hdr/B.hpp", False)}


def test_deployment_outside_the_project_root_is_searched(tmp_path):
    import shutil

    root = tmp_path / "o"
    shutil.copytree(FIXTURES / "overrides", root)
    outside = tmp_path / "elsewhere" / "Dep"
    shutil.move(str(root / "proj" / "Dep"), str(outside))
    lay = discover(outside, project_root=root / "proj", fprime_root=root / "fw")
    reg = lay.config_registry()
    assert reg.winner("CommandDispatcherImplCfg.hpp") == (outside / "DepConfig" / "CommandDispatcherImplCfg.hpp").resolve()


def test_findings_only_reference_the_setting_they_size():
    """A queue finding names the instance (whose name also ends its stack/priority constants): only the queue size."""
    from fprime_sizer.analysis import _Analyzer
    from fprime_sizer.hints import Options

    a = _Analyzer(_dep(), Options(), None)
    a.find("Q002", "info", "queue", "Sub.worker", "Queue much larger than needed",
           "Sub.worker queue holds 42 messages; worker needs 2.")
    assert [r["key"] for r in a.r.findings[-1].config_refs] == ["SubConfig.QueueDepth"]
    # a rule without a mapped setting gets only constants named in full
    a.find("C004", "info", "comqueue", "Sub.worker", "x", "QueueDepth entry for worker")
    assert a.r.findings[-1].config_refs == []
