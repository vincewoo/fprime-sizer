"""Checks backed by GDS event logs (rules E001-E012).

Telemetry channels give high-water marks; warning events say that a limit was actually hit during the run: a buffer
pool had no free buffer, a ComQueue entry overflowed, a table was full, a thread missed its health ping. Each known
event becomes a finding of its own, and is attached to the static or telemetry findings on the same target that
predicted it (their evidence then includes "events").
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Iterable, Optional

from .events import EventStats

if TYPE_CHECKING:  # pragma: no cover
    from .analysis import _Analyzer

QUEUE_FULL = 8  # Os::QueueInterface::Status::FULL, the argument of the assert in generated async-port code
# Events a buffer pool client logs when an allocation fails (FprimeFramer, FrameAccumulator, SpacePacketFramer,
# DpManager, CcsdsSdlsFramer, PosixUartDriver, ...).
ALLOC_FAIL = re.compile(r"^(?:NoBuffers?Available|NoBuffers|BufferAllocationFailed|.*Alloc(?:ation)?Fail(?:ed|ure)?)$")
_SIZE = re.compile(r"size\D{0,3}(\d+)", re.I)
_CQ = re.compile(r"(COM_QUEUE|BUFFER_QUEUE)\D+?(\d+)")
_ASSERT = re.compile(r"Assert in file (?P<file>.*?), line (?P<line>\d+)(?::\s*(?P<arg>-?\d+))?")
_PING = re.compile(r"Ping entry (?P<entry>\S+)")

POOL_RULES = {"B001", "B003", "B006", "B007"}
QUEUE_RULES = {"Q001", "Q005", "Q006"}
THREAD_RULES = {"Q001", "Q005", "R004", "S001", "S004", "S005"}


def _times(st: EventStats) -> str:
    if not st.first:
        return ""
    return f" ({st.first} to {st.last})" if st.last and st.last != st.first else f" (at {st.first})"


def _x(st: EventStats) -> str:
    return f"{st.event} ×{st.count}"


def _times_n(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def _join_evidence(ev: str) -> str:
    parts = ev.split("+")
    if parts == ["static"]:
        return "static+events"
    return ev if "events" in parts else ev + "+events"


class _Checks:
    def __init__(self, an: "_Analyzer"):
        self.an = an
        self.dep = an.dep
        self.ev = an.ev

    def emit(self, rule: str, severity: str, category: str, target: str, title: str, message: str,
             stats: Iterable[EventStats], related: Iterable[str] = (), related_targets: Optional[Iterable[str]] = None,
             scope: Optional[list[str]] = None, **kw: Any) -> None:
        stats = list(stats)
        for st in stats:
            if rule not in st.rules:
                st.rules.append(rule)
        summaries = [st.summary() for st in stats]
        self.corroborate(summaries, set(related), set(related_targets or [target]), scope)
        self.an.find(rule, severity, category, target, title, message, evidence="events", events=summaries,
                     scope=scope or [], **kw)

    def corroborate(self, summaries: list[dict[str, Any]], rules: set[str], targets: set[str], scope: Optional[list[str]]) -> None:
        """Attach the events to the findings that predicted them."""
        for f in self.an.r.findings:
            # info findings say something is oversized or unknown: an event that a limit was hit does not back them up
            if f.rule not in rules or f.target not in targets or f.severity == "info":
                continue
            if scope and f.scope and not set(scope) & set(f.scope):
                continue
            have = {e["name"] for e in f.events}
            f.events += [s for s in summaries if s["name"] not in have]
            f.evidence = _join_evidence(f.evidence)

    # ------------------------------------------------------------------ rules
    def run(self) -> None:
        self.buffer_managers()
        self.pool_clients()
        self.comqueues()
        self.simple()
        self.tables()
        self.health()
        self.asserts()

    def buffer_managers(self) -> None:
        from .analysis import nice, round_bytes

        pools = {p.instance: p for p in self.dep.pools}
        for inst in self.dep.by_component("Svc.BufferManager"):
            pool = pools.get(inst.name)
            bins = [b for b in (pool.bins if pool else []) if b.size is not None]
            st = self.ev.get(inst.name, "NoBuffsAvailable")
            if st:
                sizes = sorted({int(m.group(1)) for t in st.messages for m in [_SIZE.search(t)] if m})
                largest = max((b.size for b in bins), default=None)
                kw: dict[str, Any] = {}
                related = set(POOL_RULES)
                msg = f"{inst.name} logged {_x(st)}{_times(st)}"
                msg += f": requests of {', '.join(map(str, sizes))} B found no free buffer." if sizes else ": a request found no free buffer."
                too_big = [s for s in sizes if largest is not None and s > largest]
                if too_big:
                    msg += (f" {max(too_big)} B is more than the largest bin ({largest} B), so more buffers will not help: "
                            f"add a bin of at least {round_bytes(max(too_big))} B.")
                    kw = dict(current=largest, suggested=round_bytes(max(too_big)), unit="B")
                    related = {"B001", "B006"}
                elif sizes and bins:
                    # BufferManager hands out the first bin (in configured order) large enough for the request
                    used = [next(b for b in bins if b.size >= s) for s in sizes]
                    related = {"B003", "B006", "B007"}  # a request that fits a bin: too few buffers
                    if used:
                        b = max(used, key=used.count)
                        msg += (f" They fit the {b.size} B bin ({b.count} buffers), which ran out: add buffers to it, or find "
                                f"what holds buffers too long.")
                        kw = dict(current=b.count, suggested=nice((b.count or 1) * 2), unit="buffers",
                                  rationale="Doubling is a starting point; confirm it with HiBuffs telemetry from the same run.")
                self.emit("E001", "error", "buffer", inst.name, "Buffer allocations failed in the run", msg, [st],
                          related=related, **kw)
            st = self.ev.get(inst.name, "NullEmptyBuffer")
            if st:
                self.emit("E002", "warning", "buffer", inst.name, "Null buffer returned to the pool",
                          f"{inst.name} logged {_x(st)}{_times(st)}: a client returned a null, zero-size buffer. That is "
                          f"usually an allocation that failed and was not checked.", [st], related={"B006"})

    def pool_clients(self) -> None:
        for pool in self.dep.pools:
            for a in pool.allocators:
                short = a.split(".")[-1]
                stats = [st for st in self.ev.events.values()
                         if ALLOC_FAIL.match(st.event) and (st.instance == a or st.instance.endswith("." + short) or st.instance == short)]
                if not stats:
                    continue
                self.emit("E003", "error", "buffer", pool.instance, "A client could not get a buffer",
                          f"{', '.join(f'{st.instance}.{_x(st)}' for st in stats)}{_times(stats[0])}: {a} asked {pool.instance} "
                          f"for a buffer and got none, so it dropped data.", stats,
                          related=POOL_RULES | {"B005"}, scope=[a])

    def comqueues(self) -> None:
        from .analysis import nice

        cfgs = {c.instance: c for c in self.dep.comqueues}
        for inst in self.dep.by_component("Svc.ComQueue"):
            st = self.ev.get(inst.name, "QueueOverflow")
            if not st:
                continue
            per: dict[tuple[str, int], int] = {}
            for text, n in st.messages.items():
                m = _CQ.search(text)
                if m:
                    per[(m.group(1), int(m.group(2)))] = per.get((m.group(1), int(m.group(2))), 0) + n
            if not per:
                self.emit("E004", "error", "comqueue", inst.name, "ComQueue entry overflowed in the run",
                          f"{inst.name} logged {_x(st)}{_times(st)}.", [st], related={"C001", "C005", "C006"})
                continue
            cq = cfgs.get(inst.name)
            for (qtype, idx), n in sorted(per.items()):
                port = "bufferQueueIn" if qtype == "BUFFER_QUEUE" else "comPacketQueueIn"
                e = next((e for e in (cq.entries if cq else []) if e.port == port and e.port_index == idx), None)
                label = f"{inst.name} {port}[{idx}]"
                srcs = ", ".join(s.split(".")[-1] for s in e.sources) if e and e.sources else ""
                msg = f"{label}{f' (from {srcs})' if srcs else ''} overflowed {_times_n(n)}{_times(st)}"
                msg += f": its depth {e.depth} was not enough and items were dropped." if e and e.depth is not None else "."
                kw = dict(current=e.depth, suggested=nice(max(e.depth, 1) * 2), unit="entries") if e and e.depth is not None else {}
                self.emit("E004", "error", "comqueue", inst.name, "ComQueue entry overflowed in the run", msg, [st],
                          related={"C001", "C002", "C005", "C006"}, scope=[f"{port}[{idx}]"], **kw)

    def simple(self) -> None:
        for inst in self.dep.by_component("Svc.BufferAccumulator"):
            st = self.ev.get(inst.name, "BA_QueueFull")
            if st:
                self.emit("E005", "error", "queue", inst.name, "BufferAccumulator queue full in the run",
                          f"{inst.name} logged {_x(st)}{_times(st)}: its buffer queue (the depth given to allocateQueue()) "
                          f"was full and it dropped buffers. It logs once per run of full arrivals, so more buffers may "
                          f"have been lost.", [st], related=QUEUE_RULES)
        for rg in self.dep.by_component("Svc.ActiveRateGroup"):
            st = self.ev.get(rg.name, "RateGroupCycleSlip")
            if st:
                self.emit("E010", "error", "rategroup", rg.name, "Rate group cycle slips in the run",
                          f"{rg.name} logged {_x(st)}{_times(st)}: its members did not finish before the next tick.",
                          [st], related={"R001", "R002", "R003", "R004"})

    def tables(self) -> None:
        from .analysis import nice

        specs = [
            ("Svc.CommandDispatcher", "TooManyCommands", "E006", "error", "CMD_DISPATCHER_SEQUENCER_TABLE_SIZE", "T002",
             "more commands were in flight than its pending-command table holds, and the extra commands were rejected"),
            ("Svc.TlmChan", "TlmChanBucketPoolExhausted", "E007", "error", "TLMCHAN_HASH_BUCKETS", "T003",
             "its hash bucket pool was empty, so new channels were dropped"),
            ("Svc.TlmChan", "TlmChanEpochProcessingCapReached", "E008", "warning", "TLMCHAN_MAX_ENTRIES_PER_RUN", "T003",
             "it reached its per-run cap and deferred channel updates"),
            ("Svc.PrmDb", "PrmDbFull", "E009", "error", "PRMDB_NUM_DB_ENTRIES", "T004",
             "its table was full, so parameters could not be added"),
        ]
        for comp, event, rule, sev, key, related, what in specs:
            for inst in self.dep.by_component(comp):
                st = self.ev.get(inst.name, event)
                if not st:
                    continue
                cur = self.dep.config.get(key)
                kw = dict(current=cur, suggested=nice(max(cur, 1) * 2), unit="entries") if isinstance(cur, int) else {}
                self.emit(rule, sev, "table", key, f"{key} limit hit in the run",
                          f"{inst.name} logged {_x(st)}{_times(st)}: {what}"
                          + (f" ({key} = {cur})." if cur is not None else "."), [st], related={related}, **kw)

    def resolve(self, name: str) -> Optional[str]:
        """The instance a health ping entry (or other free-text name) means: ``CdhCore_cmdDisp`` -> ``CdhCore.cmdDisp``."""
        norm = lambda s: re.sub(r"[.:_]+", "_", s).strip("_").lower()  # noqa: E731
        want = norm(name)
        insts = list(self.dep.instances)
        exact = [i for i in insts if norm(i) == want]
        if exact:
            return exact[0]
        tail = [i for i in insts if want.endswith("_" + norm(i.split(".")[-1])) or norm(i.split(".")[-1]) == want]
        return tail[0] if len(tail) == 1 else None

    def health(self) -> None:
        for h in self.dep.by_component("Svc.Health"):
            for event, rule, sev, what in (("HLTH_PING_WARN", "E011", "warning", "answered its health ping late"),
                                           ("HLTH_PING_LATE", "E011", "error", "did not answer its health ping")):
                st = self.ev.get(h.name, event)
                if not st:
                    continue
                per: dict[str, int] = {}
                for text, n in st.messages.items():
                    m = _PING.search(text)
                    per[m.group("entry") if m else "?"] = per.get(m.group("entry") if m else "?", 0) + n
                for entry, n in sorted(per.items()):
                    target = self.resolve(entry) or h.name
                    inst = self.dep.instances.get(target)
                    who = target if target != h.name else f"Ping entry {entry}"
                    detail = ""
                    if inst and inst.kind != "passive":
                        detail = (f" Its thread was busy, blocked or starved: check its queue ({inst.queue_size} msgs), its "
                                  f"priority ({inst.priority}) against busier threads on its core, and its stack.")
                    self.emit(rule, sev, "health", target, "Health ping " + ("late" if sev == "warning" else "missed"),
                              f"{who} {what} {_times_n(n)}{_times(st)}, per {h.name}.{event}.{detail}", [st],
                              related=THREAD_RULES)

    def asserts(self) -> None:
        by_comp: dict[str, list[str]] = {}
        for i in self.dep.instances.values():
            by_comp.setdefault(i.component.split(".")[-1], []).append(i.name)
        for st in self.ev.events.values():
            if not (st.event.startswith("AF_ASSERT_") or st.event == "AF_UNEXPECTED_ASSERT"):
                continue
            for text, n in st.messages.items():
                m = _ASSERT.search(text)
                if not m:
                    continue
                cm = re.search(r"(\w+)ComponentAc\.cpp", m.group("file"))
                if not cm or m.group("arg") is None or int(m.group("arg")) != QUEUE_FULL:
                    continue
                comp = cm.group(1)
                insts = by_comp.get(comp, [])
                target = insts[0] if len(insts) == 1 else comp
                which = (f"{insts[0]}'s" if len(insts) == 1 else
                         f"the queue of one of {', '.join(insts)}" if insts else f"a {comp} instance's")
                self.emit("E012", "error", "queue", target, "Async queue overflow assert in the run",
                          f"{st.name} ×{n}{_times(st)}: assert in {comp}ComponentAc.cpp line {m.group('line')} with status "
                          f"{QUEUE_FULL} (Os::Queue FULL): {which} queue was full when a message arrived on an 'assert' port.",
                          [st], related=QUEUE_RULES, related_targets=insts or [target])


def check(an: "_Analyzer") -> None:
    if an.ev:
        _Checks(an).run()
