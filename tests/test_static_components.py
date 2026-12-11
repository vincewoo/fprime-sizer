from fprime_sizer.analysis import analyze
from fprime_sizer.hints import Options
from fprime_sizer.model import AsyncPort, Connection, Deployment, Instance


def _dep(**config) -> Deployment:
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.config.update({k: v for k, v in config.items() if k.isupper()})
    d.constants.update({k: v for k, v in config.items() if not k.isupper()})
    return d


def _alloc(src, dst, index):
    return Connection(src, "bufferAllocate", 0, dst, "bufferAllocate", index, "Fw.BufferGet", "sync", None, "", False, True)


def _rules(result):
    return {(f.rule, f.severity) for f in result.findings}


def _static_memory(clients, block=128, n=2, alloc=None):
    d = _dep(STATIC_MEMORY_ALLOCATION_SIZE=block, StaticMemoryAllocations=n)
    d.instances["mem"] = Instance("mem", "Svc.StaticMemory", "passive", "App")
    for i, (name, idx) in enumerate(clients):
        d.instances[name] = Instance(name, "App.Client", "passive", "App")
        d.connections.append(_alloc(name, "mem", idx))
    return analyze(d, Options(alloc=alloc or {}))


def test_static_memory_request_larger_than_block_is_an_error():
    r = _static_memory([("a", 0)], block=128, alloc={"a": 200})
    assert ("M003", "error") in _rules(r)


def test_static_memory_request_that_fits_is_ok():
    r = _static_memory([("a", 0)], block=128, alloc={"a": 128})
    assert not {f.rule for f in r.findings} & {"M001", "M002", "M003"}


def test_static_memory_shared_and_out_of_range_indices():
    r = _static_memory([("a", 0), ("b", 0), ("c", 5)], n=2, alloc={"a": 8, "b": 8, "c": 8})
    assert {("M002", "error"), ("M001", "error")} <= _rules(r)


def test_static_memory_unknown_request_and_unused_blocks_are_info():
    r = _static_memory([("a", 0)], n=3)
    assert {("M004", "info"), ("M006", "info")} <= _rules(r)
    item = next(i for i in r.items if i.category == "static-memory")
    assert item.memory_current == 3 * 128


def _packetizer_dep(sizes, cap=128):
    d = _dep(FW_COM_BUFFER_MAX_SIZE=cap)
    d.instances["pk"] = Instance("pk", "Samd21.StaticTlmPacketizer", "passive", "App")
    d.tlm_packets = [{"set": "Main", "name": f"P{i}", "size": s, "channels": 3, "unknown": 0} for i, s in enumerate(sizes)]
    d.tlm_packet_sets["Main"] = len(sizes)
    return d


def test_oversized_telemetry_packet_is_an_error_and_a_nearly_full_one_a_warning():
    r = analyze(_packetizer_dep([60, 120, 200]))
    got = {(f.rule, f.target): f.severity for f in r.findings}
    assert got[("M007", "Main.P2")] == "error"
    assert got[("M008", "Main.P1")] == "warning"
    assert ("M007", "Main.P0") not in got and ("M008", "Main.P0") not in got


def test_more_packets_than_ports_is_an_error():
    d = _packetizer_dep([10, 10, 10])
    d.constants["Samd21.StaticTlmPacketizerConfig.NUM_TLM_PACKETS"] = 2
    assert ("M009", "error") in _rules(analyze(d))


def _prm_dep(sizes, slots, v=8):
    d = _dep(STORE_RECORDS=slots, **{"Samd21.StaticPrmDbConfig.RECORD_VALUE_SIZE": v})
    d.instances["db"] = Instance("db", "Samd21.StaticPrmDb", "passive", "App")
    d.instances["c"] = Instance("c", "App.C", "passive", "App", param_sizes=list(sizes))
    return d


def test_param_store_overflow_and_oversized_parameter():
    r = analyze(_prm_dep([8] * 10, slots=5))
    assert ("M010", "error") in _rules(r)
    r = analyze(_prm_dep([300], slots=64))
    assert ("M012", "error") in _rules(r)


def test_param_store_record_math_counts_value_check_bytes():
    # 20 B needs 22 B with its value check = 3 records of 8; 4 B = 1 record
    r = analyze(_prm_dep([20, 4], slots=64))
    item = next(i for i in r.items if i.target == "STORE_RECORDS")
    assert item.needed == 4


def test_param_store_nearly_full_warns():
    assert ("M011", "warning") in _rules(analyze(_prm_dep([4] * 58, slots=64)))


def test_report_profile_is_baremetal_only_for_passive_designs_without_comqueue():
    from fprime_sizer.report.json_out import profile

    d = _dep()
    d.instances["a"] = Instance("a", "App.A", "passive", "App")
    d.instances["w"] = Instance("w", "App.W", "queued", "App", queue_size=2)
    assert profile(d) == "baremetal"
    d.instances["x"] = Instance("x", "App.X", "active", "App", queue_size=10)
    assert profile(d) == "standard"
    d.instances.pop("x")
    d.instances["cq"] = Instance("cq", "Svc.ComQueue", "passive", "App")
    assert profile(d) == "standard"


def _prmdb_dep(n_clients, n_sources, queue=3):
    d = _dep()
    d.instances["db"] = Instance("db", "Svc.PrmDb", "active", "App", queue_size=queue,
                                 async_ports=[AsyncPort("setPrm", "general", "Fw.PrmSet", 1, "assert", None, 512)])
    d.instances["disp"] = Instance("disp", "Svc.CommandDispatcher", "active", "App")
    for i in range(n_clients):
        d.instances[f"c{i}"] = Instance(f"c{i}", "App.C", "passive", "App")
        d.connections.append(Connection(f"c{i}", "prmSetOut", 0, "db", "setPrm", 0, "Fw.PrmSet", "async", "assert", "", False, False))
    for i in range(n_sources):
        d.connections.append(Connection(f"seq{i}", "comCmdOut", 0, "disp", "seqCmdBuff", i, "Fw.Com", "async", "assert", "", False, False))
    return analyze(d)


def test_param_saves_are_bounded_by_command_sources_not_connected_components():
    r = _prmdb_dep(n_clients=10, n_sources=2)
    model = {m["port"]: m["burst"] for m in r.queue_models["db"]}
    assert model["setPrm"] == 2
    assert "Q001" not in {f.rule for f in r.findings}
    r = _prmdb_dep(n_clients=1, n_sources=3)
    assert {m["port"]: m["burst"] for m in r.queue_models["db"]}["setPrm"] == 1
