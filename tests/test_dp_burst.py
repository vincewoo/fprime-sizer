from fprime_sizer.analysis import analyze
from fprime_sizer.model import AsyncPort, Connection, Deployment, Instance


def _conn(src, sport, dst, dport, ptype, dkind="async"):
    return Connection(src, sport, None, dst, dport, None, ptype, dkind, "assert", "", False, False)


def _deployment(n_containers: int, acc_queue: int = 10) -> Deployment:
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.instances["producer"] = Instance("producer", "App.Producer", "active", "App", queue_size=10, n_containers=n_containers)
    d.instances["dpMgr"] = Instance(
        "dpMgr", "Svc.DpManager", "active", "App", queue_size=acc_queue, msg_size=64,
        async_ports=[AsyncPort("productSendIn", "general", "Fw.DpSend", 1, "assert")])
    d.instances["acc"] = Instance(
        "acc", "Svc.BufferAccumulator", "active", "App", queue_size=acc_queue, msg_size=64,
        async_ports=[AsyncPort("bufferSendInFill", "general", "Fw.BufferSend", 1, "assert")])
    d.connections = [
        _conn("producer", "productSendOut", "dpMgr", "productSendIn", "Fw.DpSend"),
        _conn("dpMgr", "productSendOut", "acc", "bufferSendInFill", "Fw.BufferSend"),
    ]
    return d


def _q001(result):
    return {f.target: f for f in result.findings if f.rule == "Q001"}


def test_producer_with_many_containers_overflows_small_queue():
    got = _q001(analyze(_deployment(n_containers=11)))
    assert set(got) == {"dpMgr", "acc"}
    assert all(f.severity == "error" for f in got.values())
    assert "11" in got["acc"].rationale


def test_queue_sized_for_container_count_is_ok():
    assert not _q001(analyze(_deployment(n_containers=11, acc_queue=20)))


def test_few_containers_fit_default_queue():
    assert not _q001(analyze(_deployment(n_containers=3)))
