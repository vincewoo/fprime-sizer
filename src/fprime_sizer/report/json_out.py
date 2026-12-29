"""JSON serialization of an analysis result (also the data behind the HTML report)."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Optional

from .. import __version__, knowledge
from ..analysis import Result, memory_summary


def profile(dep) -> str:
    """"baremetal" for passive-only designs (at most one queued/active component, no ComQueue); else "standard"."""
    queued = sum(1 for i in dep.instances.values() if i.has_queue)
    has_comqueue = any(i.component == "Svc.ComQueue" for i in dep.instances.values())
    return "baremetal" if queued <= 1 and not has_comqueue else "standard"


def build_info(dep) -> dict[str, Any]:
    """Git state of the sources read: the repository holding the deployment first, then the others."""
    repos = list((dep.provenance or {}).get("repos", []))
    own = next((r for r in repos if dep.deployment_dir == r["path"] or dep.deployment_dir.startswith(r["path"].rstrip("/") + "/")), None)
    if own:
        repos.remove(own)
        repos.insert(0, own)
    top = repos[0] if repos else {}
    return {"commit": top.get("commit"), "tag": top.get("tag"), "describe": top.get("describe"), "branch": top.get("branch"),
            "modified_inputs": (dep.provenance or {}).get("modified_inputs", 0), "repos": repos}


def events_summary(result: Result) -> Optional[dict[str, Any]]:
    """The GDS event logs read: every warning or fatal event, and any other event a rule used, most severe first."""
    ev = result.events
    if not ev:
        return None
    rank = {"FATAL": 0, "WARNING_HI": 1, "WARNING_LO": 2}
    rows = [{**st.summary(), "rules": st.rules} for st in ev.events.values() if st.severity in rank or st.rules]
    rows.sort(key=lambda r: (rank.get(r["severity"], 3), -r["count"], r["name"]))
    return {"sources": ev.sources, "lines": ev.lines, "distinct": len(ev.events), "warnings": rows}


def to_dict(result: Result) -> dict[str, Any]:
    dep = result.deployment
    tel = result.telemetry
    return {
        "tool": {"name": "fprime-sizer", "version": __version__},
        "deployment": {
            "name": dep.name,
            "profile": profile(dep),
            "topology": dep.topology,
            "deployment_dir": dep.deployment_dir,
            "fprime_root": dep.fprime_root,
            "build_dir": dep.build_dir,
            "build_checks": dep.build_checks,
            "config_modules": dep.config_modules,
            "fpp_files": dep.fpp_files,
            "base_rate_hz": dep.base_rate_hz,
            "base_rate_assumed": dep.base_rate_assumed,
            "base_rate_inferred": dep.base_rate_inferred,
            "notes": dep.notes,
        },
        "options": {
            "margin": result.options.margin,
            "event_burst": result.options.event_burst,
            "burst_cycles": result.options.burst_cycles,
            "ram_budget": result.options.ram_budget,
            "hints_file": result.options.hints_file,
        },
        "summary": result.counts(),
        "memory": {**memory_summary(result), "entries": result.memory},
        "findings": [asdict(f) for f in result.findings],
        "items": [asdict(i) for i in result.items],
        "queue_models": result.queue_models,
        "instances": [asdict(i) for i in dep.instances.values()],
        "connections": [asdict(c) for c in dep.connections],
        "pools": [asdict(p) for p in dep.pools],
        "comqueues": [asdict(c) for c in dep.comqueues],
        "rate_groups": [asdict(r) for r in dep.rate_groups],
        "tasks": result.tasks,
        "paths": result.paths,
        "data_flows": knowledge.DATA_FLOWS,  # for the report's own wiring traces
        "lower_priority_is_higher": result.lower_priority_is_higher,
        "constants": dep.constants,
        "config": dep.config,
        "config_sources": dep.config_sources,
        "telemetry": None if not tel else {"sources": tel.sources, "lines": tel.lines, "channels": len(tel.channels)},
        "events": events_summary(result),
        "comparison": result.comparison.to_dict(result.findings) if result.comparison else None,
        "build": build_info(dep),
    }


def write(result: Result, path: str) -> None:
    with open(path, "w") as fh:
        json.dump(to_dict(result), fh, indent=2, default=str)
