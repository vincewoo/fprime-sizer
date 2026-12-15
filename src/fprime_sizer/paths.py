"""Paths: single routes through the topology, laid out one at a time in the report's Paths tab.

A path is the list of instances a buffer or a link message passes through, with the connection it arrives on at
each one. Three kinds are built:

* ``buffer``: from each allocator of a ``BufferManager``, the tree ``buffer_path`` walks for the in-flight bound
  (B003), one path per leaf. The buffers each stage can hold are the ones ``buffers_held`` adds up.
* ``downlink``: from each source of a ComQueue entry, through the ComQueue and on along the link's data ports to
  the driver that sends the bytes.
* ``uplink``: from each driver's received-data output, along the data ports to wherever the data ends up.
* ``message``: chains of async messages (no buffers, no rate group calls) not already on one of the paths above,
  from instance to instance until they end or loop back (a command sent and its response).
* ``rategroup``: a rate group driver, the rate group, and one member; one path per member, the first one listed.

Each path also gets its buffer **tracks**: which buffer is travelling along which stretch of the path (one
allocated from a pool, or an instance's own), where it is handed back, the connections it is returned on, and, for
pool buffers, how many the stages can hold against how many in the pool fit the request.

Paths only reorganize what the analysis already computed. They refer to ``Deployment.connections`` and to
``Result.findings`` by index, so they are built after the findings are sorted.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any, Optional

from . import knowledge
from .model import Connection, Finding, Instance

if TYPE_CHECKING:
    from .analysis import _Analyzer

MAX_DEPTH = 16  # stages after the first; a data chain longer than this is cut off
MAX_PATHS_PER_ROOT = 40  # leaves enumerated per starting point (fan-out guard)
_SEV = {"error": 3, "warning": 2, "info": 1}


def _short(name: str) -> str:
    return name.split(".")[-1]


def _returnish(port: str) -> bool:
    p = port.lower()
    return "return" in p or "dealloc" in p


def _carries_data(c: Connection) -> bool:
    return (c.carries_buffer or c.port_type == "Fw.Com") and not c.pattern


def data_next(an: "_Analyzer", inst: Instance, in_port: Optional[str]) -> list[Connection]:
    """Connections the data arriving at ``inst`` on ``in_port`` leaves on (returns and deallocations excluded)."""
    outs = [c for c in an.dep.connections_from(inst.name)
            if _carries_data(c) and not _returnish(c.src_port) and not _returnish(c.dst_port)]
    known = knowledge.DATA_FLOWS.get(inst.component, {}).get(in_port) if in_port else None
    if known is None and in_port:
        fw = [p for p in inst.settings.get("buffer_forwards", {}).get(in_port) or [] if not _returnish(p)]
        known = fw or None  # a handler that only returns its buffer emits new data on its outputs (framers)
    if known is not None:
        outs = [c for c in outs if c.src_port in known]
    return outs


def _data_walk(an: "_Analyzer", start: Instance, in_port: Optional[str], first: Optional[list[Connection]] = None):
    """Every route (a list of (connection, instance)) from ``start``, depth first, ending at a link or a sink."""
    routes: list[list[tuple[Connection, Instance]]] = []

    def go(node: Instance, port: Optional[str], route: list, seen: set[str], nxt: Optional[list[Connection]]) -> None:
        if len(routes) >= MAX_PATHS_PER_ROOT:
            return
        steps = []
        if len(route) < MAX_DEPTH:
            for c in (nxt if nxt is not None else data_next(an, node, port)):
                dst = an.dep.instances.get(c.dst)
                if dst is None or c.dst in seen or dst.component == "Svc.BufferManager":
                    continue
                steps.append((c, dst))
        if not steps:
            routes.append(route)
            return
        for c, dst in steps:
            if c.port_type == "Drv.ByteStreamSend":  # the bytes leave on the link here
                routes.append(route + [(c, dst)])
            else:
                go(dst, c.dst_port, route + [(c, dst)], seen | {dst.name}, None)

    go(start, in_port, [], {start.name}, first)
    return routes


def _buffer_routes(an: "_Analyzer", allocator: str, pool: str):
    """Root-to-leaf routes of the tree ``buffer_path`` walks from ``allocator`` (each node has one parent)."""
    children: dict[str, list[tuple[Connection, Instance]]] = defaultdict(list)
    for c, node in an.buffer_path(allocator, pool):
        children[c.src].append((c, node))
    routes: list[list[tuple[Connection, Instance]]] = []

    def go(name: str, route: list) -> None:
        if len(routes) >= MAX_PATHS_PER_ROOT:
            return
        if not children.get(name):
            routes.append(route)
            return
        for c, node in children[name]:
            go(node.name, route + [(c, node)])

    go(allocator, [])
    return routes


class _Builder:
    def __init__(self, an: "_Analyzer"):
        self.an = an
        self.dep = an.dep
        self.conn_index = {id(c): i for i, c in enumerate(self.dep.connections)}
        # pool -> {allocator: largest request (bytes) or None}
        self.requests: dict[str, dict[str, Optional[int]]] = {}
        for it in an.r.items:
            if it.category == "buffer-pool":
                self.requests[it.target] = {a: r.get("size") for a, r in it.extra.get("requests", {}).items()}
        self.pools_of: dict[str, list[str]] = defaultdict(list)
        for p in self.dep.pools:
            for a in p.allocators:
                self.pools_of[a].append(p.instance)
        self.paths: list[dict[str, Any]] = []
        self.ids: set[str] = set()

    def stage(self, inst: Instance, c: Optional[Connection], pools: Optional[list[str]] = None) -> dict[str, Any]:
        s: dict[str, Any] = {"instance": inst.name, "via": None if c is None else self.conn_index[id(c)]}
        if pools is None:
            # A driver reached through its send port allocates for what it receives, not for this path.
            pools = [] if c is not None and c.port_type == "Drv.ByteStreamSend" else self.pools_of.get(inst.name, [])
        allocs = [{"pool": p, "size": self.requests.get(p, {}).get(inst.name)} for p in pools]
        if allocs:
            s["allocates"] = allocs
        if c is not None and inst.component == "Svc.ComQueue":
            for cq in self.dep.comqueues:
                for e in cq.entries if cq.instance == inst.name else []:
                    if e.port == c.dst_port and e.port_index == (c.dst_index or 0):
                        s["entry"] = {"port": e.port, "index": e.port_index, "depth": e.depth, "priority": e.priority}
        return s

    def add(self, kind: str, group: str, title: str, subject: str, root: str, stages: list[dict[str, Any]], **extra: Any) -> None:
        base = f"{kind}:{root}:{stages[-1]['instance']}"
        pid, k = base, 2
        while pid in self.ids:
            pid, k = f"{base}:{k}", k + 1
        self.ids.add(pid)
        self.paths.append({"id": pid, "kind": kind, "group": group, "title": title, "subject": subject, "root": f"{kind}:{root}",
                           "stages": stages, **extra})

    # ------------------------------------------------------------------ kinds
    def buffer_paths(self) -> None:
        for pool in self.dep.pools:
            for a in pool.allocators:
                if a not in self.dep.instances:
                    continue
                held_total, _ = self.an.buffers_held(a, pool.instance)
                for route in _buffer_routes(self.an, a, pool.instance):
                    stages = [{**self.stage(self.dep.instances[a], None, [pool.instance]), "holds": [{"n": 1, "what": "allocated"}]}]
                    for c, node in route:
                        st = self.stage(node, c, [])
                        held = self.an.held_at(c, node)
                        if held:
                            st["holds"] = [{"n": n, "what": w} for n, w in held]
                        stages.append(st)
                    last = _short(stages[-1]["instance"])
                    title = f"{_short(a)} → {last}" if len(stages) > 1 else f"{_short(a)} (no onward connection)"
                    self.add("buffer", f"Buffers from {_short(pool.instance)}", title, pool.instance, f"{pool.instance}:{a}", stages,
                             held_total=held_total)

    def downlink_paths(self) -> None:
        for cq in self.dep.comqueues:
            node = self.dep.instances.get(cq.instance)
            if node is None:
                continue
            for e in cq.entries:
                into = [c for c in self.dep.connections_into(cq.instance, e.port) if (c.dst_index or 0) == e.port_index]
                for c in into:
                    src = self.dep.instances.get(c.src)
                    if src is None:
                        continue
                    head = [self.stage(src, None), self.stage(node, c)]
                    for route in _data_walk(self.an, node, e.port):
                        stages = head + [self.stage(n, rc) for rc, n in route]
                        title = f"{_short(src.name)} → {_short(cq.instance)} {e.port}[{e.port_index}]"
                        if route:
                            title += f" → {_short(route[-1][1].name)}"
                        self.add("downlink", "Downlink", title, cq.instance, f"{cq.instance}:{e.port}[{e.port_index}]:{src.name}", stages,
                                 entry=f"{e.port}[{e.port_index}]")

    def uplink_paths(self) -> None:
        starts = [c for c in self.dep.connections if c.port_type == "Drv.ByteStreamData" and not c.pattern
                  and not _returnish(c.src_port) and c.src in self.dep.instances]
        for driver in sorted({c.src for c in starts}):
            first = [c for c in starts if c.src == driver]
            for route in _data_walk(self.an, self.dep.instances[driver], None, first):
                if not route:
                    continue
                stages = [self.stage(self.dep.instances[driver], None)] + [self.stage(n, rc) for rc, n in route]
                self.add("uplink", "Uplink", f"{_short(driver)} → {_short(route[-1][1].name)}", driver, driver, stages)

    def message_paths(self) -> None:
        covered = {s["via"] for p in self.paths for s in p["stages"] if s["via"] is not None}

        def msg(c: Connection) -> bool:
            return (c.dst_kind == "async" and not c.pattern and not c.carries_buffer and c.port_type not in ("Svc.Sched", "Svc.Cycle")
                    and c.src in self.dep.instances and c.dst in self.dep.instances)

        conns = [c for c in self.dep.connections if msg(c)]
        targets = {c.dst for c in conns}
        # Chains start where nothing sends to the source, then at whatever is left (loops have no start).
        order = [c for c in conns if c.src not in targets] + [c for c in conns if c.src in targets]
        for c0 in order:
            if self.conn_index[id(c0)] in covered:
                continue
            start = self.dep.instances[c0.src]
            routes: list[tuple[list[tuple[Connection, Instance]], Optional[Connection]]] = []

            def go(route: list, seen: list[str], nxt: list[Connection], routes: list = routes) -> None:
                if len(routes) >= MAX_PATHS_PER_ROOT:
                    return
                if not nxt or len(route) >= MAX_DEPTH:
                    routes.append((route, None))
                    return
                for c in nxt:
                    if c.dst in seen:
                        routes.append((route, c))  # loops back to an earlier stage
                    else:
                        dst = self.dep.instances[c.dst]
                        go(route + [(c, dst)], seen + [c.dst], [x for x in self.dep.connections_from(c.dst) if msg(x)])

            go([], [start.name], [c0])
            for route, loop in routes:
                if not route:
                    continue
                stages = [self.stage(start, None)] + [self.stage(n, rc) for rc, n in route]
                for st in stages:
                    if st["via"] is not None:
                        covered.add(st["via"])
                names = [st["instance"] for st in stages]
                title = f"{_short(start.name)} → {_short(names[-1])}"
                extra: dict[str, Any] = {}
                if loop is not None:
                    covered.add(self.conn_index[id(loop)])
                    extra["loop"] = {"via": self.conn_index[id(loop)], "to": names.index(loop.dst)}
                    title += f" ↻ {_short(loop.dst)}"
                self.add("message", "Messages", title, start.name, f"{start.name}:{c0.src_port}", stages, **extra)

    def rategroup_paths(self) -> None:
        for rg in self.dep.rate_groups:
            inst = self.dep.instances.get(rg.instance)
            if inst is None:
                continue
            into = [c for c in self.dep.connections_into(rg.instance, "CycleIn") if c.src in self.dep.instances]
            head = ([self.stage(self.dep.instances[into[0].src], None), self.stage(inst, into[0])] if into else [self.stage(inst, None)])
            head[-1]["rate_group"] = {"rate_hz": rg.rate_hz, "divider": rg.divider, "priority": rg.priority, "assumed": self.dep.base_rate_assumed}
            calls = sorted((c for c in self.dep.connections_from(rg.instance, "RateGroupMemberOut") if c.dst in self.dep.instances),
                           key=lambda c: c.src_index or 0)
            for i, c in enumerate(calls):
                member = {**self.stage(self.dep.instances[c.dst], c), "member": {"order": i, "of": len(calls)}}
                rate = f" @ {rg.rate_hz:g} Hz" if rg.rate_hz and not self.dep.base_rate_assumed else ""
                self.add("rategroup", "Rate groups", f"{_short(rg.instance)} → {_short(c.dst)}", rg.instance, rg.instance,
                         [dict(x) for x in head] + [member], listed=i == 0, label=f"{_short(rg.instance)}{rate}", members=len(calls))

    # ------------------------------------------------------------------ cross references
    def attach_findings(self, findings: list[Finding]) -> None:
        """Findings about a stage of the path, each with the stage numbers it concerns.

        A finding on a pool belongs to the paths whose stages allocate from it (only the allocators in its scope,
        when it has one). A finding on a ComQueue entry belongs to the downlink paths through that entry.
        """
        for p in self.paths:
            on: list[dict[str, Any]] = []
            names = [s["instance"] for s in p["stages"]]
            for i, f in enumerate(findings):
                stages: list[int] = []
                for k, s in enumerate(p["stages"]):
                    if f.target == s["instance"]:
                        if f.scope and "entry" in s and f"{s['entry']['port']}[{s['entry']['index']}]" not in f.scope:
                            continue
                        if f.scope and "entry" not in s and not set(f.scope) & set(names):
                            continue
                        stages.append(k)
                    elif any(a["pool"] == f.target for a in s.get("allocates", [])) and (not f.scope or s["instance"] in f.scope):
                        stages.append(k)
                if stages:
                    on.append({"i": i, "stages": stages})
            p["findings"] = on
            p["worst"] = max((_SEV.get(findings[x["i"]].severity, 0) for x in on), default=0)

    def attach_branches(self) -> None:
        """Where a path shares its start with others and then splits: the first stage each other path differs at."""
        by_root: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for p in self.paths:
            by_root[p["root"]].append(p)
        for group in by_root.values():
            for p in group:
                key = [(s["instance"], s["via"]) for s in p["stages"]]
                branches, seen = [], set()
                for q in group:
                    if q is p:
                        continue
                    qk = [(s["instance"], s["via"]) for s in q["stages"]]
                    k = 0
                    while k < min(len(key), len(qk)) and key[k] == qk[k]:
                        k += 1
                    if 0 < k < len(qk) and (k - 1, qk[k]) not in seen:
                        seen.add((k - 1, qk[k]))
                        branches.append({"at": k - 1, "path": q["id"], "via": qk[k][1], "to": qk[k][0]})
                p["branches"] = branches

    # ------------------------------------------------------------------ buffer tracks and returns
    def flows(self, inst: Instance, port: str) -> Optional[list[str]]:
        """Output ports a buffer arriving on ``port`` leaves on: the knowledge table, else the C++; None if unknown."""
        known = knowledge.DATA_FLOWS.get(inst.component, {}).get(port)
        return known if known is not None else inst.settings.get("buffer_forwards", {}).get(port)

    def is_return(self, c: Connection) -> bool:
        dst = self.dep.instances.get(c.dst)
        to_pool = dst is not None and dst.component == "Svc.BufferManager" and c.dst_port == "bufferSendIn"
        return c.carries_buffer and not c.pattern and (_returnish(c.src_port) or _returnish(c.dst_port) or to_pool)

    def tracks(self, p: dict[str, Any]) -> list[dict[str, Any]]:
        """Stretches of the path that one buffer travels, start and end stage included.

        A buffer path is one pool buffer from start to end. On a data path a buffer stops travelling at a stage that
        allocates a new one, copies it (``BUFFER_CONSUMERS``), whose handler does not pass it to the next connection,
        or whose next connection carries no buffer (``Fw.Com`` packets are copied).
        """
        from .analysis import BUFFER_CONSUMERS

        st, conns = p["stages"], self.dep.connections
        if p["kind"] == "buffer":
            a = st[0]["allocates"][0]
            return [{"from": 0, "to": len(st) - 1, "pool": a["pool"], "owner": st[0]["instance"], "size": a["size"]}]
        out: list[dict[str, Any]] = []
        cur: Optional[dict[str, Any]] = None
        for k, s in enumerate(st):
            inst = self.dep.instances[s["instance"]]
            nxt = conns[st[k + 1]["via"]] if k + 1 < len(st) else None
            if cur is not None:
                go_on = nxt is not None and nxt.carries_buffer and not s.get("allocates") and inst.component not in BUFFER_CONSUMERS
                fw = self.flows(inst, conns[s["via"]].dst_port) if go_on else None
                if fw is not None and nxt.src_port not in fw:
                    go_on = False
                if not go_on:
                    cur["to"] = k
                    out.append(cur)
                    cur = None
            if cur is None and nxt is not None and nxt.carries_buffer:
                a = (s.get("allocates") or [None])[0]
                cur = {"from": k, "pool": a["pool"] if a else None, "owner": inst.name, "size": a["size"] if a else None}
        return out

    def return_leg(self, p: dict[str, Any], t: dict[str, Any]) -> dict[str, Any]:
        """How the buffer of track ``t`` gets back to its pool (or its owner) from where it stops travelling.

        The first hop is a return connection from the end stage back to the stage before it, or to the pool. When the
        end stage was called synchronously and returns nothing itself (a driver's send), its caller returns the
        buffer, so the search moves one stage back. After that, each handler's known forwards are followed, or
        failing that its return connections, preferring the pool or owner, then the stages back along the path.
        """
        st, conns = p["stages"], self.dep.connections
        names = [s["instance"] for s in st]
        owner, pool = t["owner"], t["pool"]

        def home(name: str) -> bool:
            """A pool buffer is back when it reaches a pool (its allocator still has to pass it on); an own buffer
            when it reaches its owner."""
            if not pool:
                return name == owner
            n = self.dep.instances.get(name)
            return n is not None and n.component == "Svc.BufferManager"

        j, first = t["to"], None
        while j > t["from"]:
            outs = [c for c in self.dep.connections_from(names[j]) if self.is_return(c)]
            pick = [c for c in outs if c.dst == names[j - 1]] or [c for c in outs if pool and c.dst == pool]
            if pick:
                first = pick[0]
                break
            if conns[st[j]["via"]].dst_kind not in ("sync", "guarded"):
                break
            j -= 1
        if first is None:
            # No return port: a buffer handed back to an earlier stage on another port (a data product producer
            # sends its filled buffer back to the manager that gave it out). Requests for a buffer (*Get) don't count.
            j = t["to"]
            back = [c for c in self.dep.connections_from(names[j]) if c.carries_buffer and not c.pattern
                    and not c.port_type.endswith("Get") and c.dst in names[:j]]
            first = back[0] if back else None
        if first is None:
            return {"start": t["to"], "via": [], "to": None, "complete": False}
        hops, seen = [first], set()  # (instance, input port): a buffer can pass one instance twice on different ports

        def rank(c: Connection) -> tuple[int, int]:
            if home(c.dst):
                return (0, 0)
            if self.is_return(c):
                return (1, -names.index(c.dst) if c.dst in names else 1)  # the nearest stage back along the path first
            return (2, 0)

        while not home(hops[-1].dst) and len(hops) < MAX_DEPTH:
            node = self.dep.instances.get(hops[-1].dst)
            if node is None or (node.name, hops[-1].dst_port) in seen:
                break
            seen.add((node.name, hops[-1].dst_port))
            fw = self.flows(node, hops[-1].dst_port)
            outs = [c for c in self.dep.connections_from(node.name) if c.carries_buffer and not c.pattern]
            outs = [c for c in outs if c.src_port in fw] if fw is not None else [c for c in outs if self.is_return(c)]
            if not outs:
                break  # kept or freed here
            hops.append(min(outs, key=rank))
        end = hops[-1].dst
        return {"start": j, "via": [self.conn_index[id(c)] for c in hops], "to": end, "complete": home(end)}

    def budget(self, t: dict[str, Any]) -> dict[str, Any]:
        """Pool buffers the track's stages can hold at once, against the buffers in the pool that fit its request."""
        pool = next(x for x in self.dep.pools if x.instance == t["pool"])
        total = sum(b.count or 0 for b in pool.bins)
        fits = total if t["size"] is None else sum(b.count or 0 for b in pool.bins if b.size is not None and b.size >= t["size"])
        return {"held": sum(h["n"] for h in t["holds"]), "fits": fits, "pool_total": total}

    def attach_tracks(self) -> None:
        conns = self.dep.connections
        for p in self.paths:
            tracks = self.tracks(p)
            for t in tracks:
                if t["pool"]:
                    # What each stage of the track holds of this buffer: the allocator one, then the queues on the way
                    # (the stores ``buffers_held`` counts). Buffer paths already have them on their stages.
                    t["holds"] = []
                    for k in range(t["from"], t["to"] + 1):
                        s = p["stages"][k]
                        if p["kind"] == "buffer":
                            held = [(h["n"], h["what"]) for h in s.get("holds", [])]
                        elif k == t["from"]:
                            held = [(1, "allocated")]
                        else:
                            held = self.an.held_at(conns[s["via"]], self.dep.instances[s["instance"]])
                        for n, w in held:
                            t["holds"].append({"stage": k, "n": n, "what": w})
                            if p["kind"] != "buffer":
                                s.setdefault("holds", []).append({"n": n, "what": w})
                    t["budget"] = self.budget(t)
                t["return"] = self.return_leg(p, t)
            p["tracks"] = tracks

    def build(self) -> list[dict[str, Any]]:
        self.uplink_paths()
        self.downlink_paths()
        self.buffer_paths()
        self.message_paths()  # after the others: only messages they don't already show
        self.rategroup_paths()
        self.attach_tracks()
        self.attach_findings(self.an.r.findings)
        self.attach_branches()
        order = {"uplink": 0, "downlink": 1, "buffer": 2, "message": 3, "rategroup": 4}
        self.paths.sort(key=lambda p: (order[p["kind"]], p["group"], -p["worst"], p["title"]))
        # A rate group is one entry in the list: its worst member path stands for it, the rest are its branches.
        seen: set[str] = set()
        for p in self.paths:
            if p["kind"] == "rategroup":
                p["listed"] = p["root"] not in seen
                seen.add(p["root"])
        return self.paths


def build(an: "_Analyzer") -> list[dict[str, Any]]:
    return _Builder(an).build()
