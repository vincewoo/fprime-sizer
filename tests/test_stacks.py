from fprime_sizer.analysis import analyze, memory_summary
from fprime_sizer.hints import Options, load_hints
from fprime_sizer.model import Deployment, Instance


def _dep(*stacks, toolchain=None) -> Deployment:
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None, toolchain=toolchain)
    for i, s in enumerate(stacks):
        d.instances[f"a{i}"] = Instance(f"a{i}", "App.Worker", "active", "App", stack_size=s, priority=10)
    return d


def _found(result, rule):
    return [f for f in result.findings if f.rule == rule]


def test_missing_stack_size_uses_os_default():
    r = analyze(_dep(None, 64 * 1024))
    assert [f.target for f in _found(r, "S001")] == ["a0"]
    assert {t["name"]: t["stack_default"] for t in r.tasks} == {"a0": True, "a1": False}
    assert memory_summary(r)["by_category"]["stacks"] == 64 * 1024  # the default stack is not counted


def test_driver_thread_without_stack_argument_uses_os_default():
    d = _dep()
    d.instances["drv"] = Instance("drv", "Drv.TcpClient", "passive", "App")
    d.instances["drv"].settings["thread"] = {"priority": 5, "cpu": None, "stack": None, "stack_default": True, "stack_expr": None}
    assert [f.target for f in _found(analyze(d), "S001")] == ["drv"]
    d.instances["drv"].settings["thread"].update(stack=32 * 1024, stack_default=False)
    r = analyze(d)
    assert not _found(r, "S001")
    assert [t["stack_size"] for t in r.tasks] == [32 * 1024]
    assert memory_summary(r)["by_category"]["stacks"] == 32 * 1024


def test_posix_page_rounding_and_minimum():
    r = analyze(_dep(10000, 64 * 1024 + 100))
    assert {f.target for f in _found(r, "S002")} == {"a0", "a1"}
    s002 = next(f for f in _found(r, "S002") if f.target == "a1")
    assert s002.suggested == 64 * 1024 + 4096
    assert [f.target for f in _found(r, "S003")] == ["a0"]


def test_posix_checks_off_for_vxworks_and_by_hint():
    assert not {f.rule for f in analyze(_dep(10000, toolchain="vxworks7")).findings} & {"S002", "S003"}
    assert not {f.rule for f in analyze(_dep(10000), Options(stack_page_size=0)).findings} & {"S002", "S003"}


def test_measured_stack_use():
    d = _dep(64 * 1024, 64 * 1024, 64 * 1024, 64 * 1024)
    opts = Options(stack_used={"a0": 70000, "a1": 60 * 1024, "a2": 6 * 1024, "a3": 30 * 1024})
    r = analyze(d, opts)
    assert [(f.target, f.severity, f.evidence) for f in _found(r, "S004")] == [("a0", "error", "measured")]
    assert [f.target for f in _found(r, "S005")] == ["a1"]
    s006 = _found(r, "S006")
    assert [f.target for f in s006] == ["a2"] and s006[0].suggested == 12 * 1024
    status = {t["name"]: t["stack_status"] for t in r.tasks}
    assert status == {"a0": "low", "a1": "risk", "a2": "high", "a3": "ok"}
    assert not _found(r, "S007")
    mem = memory_summary(r)
    # suggested sizes: a0 140000 -> 143360 (35 pages), a1 120 KiB, a2 12 KiB, a3 unchanged
    assert mem["at_suggested"] - mem["total"] == (143360 - 65536) + (122880 - 65536) + (12288 - 65536)


def test_unmeasured_stacks_are_one_info_finding_with_a_hint():
    r = analyze(_dep(*[64 * 1024] * 5))
    s007 = _found(r, "S007")
    assert len(s007) == 1 and s007[0].severity == "info"
    assert '"a0" = 0' in s007[0].hint and "[stack_used]" in s007[0].hint
    assert not _found(analyze(_dep(64 * 1024)), "S007")  # small totals are not worth it


def test_stack_hints_file(tmp_path):
    f = tmp_path / "h.toml"
    f.write_text('stack_margin = 1.5\nstack_page_size = 16384\n[stack_used]\n"a0" = "12K"\n"a1" = 4096\n')
    opts = load_hints(str(f))
    assert opts.stack_used == {"a0": 12288, "a1": 4096} and opts.stack_margin == 1.5 and opts.stack_page_size == 16384


def test_stack_used_for_unknown_thread_is_a_note():
    d = _dep(64 * 1024)
    analyze(d, Options(stack_used={"nope": 100}))
    assert any("nope" in n for n in d.notes)
