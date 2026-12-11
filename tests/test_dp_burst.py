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


def _chain(n_containers: int, via_accumulator: bool, cat_queue: int = 10) -> Deployment:
    d = _deployment(n_containers, acc_queue=50)
    d.instances["writer"] = Instance(
        "writer", "Svc.DpWriter", "active", "App", queue_size=50, msg_size=64,
        async_ports=[AsyncPort("bufferSendIn", "general", "Fw.BufferSend", 1, "assert")])
    d.instances["cat"] = Instance(
        "cat", "Svc.DpCatalog", "active", "App", queue_size=cat_queue, msg_size=64,
        async_ports=[AsyncPort("addToCat", "general", "Svc.DpWritten", 1, "assert")])
    if via_accumulator:
        d.connections.append(_conn("acc", "bufferSendOutDrain", "writer", "bufferSendIn", "Fw.BufferSend"))
    else:
        d.connections = [d.connections[0], _conn("dpMgr", "productSendOut", "writer", "bufferSendIn", "Fw.BufferSend")]
    d.connections.append(_conn("writer", "dpWrittenOut", "cat", "addToCat", "Svc.DpWritten"))
    return d


def _bursts(result, name):
    return {m["port"]: m["burst"] for m in result.queue_models[name]}


def test_writer_fed_by_dp_manager_receives_every_container_at_once():
    r = analyze(_chain(6, via_accumulator=False))
    assert _bursts(r, "writer")["bufferSendIn"] == 6


def test_accumulator_hands_the_writer_one_buffer_at_a_time():
    r = analyze(_chain(11, via_accumulator=True))
    assert _bursts(r, "writer")["bufferSendIn"] == 1


def test_catalog_receives_one_dp_written_per_container():
    r = analyze(_chain(11, via_accumulator=True))
    assert _bursts(r, "cat")["addToCat"] == 11
    assert "cat" in _q001(r)
    assert "cat" not in _q001(analyze(_chain(11, via_accumulator=True, cat_queue=20)))
