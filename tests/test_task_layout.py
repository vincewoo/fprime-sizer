from fprime_sizer.analysis import analyze
from fprime_sizer.hints import Options
from fprime_sizer.model import Deployment, Instance, RateGroup


def _dep(toolchain=None):
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.toolchain = toolchain
    d.base_rate_hz = 64.0
    return d


def _rg(d, name, divider, prio, cpu):
    d.instances[name] = Instance(name, "Svc.ActiveRateGroup", "active", "App", queue_size=2, priority=prio, cpu=cpu)
    d.rate_groups.append(RateGroup(name, "Svc.ActiveRateGroup", "drv", divider - 1, divider, None, prio))


def _task(d, name, prio, cpu):
    d.instances[name] = Instance(name, "App.Task", "active", "App", queue_size=2, priority=prio, cpu=cpu)


def _found(d, opts=None):
    return {(f.rule, f.severity, f.target) for f in analyze(d, opts or Options(base_rate_hz=64.0)).findings}


def test_higher_priority_thread_on_the_rate_group_core_warns():
    d = _dep()
    _rg(d, "rg", 1, 40, 2)
    _task(d, "busy", 50, 2)
    assert ("R004", "warning", "rg") in _found(d)


def test_threads_on_other_cores_or_below_the_rate_group_are_fine():
    d = _dep()
    _rg(d, "rg", 1, 40, 2)
    _task(d, "elsewhere", 50, 3)
    _task(d, "below", 30, 2)
    assert not {r for r, _, _ in _found(d)} & {"R004"}


def test_vxworks_compares_priorities_the_other_way():
    d = _dep("vxworks")
    _rg(d, "rg", 1, 10, 2)
    _task(d, "below", 20, 2)
    _task(d, "above", 5, 2)
    msg = next(f.message for f in analyze(d, Options(base_rate_hz=64.0)).findings if f.rule == "R004")
    assert "above" in msg and "below" not in msg


def test_thread_without_affinity_can_run_on_any_core():
    d = _dep()
    _rg(d, "rg", 1, 40, 2)
    _task(d, "floating", 60, None)
    assert ("R004", "warning", "rg") in _found(d)


def test_driver_thread_from_start_call_is_included():
    d = _dep()
    _rg(d, "rg", 1, 40, 2)
    d.instances["uart"] = Instance("uart", "Drv.PosixUartDriver", "passive", "App",
                                   settings={"thread": {"priority": 80, "cpu": 2}})
    assert ("R004", "warning", "rg") in _found(d)


def test_rate_groups_of_different_rates_sharing_a_priority_warn_once():
    d = _dep()
    _rg(d, "fast", 1, 43, 3)
    _rg(d, "slow", 2, 43, 3)
    got = _found(d)
    assert ("R001", "warning", "fast") in got
    assert not {r for r, _, _ in got} & {"R004"}


def test_task_table_lists_every_thread_highest_priority_first():
    d = _dep()
    _rg(d, "rg", 1, 40, 2)
    _task(d, "busy", 50, 2)
    _task(d, "mystery", None, None)
    d.instances["uart"] = Instance("uart", "Drv.PosixUartDriver", "passive", "App",
                                   settings={"thread": {"priority": 80, "cpu": None}})
    d.instances["lib"] = Instance("lib", "App.Lib", "passive", "App")
    d.rate_groups[0].members.append(("busy", "schedIn"))
    r = analyze(d, Options(base_rate_hz=64.0))
    assert [t["name"] for t in r.tasks] == ["uart", "busy", "rg", "mystery"]
    by = {t["name"]: t for t in r.tasks}
    assert by["uart"]["kind"] == "driver thread"
    assert by["rg"]["is_rate_group"] and by["rg"]["rate_hz"] == 64.0
    assert by["busy"]["driven_by"] == ["rg"]


def test_task_table_follows_vxworks_priority_order():
    d = _dep("vxworks")
    _task(d, "low", 200, None)
    _task(d, "high", 5, None)
    r = analyze(d, Options(base_rate_hz=64.0))
    assert [t["name"] for t in r.tasks] == ["high", "low"] and r.lower_priority_is_higher
