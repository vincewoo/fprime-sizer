"""Terminal report."""

from __future__ import annotations

from typing import Optional

from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from ..analysis import Result, memory_summary

SEV_STYLE = {"error": "bold red", "warning": "yellow", "info": "cyan"}
SEV_ICON = {"error": "✖ ERROR", "warning": "▲ WARN ", "info": "ⓘ INFO "}
STATUS_STYLE = {"low": "red", "high": "cyan", "ok": "green", "unknown": "dim"}


def _bytes(n: Optional[int]) -> str:
    if n is None:
        return "-"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KiB"
    return f"{n / 1024 / 1024:.2f} MiB"


def _v(x) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:g}"
    return str(x)


def where_text(src: dict) -> str:
    """``KEY set in config/X.hpp:12 (= expr), overriding fprime/default/config/X.hpp:16 = 150``."""
    key = src.get("key")
    out = (f"{key} " if key else "") + f"set in {src.get('display') or src.get('file')}:{src.get('line')}"
    expr = (src.get("expr") or "").strip()
    if expr and expr != str(src.get("value", "")):
        out += f" (= {expr})"
    ov = src.get("overrides") or []
    if ov:
        out += ", overriding " + "; ".join(f"{o['display']}:{o['line']} = {o['value'] if o.get('value') is not None else o['expr']}" for o in ov)
    if src.get("also"):
        out += "; also defined in " + ", ".join(src["also"])
    return out


def _config_sources(con: Console, dep) -> None:
    rows = [(k, dep.constants.get(k, dep.config.get(k)), s) for k, s in dep.config_sources.items()]
    if not rows:
        return
    t = Table(title="Configuration values and where the build takes them from", expand=True)
    for col, kw in (("Name", {}), ("Value", {"justify": "right"}), ("Defined at", {}), ("Overrides", {})):
        t.add_column(col, overflow="fold", **kw)
    for k, v, s in rows:
        ov = "; ".join(f"{o['display']}:{o['line']} = {o['value'] if o.get('value') is not None else o['expr']}" for o in s.get("overrides") or [])
        expr = (s.get("expr") or "").strip()
        at = f"{s.get('display')}:{s.get('line')}" + (f"  (= {expr})" if expr and expr != str(v) else "")
        if s.get("also"):
            at += f"  [yellow]also in {', '.join(s['also'])}[/]"
        t.add_row(k, _v(v), at, ov or "-")
    con.print(t)


def _config_modules(con: Console, dep) -> None:
    if not dep.config_modules:
        return
    t = Table(title="Configuration modules (build processing order)", expand=True)
    for col in ("Module", "Tier", "Files"):
        t.add_column(col, overflow="fold")
    for m in dep.config_modules:
        files = ", ".join(f["name"] + (" (override)" if f["override"] else "") + ("" if f["used"] else f" [dim]replaced by {f['replaced_by']}[/]")
                          for f in m["files"])
        t.add_row(m["dir"], m["tier"], files)
    con.print(t)


def _instance_sources(con: Console, dep) -> None:
    rows = [(i, a, s) for i in dep.instances.values() if i.has_queue for a, s in i.size_sources.items() if a in ("queue_size", "stack_size", "priority")]
    if not rows:
        return
    t = Table(title="Where active/queued instances' sizes come from", expand=True)
    for col in ("Instance", "Setting", "Value", "Constant", "Defined at"):
        t.add_column(col, overflow="fold")
    for i, a, s in rows:
        t.add_row(i.name, a, _v(getattr(i, a)), s.get("key") or "-", f"{s.get('display')}:{s.get('line')}")
    con.print(t)


def render(result: Result, console: Optional[Console] = None, verbose: bool = False) -> None:
    con = console or Console()
    dep = result.deployment
    c = result.counts()
    mem = memory_summary(result)
    con.print(f"[bold]fprime-sizer[/bold]  topology [bold]{dep.topology}[/bold]  "
              f"({len(dep.instances)} instances, {len(dep.connections)} connections, {dep.fpp_files} FPP files)")
    if result.telemetry:
        con.print(f"telemetry: {result.telemetry.lines} samples of {len(result.telemetry.channels)} channels")
    if result.events:
        ev = result.events
        warn = ev.warnings()
        used = sum(1 for st in warn if st.rules)
        con.print(f"events: {ev.lines} events of {len(ev.events)} kinds, {len(warn)} warning/fatal kinds"
                  + (f" ({used} used by the checks)" if warn else ""))
    _provenance(con, dep)
    for n in dep.notes:
        con.print(f"[dim]note: {n}[/dim]")
    if verbose:
        _items(con, result)
        _config_sources(con, dep)
        _instance_sources(con, dep)
        _config_modules(con, dep)
    cmp = result.comparison
    con.print()
    if not result.findings:
        con.print("[green]✓ No sizing findings.[/green]")
    for f in result.findings:
        status = cmp.status(f) if cmp else "unchanged"
        head = Text()
        if cmp:
            head.append(CHANGE_MARK[status], style=CHANGE_STYLE[status])
        head.append(SEV_ICON[f.severity], style=SEV_STYLE[f.severity])
        head.append(f" {f.rule} ", style="bold")
        head.append(f.target, style="bold")
        head.append(f"  {f.title}")
        if f.current is not None or f.suggested is not None:
            head.append(f"  [{_v(f.current)} → {_v(f.suggested)}{(' ' + f.unit) if f.unit else ''}]", style="bold")
        if f.evidence != "static":
            head.append(f"  ({f.evidence})", style="dim")
        if status in ("changed", "worse"):
            head.append("  was " + _was(next(c for c in cmp.changed if c.finding is f)), style="dim")
        con.print(head)
        con.print(Padding(Text(f.message), (0, 0, 0, 4)))
        for ref in f.config_refs:
            con.print(Padding(Text(where_text(ref), style="dim"), (0, 0, 0, 4)))
        if f.events and not f.rule.startswith("E"):
            con.print(Padding(Text("seen in the run: " + ", ".join(f"{e['name']} ×{e['count']}" for e in f.events), style="dim"),
                              (0, 0, 0, 4)))
        if f.rationale and verbose:
            con.print(Padding(Text("basis: " + f.rationale, style="dim"), (0, 0, 0, 4)))
        if f.hint and verbose:
            con.print(Padding(Text("hint:\n" + f.hint, style="dim"), (0, 0, 0, 4)))
    con.print()
    con.print(f"Estimated static RAM for sized resources: [bold]{_bytes(mem['total'])}[/bold] ("
              + ", ".join(f"{k} {_bytes(v)}" for k, v in sorted(mem["by_category"].items(), key=lambda kv: -kv[1])) + ")")
    if mem["budget"]:
        used = mem["budget_used"]
        style = "bold red" if used > 1 else ("yellow" if used >= 0.9 else "green")
        con.print(f"RAM budget {_bytes(mem['budget'])}: [{style}]{100 * used:.0f}% used[/]"
                  + (f", {_bytes(mem['at_suggested'])} at suggested sizes" if mem["at_suggested"] != mem["total"] else ""))
    if verbose and result.events:
        other = [st for st in result.events.warnings() if not st.rules]
        if other:
            con.print(f"Other warning events in the run ({len(other)}, not used by the checks):")
            for st in sorted(other, key=lambda st: (-st.count, st.name)):
                msg = st.messages.most_common(1)[0][0] if st.messages else ""
                con.print(Padding(Text(f"{st.severity:<10} ×{st.count:<5} {st.name}  {msg}"), (0, 0, 0, 2)))
    con.print(f"[bold red]{c['error']} error(s)[/], [yellow]{c['warning']} warning(s)[/], [cyan]{c['info']} info[/]")
    if cmp:
        _comparison(con, cmp)


def _provenance(con: Console, dep) -> None:
    from .json_out import build_info

    b = build_info(dep)
    if not b["repos"]:
        return
    rev = b["tag"] or b["describe"] or b["commit"]
    others = len(b["repos"]) - 1
    con.print(f"[dim]source: {rev}" + (f" ({b['commit']})" if b["tag"] and b["commit"] else "")
              + (f" + {others} other repositor{'y' if others == 1 else 'ies'}" if others else "") + "[/dim]")
    for r in b["repos"]:
        if r["modified"]:
            shown = ", ".join(r["modified"][:5]) + (f" and {len(r['modified']) - 5} more" if len(r["modified"]) > 5 else "")
            con.print(f"[yellow]warning:[/] {len(r['modified'])} input file(s) with uncommitted changes in {r['path']}: {shown}")


CHANGE_MARK = {"new": "+ NEW ", "worse": "↑ WORSE ", "changed": "~ CHANGED ", "unchanged": "  "}
CHANGE_STYLE = {"new": "bold magenta", "worse": "bold magenta", "changed": "magenta", "unchanged": ""}


def _was(change) -> str:
    b = change.before
    parts = []
    if "severity" in change.fields:
        parts.append(str(b.get("severity")))
    if "current" in change.fields or "suggested" in change.fields:
        parts.append(f"[{_v(b.get('current'))} → {_v(b.get('suggested'))}]")
    return " ".join(parts)


def _comparison(con: Console, cmp) -> None:
    b = cmp.baseline or {}
    dep = b.get("deployment") or {}
    build = b.get("build") or {}
    rev = " ".join(x for x in (build.get("describe"), build.get("commit")) if x)
    con.print(f"Compared with [bold]{cmp.source}[/bold]" + (f" ({dep.get('topology')}{', ' + rev if rev else ''})" if dep else "") + ": "
              f"[magenta]{len(cmp.new)} new[/], [green]{len(cmp.resolved)} resolved[/], {len(cmp.changed)} changed, "
              f"{cmp.unchanged} unchanged")
    for f in cmp.resolved:
        sev = f.get("severity", "info")
        con.print(Text("  ✓ RESOLVED ", style="green") + Text(f"{f.get('rule')} {f.get('target')}  {f.get('title')}", style="dim")
                  + Text(f"  ({sev})", style=SEV_STYLE.get(sev, "")))


def _items(con: Console, result: Result) -> None:
    titles = {"queue": "Component queues", "buffer-pool": "Buffer pools", "comqueue": "ComQueue entries", "static-memory": "Static memory", "tlm-packet": "Telemetry packets", "table": "Config tables"}
    for cat, title in titles.items():
        rows = [i for i in result.items if i.category == cat]
        if not rows:
            continue
        t = Table(title=title, expand=True)
        for col, kw in (("Item", {}), ("Current", {"justify": "right"}), ("Needed", {"justify": "right"}),
                        ("Suggested", {"justify": "right"}), ("Status", {}), ("Memory", {"justify": "right"}), ("Basis", {"ratio": 2})):
            t.add_column(col, **kw)
        for i in rows:
            t.add_row(i.label, _v(i.current), _v(i.needed), _v(i.suggested), f"[{STATUS_STYLE.get(i.status, '')}]{i.status}[/]",
                      _bytes(i.memory_current), i.basis)
        con.print(t)
    _parameters(con, result.deployment)


def _parameters(con: Console, dep, limit: int = 20) -> None:
    """Largest parameters first, so the ones that drive FW_PARAM_BUFFER_MAX_SIZE stand out."""
    rows = [(i, p) for i in dep.instances.values() for p in i.params]
    if not rows:
        return
    rows.sort(key=lambda r: (r[1].bytes is None, -(r[1].bytes or 0), r[0].name, r[1].name))
    cap = dep.constants.get("FW_PARAM_BUFFER_MAX_SIZE", dep.config.get("FW_PARAM_BUFFER_MAX_SIZE"))
    shown = rows[:limit]
    title = f"Parameters, largest first ({len(shown)} of {len(rows)})" if len(rows) > limit else "Parameters, largest first"
    if cap is not None:
        title += f"; FW_PARAM_BUFFER_MAX_SIZE = {cap} B"
    t = Table(title=title, expand=True)
    for col, kw in (("Instance", {}), ("Parameter", {}), ("ID", {"justify": "right"}), ("Type", {}),
                    ("Size", {"justify": "right"}), ("External", {})):
        t.add_column(col, **kw)
    for inst, p in shown:
        over = cap is not None and p.bytes is not None and p.bytes > cap
        size = "unknown" if p.bytes is None else f"[red]{p.bytes} B[/]" if over else f"{p.bytes} B"
        t.add_row(inst.name, p.name, "-" if p.id is None else f"0x{p.id:X}", p.type, size,
                  "yes" if p.external else "")
    con.print(t)
