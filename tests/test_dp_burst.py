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


def _pool_fed(pool_count, queue, full="assert", forwards=None, two_pools=False):
    from fprime_sizer.model import BufferBin, BufferPool

    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.instances["cam"] = Instance("cam", "App.Cam", "active", "App", queue_size=5)
    d.instances["consumer"] = Instance("consumer", "App.Consumer", "active", "App", queue_size=queue,
                                       async_ports=[AsyncPort("imageIn", "general", "Fw.BufferSend", 1, full)])
    d.instances["pool"] = Instance("pool", "Svc.BufferManager", "passive", "App")
    d.pools.append(BufferPool("pool", [BufferBin(1024, pool_count)], ["cam"], ["consumer"]))

    def conn(src, sp, si, dst, dp, ptype, kind, qf):
        return Connection(src, sp, si, dst, dp, None, ptype, kind, qf, "", False, True)

    d.connections = [conn("cam", "getBuffer", 0, "pool", "bufferGetCallee", "Fw.BufferGet", "guarded", None),
                     conn("cam", "send", 0, "consumer", "imageIn", "Fw.BufferSend", "async", full)]
    if two_pools:
        d.instances["other"] = Instance("other", "Svc.BufferManager", "passive", "App")
        d.instances["sink"] = Instance("sink", "App.Sink", "active", "App", queue_size=2,
                                       async_ports=[AsyncPort("in", "general", "Fw.BufferSend", 1, "assert")])
        d.pools.append(BufferPool("other", [BufferBin(1024, 100)], ["cam"], ["sink"]))
        d.connections += [conn("cam", "getBuffer", 1, "other", "bufferGetCallee", "Fw.BufferGet", "guarded", None),
                          conn("cam", "send", 1, "sink", "in", "Fw.BufferSend", "async", "assert")]
    return d


def _q005(d):
    return {f.target: f for f in analyze(d).findings if f.rule == "Q005"}


def test_queue_shallower_than_its_feeding_pool_warns():
    got = _q005(_pool_fed(pool_count=20, queue=10))
    assert got["consumer"].severity == "warning" and got["consumer"].suggested == 20


def test_queue_as_deep_as_the_pool_or_dropping_is_fine():
    assert not _q005(_pool_fed(pool_count=20, queue=20))
    assert not _q005(_pool_fed(pool_count=20, queue=10, full="drop"))


def test_allocator_with_several_pools_attributes_each_output_to_its_pool():
    got = _q005(_pool_fed(pool_count=20, queue=25, two_pools=True))
    assert set(got) == {"sink"}  # consumer gets 20 (fits 25); sink gets the other pool's 100
    assert "other (100)" in got["sink"].message


def _link(queue, full="assert", read=256, async_hop=False):
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.constants["FwSizeStoreType.SIZE"] = 4
    uart = Instance("uart", "VxWorksDrv.VxWorksUartDriver", "passive", "App")
    uart.settings["calls"] = {"open": [['"/tyCo/0"', "B", "F", "P", str(read)]]}
    deframer = Instance("deframer", "Svc.FprimeDeframer", "passive", "App")
    deframer.settings["buffer_forwards"] = {"dataIn": ["dataOut", "dataReturnOut"]}
    d.instances.update({
        "uart": uart, "acc": Instance("acc", "Svc.FrameAccumulator", "passive", "App"), "deframer": deframer,
        "hub": Instance("hub", "Svc.GenericHub", "passive", "App"),
        "consumer": Instance("consumer", "App.Consumer", "active", "App", queue_size=queue,
                             async_ports=[AsyncPort("msgIn", "general", "App.Msg", 1, full, None, 4)]),
    })

    def conn(src, sp, dst, dp, kind, qf=None, si=None):
        return Connection(src, sp, si, dst, dp, None, "Fw.BufferSend", kind, qf, "", False, True)

    d.connections = [conn("uart", "recv", "acc", "dataIn", "guarded"),
                     conn("acc", "dataOut", "deframer", "dataIn", "async" if async_hop else "guarded", "assert"),
                     conn("deframer", "dataOut", "hub", "fromBufferDriver", "sync"),
                     conn("hub", "serialOut", "consumer", "msgIn", "async", full, si=0)]
    return d


def _q006(d):
    return {f.target: f for f in analyze(d).findings if f.rule == "Q006"}


def test_one_link_read_can_overflow_a_small_hub_consumer():
    # frame = 12 F´ framing + 12 hub header + 4 B of arguments = 28 B; a 256 B read holds 10 of them
    got = _q006(_link(queue=5))
    assert got["consumer"].current == 5 and "10 of them" in got["consumer"].message


def test_link_fanout_needs_a_deep_enough_queue_an_assert_port_and_a_synchronous_path():
    assert not _q006(_link(queue=10))
    assert not _q006(_link(queue=5, full="drop"))
    assert not _q006(_link(queue=5, async_hop=True))
