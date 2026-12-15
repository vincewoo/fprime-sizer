"""What we know about how standard F´ components use queues and buffers.

Each entry is a documented assumption; the report shows the basis of every
estimate so a developer can check it. Projects can override per-port bursts
and allocation sizes in a hints file (see :mod:`fprime_sizer.hints`).
"""

from __future__ import annotations

import math
from typing import Callable, Optional

from . import cppexpr
from .model import Deployment, Instance

# --------------------------------------------------------------------------- buffer requests


def _const(dep: Deployment, name: str, default: Optional[int] = None) -> Optional[int]:
    return dep.constants.get(name, dep.config.get(name, default))


def _call_arg(inst: Instance, method: str, index: int, dep: Deployment) -> tuple[Optional[int], Optional[str]]:
    """Evaluate argument ``index`` of the first ``inst.method(...)`` call that has it."""
    for args in inst.settings.get("calls", {}).get(method, []):
        if len(args) > index:
            expr = args[index]

            def res(n: str) -> Optional[int]:
                n2 = n.replace("::", ".")
                for k, v in dep.constants.items():
                    if k == n2 or k.endswith("." + n2):
                        return v
                return dep.config.get(n2.split(".")[-1])

            v = inst.settings.get("resolved_args", {}).get(expr)
            if v is None:
                v = cppexpr.evaluate(expr, res)
            return v, expr
    return None, None


def _max_payload(dep: Deployment) -> int:
    com = _const(dep, "FW_COM_BUFFER_MAX_SIZE", 512) or 512
    fdl = _const(dep, "FILEDOWNLINK_INTERNAL_BUFFER_SIZE", com) or com
    return max(com, fdl)


def _driver(default_index: int, method: str = "configure") -> Callable[[Deployment, Instance], tuple[Optional[int], str]]:
    def fn(dep: Deployment, inst: Instance) -> tuple[Optional[int], str]:
        v, expr = _call_arg(inst, method, default_index, dep)
        if v is not None:
            return v, f"{inst.short}.{method}() buffer_size argument ({expr})"
        if expr is not None:
            return 1024, f"{inst.short}.{method}() buffer_size argument {expr!r} not evaluable; assumed default 1024"
        return 1024, f"{inst.short}.{method}() does not pass buffer_size; driver default is 1024"

    return fn


def _uart(index: int) -> Callable[[Deployment, Instance], tuple[Optional[int], str]]:
    def fn(dep: Deployment, inst: Instance) -> tuple[Optional[int], str]:
        v, expr = _call_arg(inst, "open", index, dep)
        if v is not None:
            return v, f"{inst.short}.open() allocationSize argument ({expr})"
        if expr is not None:
            return None, f"{inst.short}.open() allocationSize argument {expr!r} not evaluable; add it to [alloc] in a hints file"
        return None, f"{inst.short}.open() call not found; add the allocationSize to [alloc] in a hints file"

    return fn


def _space_packet_framer(dep: Deployment, inst: Instance) -> tuple[Optional[int], str]:
    p = _max_payload(dep)
    return 6 + p, f"6-byte Space Packet header + largest payload {p} (max of FW_COM_BUFFER_MAX_SIZE, FILEDOWNLINK_INTERNAL_BUFFER_SIZE)"


def _fprime_framer(dep: Deployment, inst: Instance) -> tuple[Optional[int], str]:
    p = _max_payload(dep)
    hdr = dep.constants.get("Svc.FprimeProtocol.FrameHeader.SIZE", 8)
    trl = dep.constants.get("Svc.FprimeProtocol.FrameTrailer.SIZE", 4)
    return hdr + p + trl, f"F´ frame header {hdr} + payload {p} + CRC trailer {trl}"


def _frame_accumulator(dep: Deployment, inst: Instance) -> tuple[Optional[int], str]:
    ring, expr = _call_arg(inst, "configure", 3, dep)
    code = "\n".join(inst.phase_code.values())
    tc_max = _const(dep, "ComCfg.TcMaxFrameFixedSize", 1024) or 1024
    if "CcsdsTcFrameDetector" in code:
        if ring is not None:
            return min(ring, tc_max), f"CCSDS TC frames are at most {tc_max} bytes (accumulation buffer {ring})"
        return tc_max, f"CCSDS TC frames are at most {tc_max} bytes"
    if ring is not None:
        return ring, f"Frames can be as large as the accumulation buffer ({expr} = {ring})"
    return None, "Accumulation buffer size not found in configure()"


def _generic_hub(dep: Deployment, inst: Instance) -> tuple[Optional[int], str]:
    com = _const(dep, "FW_COM_BUFFER_MAX_SIZE", 512) or 512
    return com + 12, f"Hub header (12) + FW_COM_BUFFER_MAX_SIZE ({com}) for serialized port calls; larger if buffers are forwarded"


# component type -> function(deployment, instance) -> (max request bytes or None, explanation)
ALLOCATION_SIZE: dict[str, Callable[[Deployment, Instance], tuple[Optional[int], str]]] = {
    "Drv.TcpClient": _driver(4),
    "Drv.TcpServer": _driver(4),
    "Drv.Udp": _driver(2, "configureRecv"),
    "Drv.PosixUartDriver": _uart(4),
    "VxWorksDrv.VxWorksUartDriver": _uart(4),
    "Svc.Ccsds.SpacePacketFramer": _space_packet_framer,
    "Svc.FprimeFramer": _fprime_framer,
    "Svc.FrameAccumulator": _frame_accumulator,
    "Svc.GenericHub": _generic_hub,
}

UNKNOWN_ALLOCATION_REASON = {
    "Svc.DpManager": "Data product sizes are requested at run time by each producer (dpRequest size)",
}


# --------------------------------------------------------------------------- telemetry packets


def tlmchan_packets_per_run(dep: Deployment) -> tuple[int, str]:
    """TlmChan packs updated channels into Fw::TlmPacket buffers of FW_COM_BUFFER_MAX_SIZE."""
    total = sum(i.tlm_bytes for i in dep.instances.values())
    n = sum(i.n_channels for i in dep.instances.values())
    cap = (_const(dep, "FW_COM_BUFFER_MAX_SIZE", 512) or 512) - 4 - 2  # packet descriptor + size
    pk = max(1, math.ceil(total / cap)) if total else 1
    return pk, f"{n} channels, {total} B serialized (id+time+value), packed into {cap}-byte packets = {pk} packets per run if all update"


def tlmpacketizer_packets_per_run(dep: Deployment) -> tuple[int, str]:
    n = max(dep.tlm_packet_sets.values()) if dep.tlm_packet_sets else 1
    return n, f"{n} packets in the largest telemetry packet set"


# --------------------------------------------------------------------------- data flow

# Where data or a buffer arriving on an input port goes next, for components whose C++ the handler parser cannot
# follow (it hands the buffer to a helper, copies it to a local, or queues it) ({component: {input port: [output
# ports]}}). Used to lay out paths and their buffer returns; the C++ reading (``buffer_forwards``) is used for
# every other component.
DATA_FLOWS: dict[str, dict[str, list[str]]] = {
    # dataIn_handler -> handleSynchronousSend / handleAsynchronousSend -> drvSendOut
    "Svc.ComStub": {"dataIn": ["drvSendOut"], "drvReceiveIn": ["dataOut"]},
    # copies the buffer into a local before productSendOut
    "Svc.DpManager": {"productSendIn": ["productSendOut"]},
    # queues the filled buffer and drains it later from its queue
    "Svc.BufferAccumulator": {"bufferSendInFill": ["bufferSendOutDrain"]},
    # writes the buffer, then deallocates it on the same port number
    "Svc.DpWriter": {"bufferSendIn": ["deallocBufferSendOut"]},
}

# --------------------------------------------------------------------------- defaults for bursts

DEFAULT_EVENT_BURST = 10  # events emitted back-to-back during a typical anomaly/command burst
DEFAULT_BURST_CYCLES = 2  # downlink cycles of backlog a ComQueue should absorb
