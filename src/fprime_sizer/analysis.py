"""Sizing analysis: estimates, suggestions and findings for a deployment.

Every estimate is a model, not a measurement. The ``basis`` text of each
item says how it was computed so a developer can judge it. Runtime telemetry
(GDS logs) can replace or tighten the static estimates where F´ reports them.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import knowledge, paths
from .hints import Options
from .model import Deployment, Finding, Instance, SizingItem
from .events import Events
from .telemetry import Telemetry

_NAME_HZ = re.compile(r"(\d+(?:\.\d+)?)\s*hz", re.I)

QUEUE_MSG_OVERHEAD = 8  # per-message bookkeeping in Os::Queue implementations (approx.)
BUFFER_STRUCT_OVERHEAD = 40  # sizeof(AllocatedBuffer) per BufferManager buffer (approx.)
FW_BUFFER_SIZE = 32  # sizeof(Fw::Buffer) stored by ComQueue buffer queues (approx.)
COM_ENTRY_OVERHEAD = 16  # Fw::ComBuffer object overhead beyond its data (approx.)
TLM_ENTRY_OVERHEAD = 24  # TlmChan bucket bookkeeping (id, time, flags) beyond the TlmBuffer
PRM_ENTRY_OVERHEAD = 48  # PrmDb entry beyond the value: Fw::ParamBuffer object, id and ArrayMap bookkeeping (approx.)
CMD_DISPATCH_ENTRY = 40  # CmdDispatcher opcode -> port red-black tree node (approx.)
CMD_SEQ_ENTRY = 24  # CmdDispatcher sequence tracker entry: key, opcode, context, port (approx.)
PACKETIZER_PACKET_OVERHEAD = 48  # TlmPacketizer fill buffer beyond its ComBuffer data: time, ids, flags (approx.)
PACKETIZER_CHANNEL_ENTRY = 72  # TlmPacketizer per channel slot: TlmEntry, tree node and membership (approx.)
DEFAULT_PACKETIZER_CHANNELS = 200  # MAX_PACKETIZER_CHANNELS in F´'s default TlmPacketizerCfg.hpp
DEFAULT_PACKETIZER_PACKETS = 50  # MAX_PACKETIZER_PACKETS in F´'s default TlmPacketizerCfg.fpp
RAM_BUDGET_WARN = 0.9  # warn when the estimate reaches this fraction of the RAM budget
POSIX_PAGE_SIZE = 4096  # Os::Posix::Task rounds a stack size down to a multiple of the page size
POSIX_STACK_MIN = 16384  # PTHREAD_STACK_MIN on glibc x86_64; Os::Posix::Task raises smaller stacks to it
STACK_HIGH = 0.8  # measured stack use at or above this fraction of the stack is a warning
STACK_LOW = 0.25  # measured stack use at or below this fraction may be oversized
STACK_ROUND = 4096  # suggested stack sizes are rounded up to this
STACKS_UNMEASURED_MIN = 256 * 1024  # S007: only when stacks add up to at least this much
WASTE_THRESHOLD = 4096  # bytes: below this, oversizing is not worth reporting

# Components whose input buffer is consumed (copied/stored) rather than passed on.
BUFFER_CONSUMERS = {
    "Svc.FrameAccumulator", "Svc.ComAggregator", "Svc.FileUplink", "Svc.DpWriter", "Svc.CmdDispatcher",
    "Svc.Ccsds.TmFramer", "Svc.BufferLogger", "Svc.ComLogger",
}


def _toml_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def alloc_hint(allocator: str, cap: Optional[int]) -> str:
    """[alloc] entry for an allocator whose request size is unknown; the value is a placeholder to replace."""
    guess = f"{cap}" if cap else "1024"
    return (f"[alloc]   # largest buffer {allocator} requests, in bytes (replace the placeholder)\n"
            f"{_toml_str(allocator)} = {guess}")


def ignore_hint(f: Finding) -> str:
    """[ignore] entry that accepts exactly this finding (this rule on this target)."""
    return f"[ignore]   # accepted: {f.title}\nfindings = [{_toml_str(f.rule + ' ' + f.target)}]"


def nice(n: float) -> int:
    """Round a count up to a value a person would write."""
    n = max(1, math.ceil(n - 1e-9))
    for limit, step in ((10, 1), (50, 5), (200, 10), (1000, 50)):
        if n <= limit:
            return int(math.ceil(n / step) * step)
    return int(math.ceil(n / 100) * 100)


def round_bytes(n: float, step: int = 64) -> int:
    return int(math.ceil(n / step) * step)


@dataclass
class Result:
    deployment: Deployment
    options: Options
    items: list[SizingItem] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    memory: list[dict[str, Any]] = field(default_factory=list)
    queue_models: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    telemetry: Optional[Telemetry] = None
    events: Optional[Events] = None  # GDS event logs, when given
    comparison: Optional[Any] = None  # baseline.Comparison when run with --baseline
    tasks: list[dict[str, Any]] = field(default_factory=list)  # every thread, highest priority first
    lower_priority_is_higher: bool = False
    paths: list[dict[str, Any]] = field(default_factory=list)  # routes shown in the report's Paths tab (see paths.py)
    stacks: dict[str, dict[str, Any]] = field(default_factory=dict)  # per thread: used, suggested, status, default

    def counts(self) -> dict[str, int]:
        c = {"error": 0, "warning": 0, "info": 0}
        for f in self.findings:
            c[f.severity] = c.get(f.severity, 0) + 1
        return c


class _Analyzer:
    def __init__(self, dep: Deployment, opts: Options, tel: Optional[Telemetry], events: Optional[Events] = None):
        self.dep = dep
        self.opts = opts
        self.tel = tel if tel else None
        self.ev = events if events else None
        self.r = Result(dep, opts, telemetry=self.tel, events=self.ev)

    # ------------------------------------------------------------------ helpers
    def find(self, rule: str, severity: str, category: str, target: str, title: str, message: str, **kw: Any) -> None:
        if rule in self.opts.ignore_rules or target in self.opts.ignore_targets or (rule, target) in self.opts.ignore_findings:
            return
        f = Finding(rule, severity, category, target, title, message, **kw)
        if not f.config_refs:
            f.config_refs = self.config_refs(f)
        if not f.hint:
            f.hint = ignore_hint(f)
        self.r.findings.append(f)

    def item(self, **kw: Any) -> SizingItem:
        it = SizingItem(**kw)
        self.r.items.append(it)
        return it

    def mem(self, group: str, category: str, target: str, nbytes: Optional[int], suggested: Optional[int] = None) -> None:
        if nbytes:
            self.r.memory.append({"group": group, "category": category, "target": target, "bytes": int(nbytes), "suggested": suggested})

    # Which instance setting a finding is about, by rule (rules not listed only get constants their text names in full).
    _RULE_SETTING = {"Q001": "queue_size", "Q002": "queue_size", "Q003": "queue_size", "Q005": "queue_size",
                     "Q006": "queue_size", "R001": "priority", "R004": "priority",
                     "S001": "stack_size", "S002": "stack_size", "S003": "stack_size", "S004": "stack_size",
                     "S005": "stack_size", "S006": "stack_size"}
    # Buffer-pool rules: which bin dimension they size.
    _RULE_BINS = {"B001": "size", "B002": "size", "B004": "size", "B003": "count", "B006": "count", "B007": "count",
                  "B008": "count"}

    def _ref(self, key: str, value: Any = None) -> Optional[dict[str, Any]]:
        src = self.dep.config_sources.get(key)
        if not src:
            return None
        return {"key": key, "value": self.const(key) if value is None else value,
                **{k: src.get(k) for k in ("kind", "file", "line", "display", "expr", "overrides", "also")}}

    def config_refs(self, f: Finding) -> list[dict[str, Any]]:
        """Where the settings a finding is about are defined (see Deployment.config_sources).

        Only what the finding sizes: a queue finding gets the instance's queue size constant, a rate group priority
        finding the priorities involved, a buffer pool finding the bin sizes or counts involved, and any finding the
        configuration values its text names in full. Not every constant that shares a word with the text.
        """
        keys: list[tuple[str, Any]] = []
        setting = self._RULE_SETTING.get(f.rule)
        if setting:
            names = [f.target]
            if setting == "priority":  # the other rate group or thread the finding compares with
                names += [n for n in self.dep.instances if n != f.target and re.search(r"(?<![\w.])" + re.escape(n) + r"(?!\w)", f.message)]
            for n in names:
                inst = self.dep.instances.get(n)
                src = (inst.size_sources.get(setting) if inst else None) or {}
                if src.get("key"):
                    keys.append((src["key"], getattr(inst, setting)))
        dim = self._RULE_BINS.get(f.rule)
        pool = next((p for p in self.dep.pools if p.instance == f.target), None) if dim else None
        if pool:
            bins = [b for b in pool.bins if f.current is not None and getattr(b, dim) == f.current] or pool.bins
            for b in bins:
                expr = (getattr(b, f"{dim}_expr", "") or "").replace("::", ".").strip()
                if expr in self.dep.config_sources:
                    keys.append((expr, getattr(b, dim)))
        text = f"{f.target} {f.title} {f.message}"
        for key in self.dep.config_sources:
            short = key.rsplit(".", 1)[-1]
            # a constant named in full, or the finding's own target (e.g. RECORD_VALUE_SIZE for M012)
            if re.search(r"(?<![\w.])" + re.escape(key) + r"(?!\w)", text) or (short != key and f.target == short):
                keys.append((key, None))
        refs, seen = [], set()
        for key, value in keys:
            if key not in seen:
                seen.add(key)
                r = self._ref(key, value)
                if r:
                    refs.append(r)
        return refs

    def const(self, name: str, default: Optional[int] = None) -> Optional[int]:
        return self.dep.constants.get(name, self.dep.config.get(name, default))

    def group_of(self, name: str) -> str:
        i = self.dep.instances.get(name)
        return i.group if i else ""

    # ------------------------------------------------------------------ run
    def run(self) -> Result:
        self.queues()
        self.stacks()
        self.buffer_pools()
        self.pool_fed_queues()
        self.link_fanout()
        self.comqueues()
        self.tables()
        self.rate_groups()
        self.task_layout()
        self.task_table()
        self.static_components()
        self.component_memory()
        self.ram_budget()
        self.build_checks()
        self.event_checks()  # last: attaches events to the findings above
        order = {"error": 0, "warning": 1, "info": 2}
        self.r.findings.sort(key=lambda f: (order.get(f.severity, 3), f.category, f.target, f.rule))
        self.r.paths = paths.build(self)  # after sorting: paths refer to findings by index
        return self.r

    def event_checks(self) -> None:
        """Warning events from GDS event logs (E001-E012), see event_checks.py."""
        from . import event_checks

        event_checks.check(self)

    # ------------------------------------------------------------------ build directory
    def build_checks(self) -> None:
        """Configuration files where the build directory and the source-tree override resolution disagree."""
        for c in self.dep.build_checks:
            if c["kind"] == "resolution":
                self.find("K001", "warning", "config", c["name"], "Build used a different configuration file",
                          f"The build directory's copy of {c['name']} is {c['used']}, but resolving the source tree's "
                          f"register_fprime_config calls picks {c['predicted']}. The analysis uses the build's file.",
                          rationale="Check which CONFIGURATION_OVERRIDES the deployment's CMake actually adds; the "
                                    "source-tree resolution assumes the module closest to the deployment wins.")
            elif c["kind"] == "stale":
                self.find("K002", "warning", "config", c["name"], "Build directory is out of date",
                          f"The build directory's copy of {c['name']} ({c['build_copy_display']}) matches none of the source "
                          f"files that supply it; the source tree resolves it to {c['predicted']}. The analysis uses the "
                          "build's copy, which is what the last build compiled.",
                          rationale="Rebuild (or re-run `fprime-util generate`) so the build picks up the edited "
                                    "configuration, then analyze again.")

    # ------------------------------------------------------------------ queues
    def port_burst(self, inst: Instance, port) -> tuple[int, str]:
        key = f"{inst.name}.{port.name}"
        if key in self.opts.burst:
            return self.opts.burst[key], "hint file"
        if port.kind == "command":
            return 1, "one async command at a time from the command dispatcher"
        if port.kind == "internal":
            return 1, "internal port, assumed 1 pending"
        conns = self.dep.connections_into(inst.name, port.name)
        if not conns:
            return 0, "not connected"
        n = len(conns)
        ptype = port.port_type
        if ptype == "Svc.Ping":
            return n, f"health pings: one per connected pinger ({n})"
        if ptype == "Fw.CmdResponse":
            sources = len(self.dep.connections_into(inst.name, "seqCmdBuff")) or n
            return max(1, sources), f"one response per outstanding command; {sources} command sources"
        if ptype == "Fw.PrmSet":
            # Components call prmSet only from their PARAM_SAVE command handler.
            sources = sum(len(self.dep.connections_into(d.name, "seqCmdBuff")) for d in self.dep.by_component("Svc.CommandDispatcher"))
            b = min(n, max(1, sources))
            return b, f"one parameter save per command in flight: {max(1, sources)} command source(s), {n} components connected"
        if inst.component == "Svc.ComQueue" and port.name == "comPacketQueueIn":
            total, parts = 0, []
            for c in conns:
                b, why = self.com_source_burst(c.src)
                total += b
                parts.append(f"{c.src.split('.')[-1]}: {b} ({why})")
            return total, "; ".join(parts)
        if ptype == "Svc.Sched":
            return n, f"{n} scheduler call(s) per cycle"
        if inst.component == "Svc.DpManager" and ptype in ("Fw.DpSend", "Fw.DpRequest"):
            return self.dp_producer_burst(inst, port.name)
        if inst.component == "Svc.BufferAccumulator" and port.name == "bufferSendInFill":
            total, parts = 0, []
            for c in conns:
                src = self.dep.instances.get(c.src)
                if src is not None and src.component == "Svc.DpManager":
                    b, why = self.dp_producer_burst(src, "productSendIn")
                    parts.append(f"{src.short}: {why}")
                else:
                    b = 1
                total += b
            return max(total, n), "; ".join(parts) or f"one message per connected caller ({n})"
        if inst.component == "Svc.DpWriter" and port.name == "bufferSendIn":
            total, parts = 0, []
            for c in conns:
                direct, reaching, why = self.dp_containers_into_writer(c)
                total += direct
                parts.append(why)
            return max(total, n), "; ".join(parts)
        if inst.component == "Svc.DpCatalog" and port.name == "addToCat":
            total, parts = 0, []
            for c in conns:
                w = self.dep.instances.get(c.src)
                k = 0
                if w is not None and w.component == "Svc.DpWriter":
                    k = sum(self.dp_containers_into_writer(wc)[1] for wc in self.dep.connections_into(w.name, "bufferSendIn"))
                k = max(k, 1)
                total += k
                parts.append(f"{c.src.split('.')[-1]} {k}")
            return total, "one dpWritten per container written while the catalog is busy (" + ", ".join(parts) + ")"
        return n, f"one message per connected caller ({n})"

    def dp_containers_into_writer(self, c) -> tuple[int, int, str]:
        """(burst on this DpWriter input, containers that can reach the writer, basis) for connection ``c``."""
        src = self.dep.instances.get(c.src)
        if src is not None and src.component == "Svc.DpManager":
            k, why = self.dp_producer_burst(src, "productSendIn", c.src_index)
            return k, k, f"{src.short} forwards each container at once: {why}"
        if src is not None and src.component == "Svc.BufferAccumulator":
            k = sum(self.dp_producer_burst(m, "productSendIn")[0]
                    for fc in self.dep.connections_into(src.name, "bufferSendInFill")
                    if (m := self.dep.instances.get(fc.src)) is not None and m.component == "Svc.DpManager")
            return 1, max(k, 1), f"{src.short} drains one buffer at a time ({max(k, 1)} containers queued behind it)"
        return 1, 1, f"{c.src.split('.')[-1]} 1"

    def dp_producer_burst(self, dpmgr: Instance, port_name: str, index: Optional[int] = None) -> tuple[int, str]:
        """A producer may send all of its data product containers back to back."""
        total, parts, seen = 0, [], set()
        for c in self.dep.connections_into(dpmgr.name, port_name):
            if index is not None and c.dst_index is not None and c.dst_index != index:
                continue
            if c.src in seen:
                continue
            seen.add(c.src)
            p = self.dep.instances.get(c.src)
            k = max(p.n_containers if p else 0, 1)
            total += k
            parts.append(f"{c.src.split('.')[-1]} {k}")
        return max(total, 1), "all containers sent at once (" + ", ".join(parts) + ")"

    def com_source_burst(self, src: str) -> tuple[int, str]:
        s = self.dep.instances.get(src)
        comp = s.component if s else ""
        if comp == "Svc.TlmChan":
            return knowledge.tlmchan_packets_per_run(self.dep)
        if comp == "Svc.TlmPacketizer":
            return knowledge.tlmpacketizer_packets_per_run(self.dep)
        if comp == "Svc.EventManager":
            return self.opts.event_burst, f"event burst assumption ({self.opts.event_burst}, set event_burst in hints)"
        return 1, "one buffer at a time"

    def queues(self) -> None:
        for inst in self.dep.instances.values():
            if not inst.has_queue or inst.queue_size is None:
                continue
            contribs = []
            need = 0
            assert_short = False
            for p in inst.async_ports:
                n, why = self.port_burst(inst, p)
                contribs.append({"port": p.name, "type": p.port_type, "queue_full": p.queue_full, "burst": n, "basis": why, "msg_size": p.msg_size})
                need += n
            self.r.queue_models[inst.name] = contribs
            connected_async = any(c["burst"] > 0 and c["port"] not in ("(async commands)",) and c["type"] != "internal" for c in contribs)
            need = max(need, 1)
            sugg = nice(need * self.opts.margin)
            msg = inst.msg_size or 0
            per = msg + QUEUE_MSG_OVERHEAD
            cur_mem = inst.queue_size * per
            sug_mem = sugg * per
            status = "ok"
            if inst.queue_size < need:
                status = "low"
                assert_short = any(c["queue_full"] == "assert" and c["burst"] > 0 for c in contribs)
            elif inst.queue_size >= 4 * sugg and cur_mem - sug_mem >= WASTE_THRESHOLD:
                status = "high"
            basis = " + ".join(f"{c['port']}={c['burst']}" for c in contribs if c["burst"]) or "no async inputs"
            self.item(
                category="queue", target=inst.name, label=f"{inst.name} message queue", current=inst.queue_size,
                needed=need, suggested=sugg, unit="msgs", basis=basis, status=status,
                memory_current=cur_mem, memory_suggested=sug_mem, group=inst.group,
                extra={"msg_size": msg, "component": inst.component, "kind": inst.kind},
            )
            self.mem(inst.group, "queues", inst.name, cur_mem, sug_mem)
            if status == "low":
                sev = "error" if assert_short else "warning"
                full = ", ".join(sorted({c["queue_full"] for c in contribs if c["burst"]}))
                self.find(
                    "Q001", sev, "queue", inst.name, "Queue smaller than worst-case burst",
                    f"{inst.name} can receive about {need} messages at once but its queue holds {inst.queue_size}. "
                    f"On overflow its ports {full} (assert = FW_ASSERT, drop/hook = lost message).",
                    current=inst.queue_size, suggested=sugg, unit="msgs",
                    rationale=f"Burst model: {basis}; × margin {self.opts.margin}",
                )
            elif status == "high":
                self.find(
                    "Q002", "info", "queue", inst.name, "Queue much larger than needed",
                    f"{inst.name} queue holds {inst.queue_size} messages of ~{msg} B but the burst model needs {need}. "
                    f"Shrinking it would save ~{_kb(cur_mem - sug_mem)}.",
                    current=inst.queue_size, suggested=sugg, unit="msgs", rationale=f"Burst model: {basis}",
                )
            if not connected_async and inst.n_async_commands == 0 and not any(p.kind == "internal" for p in inst.async_ports):
                self.find(
                    "Q003", "info", "queue", inst.name, "Queue with no connected async inputs",
                    f"{inst.name} is {inst.kind} but no async input port is connected; its queue and thread may be unnecessary.",
                    current=inst.queue_size,
                )
        # ComQueue's own message queue: ingress drops in telemetry
        if self.tel:
            for cq in self.dep.by_component("Svc.ComQueue"):
                for ch in ("comIngressDropped", "buffIngressDropped"):
                    v = self.tel.max_scalar(cq.name, ch)
                    if v:
                        self.find(
                            "Q004", "error", "queue", cq.name, "Messages dropped at ComQueue's message queue",
                            f"Telemetry {cq.name}.{ch} reached {v}: its message queue (size {cq.queue_size}) overflowed before packets reached the priority queues.",
                            current=cq.queue_size, suggested=nice((cq.queue_size or 1) * 2), unit="msgs", evidence="telemetry",
                            rationale="Ingress drops mean the async queue was full; increase the instance queue size or the ComQueue priority.",
                        )

    def stack_threads(self) -> list[dict[str, Any]]:
        """Every thread whose stack the deployment sets: active components and driver read threads started from C++."""
        out = []
        for inst in self.dep.instances.values():
            thread = inst.settings.get("thread")
            if inst.kind == "active":
                out.append({"inst": inst, "stack": inst.stack_size, "default": not inst.stack_size,
                            "unresolved": None, "where": "its instance (FPP `stack`)"})
            elif thread:
                out.append({"inst": inst, "stack": thread.get("stack"), "default": bool(thread.get("stack_default")),
                            "unresolved": thread.get("stack_expr"), "where": "its start() call"})
        return out

    def posix_page_size(self) -> int:
        """Page size for the POSIX stack checks; 0 when the target is not POSIX (VxWorks) or the hints turn them off."""
        if self.opts.stack_page_size is not None:
            return self.opts.stack_page_size
        return 0 if "vxworks" in (self.dep.toolchain or "").lower() else POSIX_PAGE_SIZE

    def stacks(self) -> None:
        """Stack sizes: OS defaults, POSIX rounding and clamping, and measured use (``[stack_used]`` hints)."""
        page = self.posix_page_size()
        self.r.stacks = {}
        threads = self.stack_threads()
        for t in threads:
            inst, stack = t["inst"], t["stack"]
            name = inst.name
            used = self.opts.stack_used.get(name)
            info: dict[str, Any] = {"used": used, "suggested": None, "status": None, "default": t["default"],
                                    "unresolved": t["unresolved"], "stack": stack}
            self.r.stacks[name] = info
            if t["default"]:
                self.find("S001", "warning", "stack", name, "Thread uses the OS default stack",
                          f"{name} sets no stack size in {t['where']}, so it gets the operating system's default: 8 MiB on "
                          f"Linux (ulimit -s), and whatever the RTOS port picks elsewhere. It is not in the memory estimate.",
                          rationale="Give every thread an explicit stack size so its RAM is known and the same on every "
                                    "platform; measure the peak and size from that.")
                continue
            if stack is None:
                continue  # an expression the sizer could not evaluate
            effective = stack
            if page and stack % page:
                effective = stack // page * page
                self.find("S002", "warning", "stack", name, "Stack size not a multiple of the page size",
                          f"{name}'s stack is {stack} B; Os::Posix::Task rounds it down to {effective} B "
                          f"(multiple of the {page} B page), so the thread gets less than configured.",
                          current=stack, suggested=-(-stack // page) * page, unit="B")
            if page and effective <= POSIX_STACK_MIN:
                self.find("S003", "warning", "stack", name, "Stack below the POSIX minimum",
                          f"{name}'s stack is {stack} B, at or below PTHREAD_STACK_MIN ({POSIX_STACK_MIN} B on glibc "
                          f"x86_64). Os::Posix::Task raises it to the minimum, so the configured size is not what runs.",
                          current=stack, suggested=max(POSIX_STACK_MIN * 2, STACK_ROUND), unit="B",
                          rationale="PTHREAD_STACK_MIN differs between C libraries and CPUs (it is 128 KiB on glibc "
                                    "aarch64); check the target's value.")
            suggested = None
            if used is not None:
                suggested = max(round_bytes(used * self.opts.stack_margin, STACK_ROUND), STACK_ROUND)
                pct = 100 * used / stack
                basis = (f"measured peak {used} B of {stack} B ({pct:.0f}%); suggested = peak × "
                         f"{self.opts.stack_margin:g}, rounded up to {STACK_ROUND // 1024} KiB")
                if used >= stack:
                    info["status"] = "low"
                    self.find("S004", "error", "stack", name, "Measured stack use reaches the stack size",
                              f"{name} used {used} B of its {stack} B stack: it has overflowed or is about to. "
                              f"Stack overflows corrupt memory silently.", current=stack, suggested=suggested, unit="B",
                              evidence="measured", rationale=basis)
                elif used >= STACK_HIGH * stack:
                    info["status"] = "risk"
                    self.find("S005", "warning", "stack", name, "Stack nearly full",
                              f"{name} used {used} B of its {stack} B stack ({pct:.0f}%). A deeper call path than the "
                              f"measured run (fault handling, a long command) can overflow it.",
                              current=stack, suggested=max(suggested, stack), unit="B", evidence="measured",
                              rationale=basis)
                elif used <= STACK_LOW * stack and stack - suggested >= WASTE_THRESHOLD * 4:
                    info["status"] = "high"
                    self.find("S006", "info", "stack", name, "Stack much larger than measured use",
                              f"{name} used {used} B of its {stack} B stack ({pct:.0f}%). {suggested} B would save "
                              f"~{_kb(stack - suggested)}.", current=stack, suggested=suggested, unit="B",
                              evidence="measured", rationale=basis)
                else:
                    info["status"] = "ok"
                info["suggested"] = suggested
            self.mem(inst.group, "stacks", name, stack,
                     suggested if info["status"] in ("high", "low", "risk") else (stack if used is not None else None))
        for name in sorted(set(self.opts.stack_used) - set(self.r.stacks)):
            note = f"[stack_used] names {name}, which is not a thread of this topology"
            if note not in self.dep.notes:
                self.dep.notes.append(note)
        sized = [t for t in threads if t["stack"]]
        total = sum(t["stack"] for t in sized)
        unmeasured = [t["inst"].name for t in sized if t["inst"].name not in self.opts.stack_used]
        if total >= STACKS_UNMEASURED_MIN and len(unmeasured) == len(sized):
            sizes = sorted({t["stack"] for t in sized})
            same = f"all {_kb(sizes[0])}" if len(sizes) == 1 else f"{_kb(sizes[0])} to {_kb(sizes[-1])}"
            self.find("S007", "info", "stack", "stacks", "Stack sizes are not measured",
                      f"{len(sized)} thread stacks ({same}) add up to {_kb(total)}, sized without a measurement. "
                      f"Measure each thread's peak and add it under [stack_used] to check and right-size them.",
                      rationale="Measure on the target under load: FreeRTOS uxTaskGetStackHighWaterMark, VxWorks checkStack, "
                                "or on Linux fill the stack with a pattern at start-up and look for the deepest overwrite.",
                      hint="[stack_used]   # measured peak stack use, bytes (replace the placeholders)\n"
                           + "\n".join(f"{_toml_str(n)} = 0" for n in unmeasured))

    # ------------------------------------------------------------------ buffers
    def allocation_request(self, client: str) -> tuple[Optional[int], str]:
        if client in self.opts.alloc:
            return self.opts.alloc[client], "hint file"
        inst = self.dep.instances.get(client)
        if inst is None:
            return None, "unknown instance"
        fn = knowledge.ALLOCATION_SIZE.get(inst.component)
        if fn:
            return fn(self.dep, inst)
        reason = knowledge.UNKNOWN_ALLOCATION_REASON.get(inst.component, f"no allocation model for {inst.component}; add it to [alloc] in a hints file")
        return None, reason

    def buffer_path(self, allocator: str, pool: str, strict: bool = False):
        """Yield (connection, instance) for each component a buffer from ``pool`` can reach after ``allocator``.

        The default walk over-approximates (for bounds on buffers in flight). ``strict`` keeps only paths the
        buffer is known to take: an allocator drawing from several pools follows only the output ports whose
        index matches the port it allocates this pool's buffers on (``getBuffer[i]`` / ``send[i]``); a
        BufferAccumulator ends the path (it releases one buffer at a time); and a queued handler whose C++
        does not show where the buffer goes ends it too.
        """
        pool_specific = strict
        first = [c for c in self.dep.connections_from(allocator) if _forward(c) and c.dst != pool]
        if pool_specific:
            gets = [c for c in self.dep.connections_from(allocator) if c.port_type == "Fw.BufferGet"]
            pools = {c.dst for c in gets}
            if len(pools) > 1:
                idx = {c.src_index for c in gets if c.dst == pool}
                first = [c for c in first if c.src_index is not None and c.src_index in idx]
        visited = {allocator}
        frontier = [(c, 0) for c in first]
        while frontier:
            c, depth = frontier.pop(0)
            node = self.dep.instances.get(c.dst)
            if node is None or c.dst in visited or node.component == "Svc.BufferManager" or depth > 6:
                continue
            visited.add(c.dst)
            yield c, node
            if node.component in BUFFER_CONSUMERS:
                continue
            # When the handler's C++ shows where the buffer goes, follow only those ports.
            fw = node.settings.get("buffer_forwards", {}).get(c.dst_port)
            if strict and (node.component == "Svc.BufferAccumulator" or (fw is None and c.dst_kind == "async")):
                continue
            for nc in self.dep.connections_from(c.dst):
                if fw is not None and nc.src_port not in fw:
                    continue
                if _forward(nc) and nc.dst not in visited and nc.dst != pool:
                    frontier.append((nc, depth + 1))

    def held_at(self, c, node: Instance) -> list[tuple[int, str]]:
        """Buffers that ``node`` can hold after receiving one on connection ``c``: (count, what) for each store."""
        out = []
        if c.dst_kind == "async" and node.queue_size:
            out.append((node.queue_size, "queue"))
        if node.component == "Svc.BufferAccumulator":
            n = node.settings.get("resolved_args", {})
            for args in node.settings.get("calls", {}).get("allocateQueue", []):
                if len(args) > 2 and args[2] in n:
                    out.append((n[args[2]], "accumulate queue"))
        if node.component == "Svc.ComQueue" and c.dst_port == "bufferQueueIn":
            for cq in self.dep.comqueues:
                if cq.instance == node.name:
                    for e in cq.entries:
                        if e.port == "bufferQueueIn" and e.port_index == (c.dst_index or 0) and e.depth:
                            out.append((e.depth, "buffer queue"))
        return out

    def buffers_held(self, allocator: str, pool: str) -> tuple[int, list[str]]:
        """Upper bound of buffers from one allocator in flight at once (queues along its path)."""
        held, path = 1, [f"{allocator.split('.')[-1]} 1"]
        for c, node in self.buffer_path(allocator, pool):
            for n, what in self.held_at(c, node):
                held += n
                path.append(f"{node.short} {what} {n}")
        return held, path

    def _receive_chain(self, hub: str) -> Optional[tuple[str, int, bool, list[str]]]:
        """Walk back from a hub's fromBufferDriver to the driver that reads the link.

        Returns (driver, bytes per read, F´ framing on the path, components) when the whole path is synchronous
        and passes through a FrameAccumulator, which releases every complete frame of a read in one call.
        """
        frontier = list(self.dep.connections_into(hub, "fromBufferDriver"))
        accumulator, fprime, path, seen = False, False, [], set()
        while frontier:
            c = frontier.pop(0)
            src = self.dep.instances.get(c.src)
            if c.dst_kind not in ("sync", "guarded") or src is None or c.src in seen:
                return None
            seen.add(c.src)
            path.append(src.short)
            fprime = fprime or src.component == "Svc.FprimeDeframer"
            if src.component == "Svc.FrameAccumulator":
                accumulator, inputs = True, ["dataIn"]
            else:
                inputs = [p for p, fw in src.settings.get("buffer_forwards", {}).items() if c.src_port in fw]
            upstream = [u for p in inputs for u in self.dep.connections_into(src.name, p)]
            if not upstream:
                read = self.allocation_request(src.name)[0] if accumulator else None
                return (src.name, read, fprime, path) if read else None
            frontier = upstream[:1]
        return None

    def link_fanout(self) -> None:
        """Q006: one link read can release more hub messages than an assert-on-full queue holds."""
        size_store = self.dep.constants.get("FwSizeStoreType.SIZE", 4)
        for hub in self.dep.by_component("Svc.GenericHub"):
            chain = self._receive_chain(hub.name)
            if chain is None:
                continue
            driver, read, fprime, path = chain
            framing = (self.dep.constants.get("Svc.FprimeProtocol.FrameHeader.SIZE", 8)
                       + self.dep.constants.get("Svc.FprimeProtocol.FrameTrailer.SIZE", 4)) if fprime else 0
            overhead = framing + 4 + 4 + size_store  # hub type, port, data size
            frames: dict[str, list[tuple[str, int]]] = defaultdict(list)
            for c in self.dep.connections_from(hub.name, "serialOut"):
                node = self.dep.instances.get(c.dst)
                if node is None or c.dst_kind != "async" or c.queue_full != "assert" or not node.queue_size:
                    continue
                ap = next((p for p in node.async_ports if p.name == c.dst_port), None)
                if ap is not None and ap.msg_size is not None:
                    frames[c.dst].append((c.dst_port, overhead + ap.msg_size))
            for name, ports in sorted(frames.items()):
                node = self.dep.instances[name]
                smallest = min(f for _, f in ports)
                n = (read + smallest - 1) // smallest  # a partial frame left from the previous read completes too
                if n <= node.queue_size:
                    continue
                via = ", ".join(sorted({p for p, _ in ports}))
                self.find("Q006", "warning", "queue", name, "One link read can release more messages than the queue holds",
                          f"{driver} reads up to {read} B at a time and {hub.short} turns every complete frame into a "
                          f"call on {name} ({via}, assert when full). Frames for it are at least {smallest} B, so one "
                          f"read can carry {n} of them, but its queue holds {node.queue_size}.",
                          current=node.queue_size, suggested=nice(n * self.opts.margin), unit="msgs",
                          rationale=f"Reachable only when that many of these messages are backlogged on the link, e.g. the "
                                    f"sender's queue flushing after an outage or the reading thread being starved; check it "
                                    f"against how often the sender produces them. Frame = {framing} framing + "
                                    f"{4 + 4 + size_store} hub header + port arguments; path: {' <- '.join(path)}. "
                                    f"Deepen the queue or make {via} drop when full.")

    def pool_fed_queues(self) -> None:
        """Q005: an assert-on-full queue that a pool's buffers can reach in larger numbers than the queue holds.

        A producer keeps allocating until its pool runs dry, which fails safely (the allocation returns an
        empty buffer). If the pool holds more buffers than a downstream queue, the queue asserts first.
        """
        # One message queue serves all of an instance's async ports, so pools are summed per instance.
        reaching: dict[str, dict[str, int]] = defaultdict(dict)
        ports: dict[str, set[str]] = defaultdict(set)
        for pool in self.dep.pools:
            count = sum(b.count or 0 for b in pool.bins)
            if not count or any(b.count is None for b in pool.bins):
                continue
            for a in pool.allocators:
                for c, node in self.buffer_path(a, pool.instance, strict=True):
                    if c.dst_kind == "async" and c.queue_full == "assert" and node.queue_size:
                        reaching[node.name][pool.instance] = count
                        ports[node.name].add(c.dst_port)
        for name, pools in sorted(reaching.items()):
            node = self.dep.instances[name]
            total = sum(pools.values())
            if total <= node.queue_size:
                continue
            who = ", ".join(f"{p} ({n})" for p, n in sorted(pools.items()))
            via = ", ".join(sorted(ports[name]))
            self.find("Q005", "warning", "queue", name, "Queue can overflow before its buffer pool runs out",
                      f"Up to {total} buffers from {who} can be queued on {name} ({via}, assert when full), "
                      f"but its queue holds {node.queue_size}. If {node.short} falls behind, the queue overflows "
                      f"while the pools still have buffers, instead of the allocation failing safely.",
                      current=node.queue_size, suggested=nice(total), unit="msgs",
                      rationale=f"Make the queue at least as deep as the buffers that can reach it ({total}), shrink the "
                                f"pools, or make {via} drop when full.")

    def buffer_pools(self) -> None:
        max_bins = self.const("BUFFERMGR_MAX_NUM_BINS")
        for pool in self.dep.pools:
            g = self.group_of(pool.instance)
            bins = pool.bins
            sizes = [b.size for b in bins]
            total_mem = sum((b.size or 0) * (b.count or 0) + BUFFER_STRUCT_OVERHEAD * (b.count or 0) for b in bins)
            for n in pool.notes:
                self.find("B000", "info", "buffer", pool.instance, "Buffer bins not fully understood", n)
            if max_bins is not None and len(bins) > max_bins:
                self.find("B009", "error", "buffer", pool.instance, "More bins than BUFFERMGR_MAX_NUM_BINS",
                          f"{len(bins)} bins configured, BUFFERMGR_MAX_NUM_BINS is {max_bins}.", current=len(bins), suggested=max_bins)
            known = [s for s in sizes if s is not None]
            if known != sorted(known):
                self.find("B002", "warning", "buffer", pool.instance, "Bins not in ascending size order",
                          "BufferManager hands out the first free buffer that fits, scanning bins in order, so small requests will "
                          "consume large buffers. Order bins from smallest to largest.",
                          current=" / ".join(str(s) for s in sizes))
            requests: dict[str, tuple[Optional[int], str]] = {a: self.allocation_request(a) for a in pool.allocators}
            held: dict[str, tuple[int, list[str]]] = {a: self.buffers_held(a, pool.instance) for a in pool.allocators}
            too_big: list[tuple[str, int, str]] = []
            for a, (req, why) in requests.items():
                if req is None:
                    total_bufs = sum(b.count or 0 for b in bins)
                    if held[a][0] > total_bufs:
                        self.find("B003", "info", "buffer", pool.instance, "Client may exhaust the pool (worst case)",
                                  f"{a} can hold up to ~{held[a][0]} buffers in flight ({', '.join(held[a][1])}) and {pool.instance} "
                                  f"has {total_bufs}. This bound assumes every queue on the path fills with these buffers.",
                                  current=total_bufs, suggested=nice(held[a][0] * self.opts.margin), unit="buffers", scope=[a])
                    self.find("B005", "info", "buffer", pool.instance, "Allocation size unknown",
                              f"{a} allocates from {pool.instance} but its request size is not modelled ({why}). "
                              f"The largest bin ({max(known) if known else '?'} B) caps the size it can get.",
                              hint=alloc_hint(a, max(known) if known else None), scope=[a])
                    continue
                fits = sum(b.count or 0 for b in bins if b.size is not None and b.size >= req)
                if fits == 0:
                    too_big.append((a, req, why))
                elif held[a][0] > fits:
                    self.find("B003", "warning", "buffer", pool.instance, "Client may exhaust buffers that fit it",
                              f"{a} can hold up to ~{held[a][0]} buffers in flight ({', '.join(held[a][1])}) but only {fits} "
                              f"buffers ≥ {req} B exist in {pool.instance}.",
                              current=fits, suggested=nice(held[a][0] * self.opts.margin), unit="buffers",
                              rationale="Worst-case: every queue on the buffer's path is full of this client's buffers.", scope=[a])
            if too_big:
                biggest = max(r for _, r, _ in too_big)
                who = ", ".join(f"{a} ({r} B)" for a, r, _ in too_big)
                self.find("B001", "error", "buffer", pool.instance, "No bin large enough for a client",
                          f"The largest bin in {pool.instance} is {max(known) if known else 0} B but {who} request more: "
                          f"these allocations will fail (NoBuffs).",
                          current=max(known) if known else 0, suggested=round_bytes(biggest), unit="B",
                          rationale="; ".join(f"{a.split('.')[-1]}: {w}" for a, _, w in too_big), scope=[a for a, _, _ in too_big])
            # Telemetry
            tel_hi = tel_no = tel_empty = None
            if self.tel:
                tel_hi = self.tel.max_scalar(pool.instance, "HiBuffs")
                tel_no = self.tel.max_scalar(pool.instance, "NoBuffs")
                tel_empty = self.tel.max_scalar(pool.instance, "EmptyBuffs")
            total = sum(b.count or 0 for b in bins)
            static_need = sum(h for h, _ in held.values()) if held else None
            all_known = bool(requests) and all(r is not None for r, _ in requests.values())
            max_req = max((r for r, _ in requests.values() if r is not None), default=None)
            needed: Optional[float] = static_need
            evidence = "static"
            if tel_hi is not None:
                needed = float(tel_hi)
                evidence = "telemetry"
            sugg_count = nice(needed * self.opts.margin) if needed else None
            sugg_size = round_bytes(max_req) if (all_known and max_req) else None
            sugg_mem = (sugg_count * (sugg_size + BUFFER_STRUCT_OVERHEAD)) if (sugg_count and sugg_size) else None
            status = "ok"
            if any(f.rule in ("B001", "B003") and f.target == pool.instance for f in self.r.findings):
                status = "low"
            if tel_no or tel_empty:
                status = "low"
            elif sugg_mem is not None and total_mem - sugg_mem >= WASTE_THRESHOLD and (evidence == "telemetry" or (sizes and max(known) > 2 * sugg_size)):
                status = "high"
            basis = (f"telemetry HiBuffs max {tel_hi}" if tel_hi is not None else
                     ("in-flight bound: " + "; ".join(f"{a.split('.')[-1]}: {' + '.join(h[1])}" for a, h in held.items())) if held else "no allocators connected")
            self.item(
                category="buffer-pool", target=pool.instance, label=f"{pool.instance} buffers", current=total,
                needed=needed, suggested=sugg_count, unit="buffers", basis=basis, status=status,
                memory_current=total_mem, memory_suggested=sugg_mem, observed=tel_hi, group=g,
                extra={
                    "bins": [{"size": b.size, "count": b.count, "size_expr": b.size_expr, "count_expr": b.count_expr} for b in bins],
                    "requests": {a: {"size": r, "basis": w, "held": held[a][0], "path": held[a][1]} for a, (r, w) in requests.items()},
                    "returners": pool.returners, "suggested_bin_size": sugg_size,
                },
            )
            self.mem(g, "buffer pools", pool.instance, total_mem, sugg_mem)
            for i, b in enumerate(bins):
                used_by = [a for a, (r, _) in requests.items() if r is not None and b.size is not None and r <= b.size]
                self.item(category="buffer-bin", target=pool.instance, label=f"bin {i}: {b.size} B × {b.count}",
                          current=b.count, needed=None, suggested=None, unit="buffers",
                          basis=f"fits requests of {', '.join(x.split('.')[-1] for x in used_by) or 'no known client'}",
                          memory_current=(b.size or 0) * (b.count or 0), group=g, extra={"size": b.size, "index": i})
            if all_known and max_req and known:
                oversized = [(i, b) for i, b in enumerate(bins) if b.size and b.size > 2 * max(max_req, 1) and b.size >= round_bytes(max_req) * 2]
                if oversized:
                    waste = sum((b.size - round_bytes(max_req)) * (b.count or 0) for _, b in oversized)
                    if waste >= WASTE_THRESHOLD:
                        self.find("B004", "info", "buffer", pool.instance, "Bins much larger than any request",
                                  f"The largest request from {', '.join(a.split('.')[-1] for a in requests)} is {max_req} B, but "
                                  + ", ".join(f"bin {i} holds {b.count} × {b.size} B" for i, b in oversized)
                                  + f". Sizing those bins to {round_bytes(max_req)} B would save ~{_kb(waste)}.",
                                  current=max(known), suggested=round_bytes(max_req), unit="B",
                                  rationale="; ".join(f"{a.split('.')[-1]}: {w}" for a, (_, w) in requests.items()))
            if tel_no:
                cause = (" Some clients request more than the largest bin (see B001), so these failures are about size, not count."
                         if too_big else " Add buffers to the bins its clients use.")
                self.find("B006", "error", "buffer", pool.instance, "Allocation failures observed",
                          f"Telemetry {pool.instance}.NoBuffs reached {tel_no}: requests found no free buffer large enough." + cause,
                          current=total, suggested=None if too_big else max(total + 1, sugg_count or 0), unit="buffers", evidence="telemetry")
            if tel_empty:
                self.find("B006", "error", "buffer", pool.instance, "Empty-buffer requests observed",
                          f"Telemetry {pool.instance}.EmptyBuffs reached {tel_empty}.", evidence="telemetry")
            if tel_hi is not None and total:
                if tel_hi >= 0.9 * total:
                    self.find("B007", "warning", "buffer", pool.instance, "Buffer pool nearly exhausted",
                              f"High-water mark {tel_hi} of {total} buffers ({100 * tel_hi / total:.0f}%).",
                              current=total, suggested=sugg_count, unit="buffers", evidence="telemetry")
                elif sugg_count is not None and sugg_count <= total / 2 and status == "high":
                    self.find("B008", "info", "buffer", pool.instance, "Buffer pool larger than observed use",
                              f"High-water mark {tel_hi} of {total} buffers. {sugg_count} buffers (margin {self.opts.margin}) would do"
                              + (f", saving ~{_kb(total_mem - sugg_mem)}." if sugg_mem else "."),
                              current=total, suggested=sugg_count, unit="buffers", evidence="telemetry")

    # ------------------------------------------------------------------ ComQueue
    def comqueues(self) -> None:
        com = self.const("FW_COM_BUFFER_MAX_SIZE", 512) or 512
        for cq in self.dep.comqueues:
            g = self.group_of(cq.instance)
            for n in cq.notes:
                self.find("C000", "info", "comqueue", cq.instance, "ComQueue table not fully understood", n)
            depth_tel = self.tel.get(cq.instance, "comQueueDepth") if self.tel else None
            bdepth_tel = self.tel.get(cq.instance, "buffQueueDepth") if self.tel else None
            managed = (self.tel.get(cq.instance, "comManagedDropped"), self.tel.get(cq.instance, "buffManagedDropped")) if self.tel else (None, None)
            for e in cq.entries:
                label = f"{cq.instance} {e.port}[{e.port_index}]"
                entry = [f"{e.port}[{e.port_index}]"]
                srcs = ", ".join(s.split(".")[-1] for s in e.sources) or "unconnected"
                is_buf = e.port == "bufferQueueIn"
                entry_size = FW_BUFFER_SIZE if is_buf else com + COM_ENTRY_OVERHEAD
                if e.sources and not e.depth:
                    self.find("C002", "error", "comqueue", cq.instance, "Connected ComQueue port has no depth",
                              f"{label} (from {srcs}) has depth {e.depth or 0} in the QueueConfigurationTable; everything sent to it is dropped.",
                              current=e.depth or 0, scope=entry)
                if not e.sources and e.depth:
                    self.find("C003", "info", "comqueue", cq.instance, "Depth configured for an unconnected port",
                              f"{label} has depth {e.depth} but nothing is connected; it reserves ~{_kb(e.depth * entry_size)}.", scope=entry)
                burst, why = (0, "unconnected")
                for s in e.sources:
                    b, w = self.com_source_burst(s) if not is_buf else (1, "one file packet in flight (FileDownlink waits for return)")
                    burst += b
                    why = w
                cycles = self.opts.burst_cycles
                static_need = burst * cycles if burst else None
                observed = None
                arr = bdepth_tel if is_buf else depth_tel
                if arr is not None and isinstance(arr.max, list) and e.port_index < len(arr.max):
                    observed = arr.max[e.port_index]
                needed = max([v for v in (static_need, observed) if v is not None], default=None)
                sugg = nice(needed * self.opts.margin) if needed else None
                status = "ok"
                if e.depth is not None and needed is not None and e.depth < needed:
                    status = "low"
                elif sugg and e.depth and e.depth >= 4 * sugg and (e.depth - sugg) * entry_size >= WASTE_THRESHOLD:
                    status = "high"
                basis = f"{srcs}: {why}; × {cycles} cycles of backlog" if static_need else why
                if observed is not None:
                    basis += f"; telemetry max depth {observed}"
                self.item(category="comqueue", target=cq.instance, label=label, current=e.depth, needed=needed, suggested=sugg,
                          unit="entries", basis=basis, status=status, memory_current=(e.depth or 0) * entry_size,
                          memory_suggested=(sugg * entry_size if sugg else None), observed=observed, group=g,
                          extra={"priority": e.priority, "sources": e.sources, "entry_size": entry_size, "index": e.index})
                self.mem(g, "com queues", f"{cq.instance}[{e.index}]", (e.depth or 0) * entry_size, sugg * entry_size if sugg else None)
                if status == "low":
                    self.find("C001", "warning", "comqueue", cq.instance, "ComQueue entry shallower than expected burst",
                              f"{label} (from {srcs}) has depth {e.depth}; expected backlog is ~{needed:g}.",
                              current=e.depth, suggested=sugg, unit="entries", rationale=basis,
                              evidence="telemetry" if observed is not None and observed >= (static_need or 0) else "static", scope=entry)
                elif status == "high":
                    self.find("C004", "info", "comqueue", cq.instance, "ComQueue entry much deeper than needed",
                              f"{label} (from {srcs}) has depth {e.depth} × ~{entry_size} B; ~{needed:g} expected. "
                              f"Depth {sugg} would save ~{_kb((e.depth - sugg) * entry_size)}.",
                              current=e.depth, suggested=sugg, unit="entries", rationale=basis, scope=entry)
                if observed is not None and e.depth and observed >= 0.9 * e.depth:
                    self.find("C005", "warning", "comqueue", cq.instance, "ComQueue entry nearly full in telemetry",
                              f"{label} reached depth {observed} of {e.depth}.", current=e.depth, suggested=sugg, evidence="telemetry", scope=entry)
                drops = managed[1 if is_buf else 0]
                if drops is not None and isinstance(drops.max, list) and e.port_index < len(drops.max) and drops.max[e.port_index]:
                    self.find("C006", "error", "comqueue", cq.instance, "ComQueue entry overflowed",
                              f"{label} dropped {drops.max[e.port_index]} item(s) (telemetry {'buff' if is_buf else 'com'}ManagedDropped).",
                              current=e.depth, suggested=sugg, evidence="telemetry", scope=entry)

    # ------------------------------------------------------------------ tables
    def table(self, key: str, needed: int, what: str, owner_present: bool, low_sev: str, rule: str, oversize_rule: Optional[str] = None,
              entry_bytes: int = 0, copies: int = 1) -> None:
        cur = self.dep.config.get(key)
        if not owner_present or cur is None:
            return
        sugg = nice(max(needed, 1) * self.opts.margin)
        status = "ok"
        if cur < needed:
            status = "low"
        elif entry_bytes and cur >= 1.5 * sugg and (cur - sugg) * entry_bytes * copies >= 4 * WASTE_THRESHOLD:
            status = "high"
        elif cur >= 3 * sugg and cur - sugg >= 20:
            status = "high"
        self.item(category="table", target=key, label=key, current=cur, needed=needed, suggested=sugg, unit="entries", basis=what,
                  status=status, memory_current=cur * entry_bytes * copies if entry_bytes else None,
                  memory_suggested=sugg * entry_bytes * copies if entry_bytes else None, group="config",
                  extra={"source": self.dep.config_sources.get(key)})
        if status == "low":
            self.find(rule, low_sev, "table", key, f"{key} too small", f"{key} = {cur}, but the deployment has {needed} ({what}).",
                      current=cur, suggested=sugg, unit="entries", rationale=what)
        elif status == "high" and oversize_rule:
            saving = f" Saves ~{_kb((cur - sugg) * entry_bytes * copies)}." if entry_bytes else ""
            self.find(oversize_rule, "info", "table", key, f"{key} much larger than needed",
                      f"{key} = {cur} for {needed} ({what}).{saving}", current=cur, suggested=sugg, unit="entries", rationale=what)

    def tables(self) -> None:
        insts = self.dep.instances.values()
        opcodes = sum(i.n_commands for i in insts)
        channels = sum(i.n_channels for i in insts)
        params = sum(i.n_params for i in insts)
        has = lambda comp: bool(self.dep.by_component(comp))  # noqa: E731
        self.table("CMD_DISPATCHER_DISPATCH_TABLE_SIZE", opcodes, f"{opcodes} command opcodes", has("Svc.CommandDispatcher"), "error", "T001", "T001")
        sources = sum(len(self.dep.connections_into(c.name, "seqCmdBuff")) for c in self.dep.by_component("Svc.CommandDispatcher"))
        self.table("CMD_DISPATCHER_SEQUENCER_TABLE_SIZE", sources, f"{sources} command sources on seqCmdBuff", has("Svc.CommandDispatcher"), "warning", "T002")
        tlm_entry = (self.const("FW_TLM_BUFFER_MAX_SIZE", 0) or 0) + TLM_ENTRY_OVERHEAD
        self.table("TLMCHAN_HASH_BUCKETS", channels, f"{channels} telemetry channels", has("Svc.TlmChan"), "error", "T003", "T003",
                   entry_bytes=tlm_entry, copies=2)
        per_run = self.dep.config.get("TLMCHAN_MAX_ENTRIES_PER_RUN")
        if has("Svc.TlmChan") and per_run is not None and per_run < channels:
            self.find("T003", "warning", "table", "TLMCHAN_MAX_ENTRIES_PER_RUN", "TlmChan may defer channels",
                      f"TLMCHAN_MAX_ENTRIES_PER_RUN = {per_run} < {channels} channels: when everything updates, extra samples are dropped each run.",
                      current=per_run, suggested=channels)
        self.table("PRMDB_NUM_DB_ENTRIES", params, f"{params} parameters", has("Svc.PrmDb"), "error", "T004", "T004",
                   entry_bytes=(self.const("FW_PARAM_BUFFER_MAX_SIZE", 0) or 0) + PRM_ENTRY_OVERHEAD, copies=self.prmdb_copies())
        # Framework buffer maxima vs largest serialized payloads
        checks = [
            ("FW_CMD_ARG_BUFFER_MAX_SIZE", "max_command_args", "command arguments"),
            ("FW_LOG_BUFFER_MAX_SIZE", "max_event_args", "event arguments"),
            ("FW_TLM_BUFFER_MAX_SIZE", "max_channel_size", "telemetry channel value"),
            ("FW_PARAM_BUFFER_MAX_SIZE", "max_param_size", "parameter value"),
        ]
        for key, attr, what in checks:
            cap = self.dep.constants.get(key)
            if cap is None:
                continue
            biggest = max(insts, key=lambda i: getattr(i, attr), default=None)
            need = getattr(biggest, attr) if biggest else 0
            self.item(category="table", target=key, label=key, current=cap, needed=need, suggested=None, unit="B",
                      basis=f"largest serialized {what}: {need} B ({biggest.name if biggest and need else '-'})",
                      status="low" if need > cap else "ok", group="config", extra={"source": self.dep.config_sources.get(key)})
            if need > cap:
                self.find("T005", "error", "table", key, f"{key} smaller than a {what}",
                          f"{biggest.name} has {what} of {need} B but {key} is {cap} B.", current=cap, suggested=need, unit="B")

    # ------------------------------------------------------------------ static (baremetal) components
    def static_components(self) -> None:
        self.static_memory()
        self.static_tlm_packets()
        self.static_param_store()

    def static_memory(self) -> None:
        """Svc.StaticMemory: one fixed block per allocate port index; allocating twice or too much asserts."""
        block = self.const("STATIC_MEMORY_ALLOCATION_SIZE")
        for inst in self.dep.by_component("Svc.StaticMemory"):
            n = self.const("StaticMemoryAllocations")
            used: dict[int, list[str]] = {}
            for c in self.dep.connections_into(inst.name, "bufferAllocate"):
                used.setdefault(c.dst_index or 0, []).append(c.src)
            if n is not None:
                for idx in sorted(used):
                    if idx >= n:
                        self.find("M001", "error", "memory", inst.name, "StaticMemory port index out of range",
                                  f"{', '.join(used[idx])} allocate from {inst.short}.bufferAllocate[{idx}] but StaticMemoryAllocations is {n}.",
                                  current=n, suggested=idx + 1)
            for idx, clients in sorted(used.items()):
                if len(clients) > 1:
                    self.find("M002", "error", "memory", inst.name, "StaticMemory block shared by several clients",
                              f"{', '.join(clients)} all allocate from {inst.short}.bufferAllocate[{idx}]. Each index holds a single block and "
                              f"a second allocation before the first is returned asserts.")
            reqs = {client: self.allocation_request(client) for clients in used.values() for client in clients}
            for client, (size, why) in reqs.items():
                if block is not None and size is not None and size > block:
                    self.find("M003", "error", "memory", inst.name, "Request larger than the StaticMemory block",
                              f"{client} requests {size} B ({why}) but STATIC_MEMORY_ALLOCATION_SIZE is {block} B; the allocation asserts.",
                              current=block, suggested=round_bytes(size, 8), unit="B")
                elif size is None:
                    self.find("M004", "info", "memory", inst.name, "StaticMemory request size unknown",
                              f"{client} allocates from {inst.short} but its request size is not modelled ({why}); "
                              f"the block is {block if block is not None else '?'} B.",
                              hint=alloc_hint(client, block))
            total = (block or 0) * (n if n is not None else len(used))
            largest = max((s for s, _ in reqs.values() if s), default=None)
            sugg = round_bytes(largest, 8) if largest else None
            status = "ok"
            if block is not None and sugg and block > 4 * sugg and (block - sugg) * max(len(used), 1) >= WASTE_THRESHOLD:
                status = "high"
                self.find("M005", "info", "memory", inst.name, "StaticMemory blocks larger than any request",
                          f"Largest request is {largest} B but each of the {n} blocks is {block} B. {sugg} B blocks would save "
                          f"~{_kb((block - sugg) * (n or len(used)))}.", current=block, suggested=sugg, unit="B")
            unused = (n or 0) - len(used)
            if n is not None and unused > 0:
                self.find("M006", "info", "memory", inst.name, "Unused StaticMemory blocks",
                          f"StaticMemoryAllocations is {n} but only {len(used)} index(es) are connected; {unused} block(s) "
                          f"({_kb(unused * (block or 0))}) are never used.", current=n, suggested=len(used), unit="blocks")
            self.item(category="static-memory", target=inst.name, label=f"{inst.name} blocks", current=n, needed=len(used) or None,
                      suggested=len(used) or None, unit="blocks",
                      basis=f"{len(used)} connected index(es), block {block} B; largest request {largest if largest else 'unknown'} B",
                      status=status, memory_current=total, memory_suggested=(sugg * len(used)) if sugg else None, group=inst.group,
                      extra={"block": block, "clients": {c: {"size": s, "basis": w} for c, (s, w) in reqs.items()}})
            self.mem(inst.group, "static memory", inst.name, total, (sugg * len(used)) if sugg else None)

    def static_tlm_packets(self) -> None:
        """Packetized telemetry must fit one Fw::ComBuffer (FW_COM_BUFFER_MAX_SIZE); the packetizers assert on overflow."""
        cap = self.const("FW_COM_BUFFER_MAX_SIZE")
        packetizers = self.dep.by_component("Svc.TlmPacketizer", "Samd21.StaticTlmPacketizer")
        if cap is None or not self.dep.tlm_packets or not packetizers:
            return
        for pkt in self.dep.tlm_packets:
            target = f"{pkt['set']}.{pkt['name']}"
            self.item(category="tlm-packet", target=target, label=f"telemetry packet {pkt['name']}", current=cap, needed=pkt["size"],
                      suggested=None, unit="B", basis=f"{pkt['channels']} channels, header + values = {pkt['size']} B of {cap} B",
                      status="low" if pkt["size"] > cap else "ok", group=packetizers[0].group)
            if pkt["size"] > cap:
                self.find("M007", "error", "memory", target, "Telemetry packet larger than a ComBuffer",
                          f"Packet {pkt['name']} serializes to {pkt['size']} B ({pkt['channels']} channels) but FW_COM_BUFFER_MAX_SIZE is {cap} B; "
                          f"the packetizer asserts when it sends it.", current=cap, suggested=round_bytes(pkt["size"], 8), unit="B")
            elif pkt["size"] > 0.9 * cap:
                self.find("M008", "warning", "memory", target, "Telemetry packet nearly fills a ComBuffer",
                          f"Packet {pkt['name']} is {pkt['size']} B of {cap} B ({100 * pkt['size'] / cap:.0f}%); adding a channel will overflow it.",
                          current=pkt["size"], unit="B")
        n_ports = self.const("Samd21.StaticTlmPacketizerConfig.NUM_TLM_PACKETS")
        static = [i for i in packetizers if i.component == "Samd21.StaticTlmPacketizer"]
        if n_ports is not None and static:
            biggest = max(self.dep.tlm_packet_sets.values(), default=0)
            if biggest > n_ports:
                self.find("M009", "error", "memory", static[0].name, "More telemetry packets than pktSendIn ports",
                          f"The packet set has {biggest} packets but NUM_TLM_PACKETS is {n_ports}.", current=n_ports, suggested=biggest)

    def static_param_store(self) -> None:
        """Samd21.StaticPrmDb: parameters are split into fixed-size records stored in a fixed number of slots."""
        v = self.const("Samd21.StaticPrmDbConfig.RECORD_VALUE_SIZE")
        slots = self.const("STORE_RECORDS")
        dbs = self.dep.by_component("Samd21.StaticPrmDb")
        sizes = sorted((s for i in self.dep.instances.values() for s in i.param_sizes if s), reverse=True)
        if not dbs or v is None or slots is None or not sizes:
            return

        def records_for(vv: int) -> int:
            return sum(-(-(s if s <= vv else s + 2) // vv) for s in sizes)

        records, record_bytes, biggest = records_for(v), v + 4, sizes[0]
        max_records = 32
        sugg = nice(records * self.opts.margin)
        status = "low" if records > slots else ("high" if slots >= 4 * max(sugg, 1) and (slots - sugg) * record_bytes >= WASTE_THRESHOLD else "ok")
        self.item(category="table", target="STORE_RECORDS", label="STORE_RECORDS", current=slots, needed=records, suggested=sugg,
                  unit="records", basis=f"{len(sizes)} parameters in {records} records of {record_bytes} B (value size {v})",
                  status=status, memory_current=slots * record_bytes, memory_suggested=sugg * record_bytes, group=dbs[0].group)
        if records > slots:
            self.find("M010", "error", "memory", "STORE_RECORDS", "Parameters do not fit the StaticPrmDb store",
                      f"{len(sizes)} parameters need {records} records of {record_bytes} B but STORE_RECORDS is {slots}; the build fails.",
                      current=slots, suggested=sugg, unit="records")
        elif records > 0.9 * slots:
            self.find("M011", "warning", "memory", "STORE_RECORDS", "StaticPrmDb store nearly full",
                      f"{records} of {slots} record slots are used ({100 * records / slots:.0f}%).", current=slots, suggested=sugg, unit="records")
        if biggest > max_records * v - 2:
            self.find("M012", "error", "memory", "RECORD_VALUE_SIZE", "Parameter too large for StaticPrmDb",
                      f"The largest parameter is {biggest} B but at most {max_records} records fit one parameter ({max_records * v - 2} B at value size {v}).",
                      current=v, suggested=-(-(biggest + 2) // max_records), unit="B")
        best = min(range(1, 129), key=lambda vv: records_for(vv) * (vv + 4))
        best_bytes, cur_bytes = records_for(best) * (best + 4), records * record_bytes
        if best != v and cur_bytes - best_bytes >= 256 and best_bytes <= 0.8 * cur_bytes:
            self.find("M013", "info", "memory", "RECORD_VALUE_SIZE", "A different record value size stores the parameters in less space",
                      f"With value size {best} the parameters need {best_bytes} B of store instead of {cur_bytes} B. "
                      f"Changing it re-keys every stored record, so save again after changing it.", current=v, suggested=best)

    # ------------------------------------------------------------------ rate groups
    def _infer_base_rate(self) -> Optional[float]:
        """Driver tick implied by rate group names like rg64Hz (named rate x divider), if they all agree."""
        bases = set()
        for rg in self.dep.rate_groups:
            m = _NAME_HZ.search(rg.instance.rsplit(".", 1)[-1])
            if m and rg.divider:
                bases.add(round(float(m.group(1)) * rg.divider, 6))
        return bases.pop() if len(bases) == 1 else None

    def rate_groups(self) -> None:
        base = self.opts.base_rate_hz
        inferred = False
        if not base:
            base = self._infer_base_rate()
            inferred = bool(base)
        self.dep.base_rate_hz = base if base else 1.0
        self.dep.base_rate_assumed = not base
        self.dep.base_rate_inferred = inferred
        for rg in self.dep.rate_groups:
            if rg.divider:
                rg.rate_hz = self.dep.base_rate_hz / rg.divider
        inverted = self.priority_inverted()
        active = [rg for rg in self.dep.rate_groups if rg.component == "Svc.ActiveRateGroup" and rg.rate_hz and rg.priority is not None]
        for a in active:
            if inverted:
                slower = [b for b in active if a.rate_hz > b.rate_hz and a.priority > b.priority]
            else:
                slower = [b for b in active if a.rate_hz > b.rate_hz and a.priority < b.priority]
            if slower:
                top = min(b.priority for b in slower) - 1 if inverted else max(b.priority for b in slower) + 1
                names = ", ".join(f"{b.instance} ({_hz(b.rate_hz)}, priority {b.priority})" for b in slower)
                self.find("R001", "warning", "rategroup", a.instance, "Rate-monotonic priority violation",
                          f"{a.instance} runs at {_hz(a.rate_hz)} with priority {a.priority}, below slower rate group(s) {names}. "
                          f"Faster rate groups should have higher priority"
                          + (" (lower number = higher priority on this toolchain)." if inverted else "."),
                          current=a.priority, suggested=top)
            tied = [b for b in active if a.rate_hz > b.rate_hz and a.priority == b.priority
                    and self.dep.instances[a.instance].cpu == self.dep.instances[b.instance].cpu]
            if tied and not slower:
                top = a.priority - 1 if inverted else a.priority + 1
                names = ", ".join(f"{b.instance} ({_hz(b.rate_hz)})" for b in tied)
                self.find("R001", "warning", "rategroup", a.instance, "Rate groups share a priority",
                          f"{a.instance} runs at {_hz(a.rate_hz)} with the same priority ({a.priority}) as slower rate "
                          f"group(s) {names} on the same core, so a long slower cycle can delay its tick until the "
                          f"time slice ends. Faster rate groups should have higher priority"
                          + (" (lower number = higher priority on this toolchain)." if inverted else "."),
                          current=a.priority, suggested=top)
        if not self.tel:
            return
        for rg in self.dep.rate_groups:
            slips = self.tel.max_scalar(rg.instance, "RgCycleSlips")
            maxt = self.tel.max_scalar(rg.instance, "RgMaxTime")
            if slips:
                self.find("R002", "error", "rategroup", rg.instance, "Rate group cycle slips observed",
                          f"Telemetry {rg.instance}.RgCycleSlips reached {slips}: members did not finish before the next cycle.",
                          evidence="telemetry")
            if maxt is not None and rg.rate_hz:
                period_us = 1e6 / rg.rate_hz
                if maxt >= 0.8 * period_us:
                    sev = "warning" if maxt < period_us else "error"
                    self.find("R003", sev, "rategroup", rg.instance, "Rate group close to overrunning",
                              f"RgMaxTime {maxt} µs is {100 * maxt / period_us:.0f}% of the {period_us:.0f} µs period"
                              + (" (period assumes a 1 Hz driver tick; pass --base-rate-hz)" if self.dep.base_rate_assumed else "") + ".",
                              evidence="telemetry")

    def priority_inverted(self) -> bool:
        """True when a lower number is a higher priority (VxWorks, or Linux with Linux-defined priorities)."""
        if self.opts.lower_priority_is_higher is not None:
            return self.opts.lower_priority_is_higher
        return "vxworks" in (self.dep.toolchain or "").lower() or bool(self.dep.config.get("POSIX_THREADS_USE_LINUX_PRIORITIES"))

    def threads(self) -> list[tuple[str, int, Optional[int]]]:
        """(name, priority, cpu) of every thread with a known priority; cpu None means the scheduler picks the core."""
        out = []
        for inst in self.dep.instances.values():
            if inst.kind == "active" and inst.priority is not None:
                out.append((inst.name, inst.priority, inst.cpu))
            t = inst.settings.get("thread")
            if t and t.get("priority") is not None:
                out.append((inst.name, t["priority"], t.get("cpu")))
        return out

    def task_layout(self) -> None:
        """R004: a thread that can preempt or delay a rate group pinned to a core."""
        inverted = self.priority_inverted()

        def above(p: int, q: int) -> bool:
            return p < q if inverted else p > q

        rgs = {rg.instance: rg for rg in self.dep.rate_groups if rg.component == "Svc.ActiveRateGroup" and rg.priority is not None}
        threads = self.threads()
        for name, rg in sorted(rgs.items()):
            inst = self.dep.instances.get(name)
            if inst is None or inst.cpu is None:
                continue
            higher, equal = [], []
            for other, prio, cpu in threads:
                if other == name or (cpu is not None and cpu != inst.cpu):
                    continue
                if other in rgs:
                    continue  # rate groups against each other are R001's job
                where = f"core {cpu}" if cpu is not None else "any core"
                if above(prio, rg.priority):
                    higher.append(f"{other} (priority {prio}, {where})")
                elif prio == rg.priority:
                    equal.append(f"{other} (priority {prio}, {where})")
            if not higher and not equal:
                continue
            hz = f" {_hz(rg.rate_hz)}" if rg.rate_hz else ""
            order = "lower number = higher priority" if inverted else "higher number = higher priority"
            if higher:
                self.find("R004", "warning", "rategroup", name, "Thread can preempt a rate group on its core",
                          f"{name} ({hz.strip() or 'rate group'}, priority {rg.priority}, core {inst.cpu}) can be preempted by "
                          f"{', '.join(higher)}. Time spent in those threads counts against the{hz} cycle and can cause cycle slips.",
                          current=rg.priority, rationale=f"Priorities compared with {order}. Move the threads to another core, "
                                                         f"lower their priority, or account for their worst-case run time in the cycle budget.")
            else:
                self.find("R004", "info", "rategroup", name, "Thread shares a rate group's core and priority",
                          f"{name} (priority {rg.priority}, core {inst.cpu}) shares its priority with {', '.join(equal)}; "
                          f"a tick can wait until that thread blocks or its time slice ends.",
                          current=rg.priority, rationale=f"Priorities compared with {order}.")

    def task_table(self) -> None:
        """Every thread in the deployment (active components and driver read threads), highest priority first."""
        inverted = self.priority_inverted()
        rgs = {rg.instance: rg for rg in self.dep.rate_groups}
        driven_by: dict[str, list[str]] = defaultdict(list)
        for rg in self.dep.rate_groups:
            for member, _port in rg.members:
                if rg.instance not in driven_by[member]:
                    driven_by[member].append(rg.instance)
        tasks = []
        for inst in self.dep.instances.values():
            thread = inst.settings.get("thread")
            if inst.kind == "active":
                prio, cpu, kind = inst.priority, inst.cpu, "active component"
            elif thread:
                prio, cpu, kind = thread.get("priority"), thread.get("cpu"), "driver thread"
            else:
                continue
            rg = rgs.get(inst.name)
            tasks.append({
                "name": inst.name, "component": inst.component, "kind": kind,
                "priority": prio, "cpu": cpu,
                "stack_size": inst.stack_size if inst.kind == "active" else (thread or {}).get("stack"),
                **{f"stack_{k}": v for k, v in self.r.stacks.get(inst.name, {}).items() if k in ("used", "suggested", "status", "default")},
                "queue_size": inst.queue_size if inst.kind == "active" else None,
                "rate_hz": rg.rate_hz if rg else None, "is_rate_group": rg is not None,
                "driven_by": driven_by.get(inst.name, []),
            })
        # Highest priority first; unknown priorities last, then by name.
        tasks.sort(key=lambda t: (t["priority"] is None, (t["priority"] or 0) * (1 if inverted else -1), t["name"]))
        self.r.tasks = tasks
        self.r.lower_priority_is_higher = inverted

    # ------------------------------------------------------------------ other memory
    # ------------------------------------------------------------------ component memory
    def prmdb_copies(self) -> int:
        """PrmDb keeps an active and a staging database (for file loads) since F´ v4; older code keeps one."""
        root = self.dep.fprime_root
        try:
            text = (Path(root) / "Svc" / "PrmDb" / "PrmDbImpl.hpp").read_text(errors="ignore") if root else ""
        except OSError:
            text = ""
        return 1 if text and "m_stagingDb" not in text else 2

    def component_memory(self) -> None:
        """Fixed storage inside framework components, sized by configuration: tables and internal buffers."""
        for inst in self.dep.by_component("Svc.FrameAccumulator"):
            for args in inst.settings.get("calls", {}).get("configure", []):
                if len(args) > 3 and args[3] in inst.settings.get("resolved_args", {}):
                    self.mem(inst.group, "component buffers", inst.name, inst.settings["resolved_args"][args[3]])
        buckets = self.dep.config.get("TLMCHAN_HASH_BUCKETS")
        for inst in self.dep.by_component("Svc.TlmChan"):
            if buckets:
                per = (self.const("FW_TLM_BUFFER_MAX_SIZE", 0) or 0) + TLM_ENTRY_OVERHEAD
                self.mem(inst.group, "framework tables", inst.name, 2 * buckets * per)
        entries = self.dep.config.get("PRMDB_NUM_DB_ENTRIES")
        if entries:
            per = (self.const("FW_PARAM_BUFFER_MAX_SIZE", 0) or 0) + PRM_ENTRY_OVERHEAD
            for inst in self.dep.by_component("Svc.PrmDb"):
                self.mem(inst.group, "framework tables", inst.name, self.prmdb_copies() * entries * per)
        dispatch = self.dep.config.get("CMD_DISPATCHER_DISPATCH_TABLE_SIZE") or 0
        seq = self.dep.config.get("CMD_DISPATCHER_SEQUENCER_TABLE_SIZE") or 0
        for inst in self.dep.by_component("Svc.CommandDispatcher"):
            self.mem(inst.group, "framework tables", inst.name, dispatch * CMD_DISPATCH_ENTRY + seq * CMD_SEQ_ENTRY)
        com = self.const("FW_COM_BUFFER_MAX_SIZE")
        packets = self.const("Svc.MAX_PACKETIZER_PACKETS", DEFAULT_PACKETIZER_PACKETS)
        channels = self.dep.config.get("MAX_PACKETIZER_CHANNELS", DEFAULT_PACKETIZER_CHANNELS)
        for inst in self.dep.by_component("Svc.TlmPacketizer"):
            if com:
                self.mem(inst.group, "component buffers", inst.name, packets * (com + COM_ENTRY_OVERHEAD + PACKETIZER_PACKET_OVERHEAD))
            self.mem(inst.group, "framework tables", inst.name, channels * PACKETIZER_CHANNEL_ENTRY)
        fdl = self.dep.config.get("FILEDOWNLINK_INTERNAL_BUFFER_SIZE")
        for inst in self.dep.by_component("Svc.FileDownlink"):
            self.mem(inst.group, "component buffers", inst.name, fdl)

    def ram_budget(self) -> None:
        """Compare the memory estimate with the RAM the target has for it (--ram-budget / ram_budget hint)."""
        budget = self.opts.ram_budget
        if not budget:
            return
        total = sum(m["bytes"] for m in self.r.memory)
        by_cat: dict[str, int] = defaultdict(int)
        for m in self.r.memory:
            by_cat[m["category"]] += m["bytes"]
        top = ", ".join(f"{c} {_kb(v)}" for c, v in sorted(by_cat.items(), key=lambda kv: -kv[1])[:3])
        delta = sum(m["suggested"] - m["bytes"] for m in self.r.memory if m["suggested"] is not None)
        at_sugg = total + delta
        change = (f" Applying every suggested size would bring it to ~{_kb(at_sugg)} "
                  f"({'within' if at_sugg <= budget else 'still over'} budget)." if delta else "")
        pct = 100 * total / budget
        rationale = ("The estimate counts the RAM the sizer models (queues, stacks, buffer pools, ComQueue, framework tables and "
                     "component buffers), with approximate overheads. Code, other globals and the heap the OS and libraries use "
                     "are not included, so leave headroom for them in the budget.")
        if total > budget:
            self.find("M014", "error", "memory", "RAM", "Estimated RAM exceeds the budget",
                      f"Estimated RAM is {_kb(total)}, {_kb(total - budget)} over the {_kb(budget)} budget ({pct:.0f}%). "
                      f"Largest: {top}.{change}", current=total, suggested=budget, unit="B", rationale=rationale)
        elif total >= RAM_BUDGET_WARN * budget:
            self.find("M015", "warning", "memory", "RAM", "Estimated RAM close to the budget",
                      f"Estimated RAM is {_kb(total)} of the {_kb(budget)} budget ({pct:.0f}%), {_kb(budget - total)} to spare. "
                      f"Largest: {top}.{change}", current=total, unit="B", rationale=rationale)


def _forward(c) -> bool:
    """A buffer-carrying connection that moves buffers downstream (not a return/deallocate path)."""
    name = c.src_port.lower()
    return c.carries_buffer and not any(k in name for k in ("return", "dealloc", "deallocate"))


def _kb(n: float) -> str:
    return f"{n / 1024:.1f} KiB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.2f} MiB"


def _hz(r: float) -> str:
    return f"{r:g} Hz"


def analyze(dep: Deployment, opts: Optional[Options] = None, tel: Optional[Telemetry] = None,
            events: Optional[Events] = None) -> Result:
    return _Analyzer(dep, opts or Options(), tel, events).run()


def memory_summary(result: Result) -> dict[str, Any]:
    by_cat: dict[str, int] = defaultdict(int)
    by_group: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for m in result.memory:
        by_cat[m["category"]] += m["bytes"]
        by_group[m["group"]][m["category"]] += m["bytes"]
    total = sum(by_cat.values())
    at_suggested = total + sum(m["suggested"] - m["bytes"] for m in result.memory if m["suggested"] is not None)
    budget = result.options.ram_budget
    return {"total": total, "at_suggested": at_suggested, "budget": budget,
            "budget_used": (total / budget) if budget else None,
            "by_category": dict(by_cat), "by_group": {g: dict(v) for g, v in by_group.items()}}
