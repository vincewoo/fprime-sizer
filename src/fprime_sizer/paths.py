"""Paths: single routes through the topology, laid out one at a time in the report's Paths tab.

A path is the list of instances a buffer or a link message passes through, with the connection it arrives on at
each one. Three kinds are built:

* ``buffer``: from each allocator of a ``BufferManager``, the tree ``buffer_path`` walks for the in-flight bound
  (B003), one path per leaf. The buffers each stage can hold are the ones ``buffers_held`` adds up.
* ``downlink``: from each source of a ComQueue entry, through the ComQueue and on along the link's data ports to
  the driver that sends the bytes.
* ``uplink``: from each driver's received-data output, along the data ports to wherever the data ends up.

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

    def build(self) -> list[dict[str, Any]]:
        self.uplink_paths()
        self.downlink_paths()
        self.buffer_paths()
        self.attach_findings(self.an.r.findings)
        self.attach_branches()
        order = {"uplink": 0, "downlink": 1, "buffer": 2}
        self.paths.sort(key=lambda p: (order[p["kind"]], p["group"], -p["worst"], p["title"]))
        return self.paths


def build(an: "_Analyzer") -> list[dict[str, Any]]:
    return _Builder(an).build()
