import pytest

from fprime_sizer import knowledge
from fprime_sizer.analysis import analyze
from fprime_sizer.model import BufferBin, BufferPool, Connection, Deployment, Instance


def _uart_dep(component, open_args, bin_size=1024, constants=None):
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.constants.update(constants or {})
    uart = Instance("App.uart", component, "passive", "App")
    if open_args is not None:
        uart.settings["calls"] = {"open": [open_args]}
    d.instances["App.uart"] = uart
    d.instances["App.bufMgr"] = Instance("App.bufMgr", "Svc.BufferManager", "passive", "App")
    d.connections.append(Connection("App.uart", "allocate", 0, "App.bufMgr", "bufferGetCallee", 0, "Fw.BufferGet", "sync", None, "", False, True))
    d.pools.append(BufferPool("App.bufMgr", [BufferBin(bin_size, 10)], ["App.uart"], ["App.uart"]))
    return d


@pytest.mark.parametrize("component, args", [
    ("Drv.PosixUartDriver", ['"/dev/ttyS0"', "BAUD_115K", "NO_FLOW", "PARITY_NONE", "UART_ALLOC_SIZE"]),
    ("VxWorksDrv.VxWorksUartDriver", ['"/tyCo/0"', "BAUD_115K", "NO_FLOW", "PARITY_NONE", "UART_ALLOC_SIZE"]),
])
def test_uart_request_size_comes_from_open(component, args):
    d = _uart_dep(component, args, constants={"App.UART_ALLOC_SIZE": 2048})
    size, why = knowledge.ALLOCATION_SIZE[component](d, d.instances["App.uart"])
    assert size == 2048 and "UART_ALLOC_SIZE" in why
    rules = {(f.rule, f.severity) for f in analyze(d).findings}
    assert ("B001", "error") in rules and not any(r == "B005" for r, _ in rules)


def test_uart_unresolved_size_is_unknown_not_guessed():
    d = _uart_dep("VxWorksDrv.VxWorksUartDriver", ['"/tyCo/0"', "B", "F", "P", "mystery()"])
    size, why = knowledge.ALLOCATION_SIZE["VxWorksDrv.VxWorksUartDriver"](d, d.instances["App.uart"])
    assert size is None and "not evaluable" in why
    d = _uart_dep("VxWorksDrv.VxWorksUartDriver", None)
    assert ("B005", "info") in {(f.rule, f.severity) for f in analyze(d).findings}


def _held(forwards):
    d = _uart_dep("VxWorksDrv.VxWorksUartDriver", ['"/tyCo/0"', "B", "F", "P", "256"], bin_size=256)
    mgr = Instance("App.mgr", "App.Mgr", "active", "App", queue_size=50)
    if forwards is not None:
        mgr.settings["buffer_forwards"] = {"drvReceiveIn": forwards}
    d.instances["App.mgr"] = mgr
    d.instances["App.store"] = Instance("App.store", "App.Store", "active", "App", queue_size=1000)

    def conn(src, sp, dst, dp, kind):
        return Connection(src, sp, 0, dst, dp, 0, "Fw.BufferSend", kind, None, "", False, True)

    d.connections += [conn("App.uart", "recv", "App.mgr", "drvReceiveIn", "async"),
                      conn("App.mgr", "drvReceiveReturnOut", "App.uart", "recvReturnIn", "guarded"),
                      conn("App.mgr", "productOut", "App.store", "dataIn", "async")]
    from fprime_sizer.analysis import _Analyzer
    from fprime_sizer.hints import Options
    return _Analyzer(d, Options(), None).buffers_held("App.uart", "App.bufMgr")[0]


def test_buffers_held_follows_only_ports_the_handler_forwards_to():
    assert _held(["drvReceiveReturnOut"]) == 1 + 50
    assert _held(None) == 1 + 50 + 1000  # handler not readable: keep the conservative walk
