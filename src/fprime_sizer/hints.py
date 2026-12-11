"""Optional project hints (TOML) that refine the sizing model.

Example ``sizer-hints.toml``::

    margin = 1.25          # safety factor applied to every estimate
    base_rate_hz = 10      # rate of the rate group driver's input tick
    lower_priority_is_higher = true   # VxWorks-style priorities (auto-detected from settings.ini toolchain)
    event_burst = 20       # events emitted back-to-back in a burst
    burst_cycles = 2       # downlink cycles of backlog a ComQueue entry should absorb

    [burst]                # messages arriving at once on an async input port
    "CdhCore.cmdDisp.seqCmdBuff" = 2

    [alloc]                # largest buffer (bytes) an allocator requests
    "DataProducts.dpMgr" = 8192

    [ignore]
    rules = ["Q002"]
    targets = ["Ref.SG1"]
    findings = ["Q005 LdApp.imgDpAcc"]   # one rule on one target ("RULE target")
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from . import knowledge


@dataclass
class Options:
    margin: float = 1.25
    base_rate_hz: Optional[float] = None
    lower_priority_is_higher: Optional[bool] = None
    event_burst: int = knowledge.DEFAULT_EVENT_BURST
    burst_cycles: int = knowledge.DEFAULT_BURST_CYCLES
    burst: dict[str, int] = field(default_factory=dict)
    alloc: dict[str, int] = field(default_factory=dict)
    ignore_rules: set[str] = field(default_factory=set)
    ignore_targets: set[str] = field(default_factory=set)
    ignore_findings: set[tuple[str, str]] = field(default_factory=set)  # (rule, target)
    hints_file: Optional[str] = None


def load_hints(path: Optional[str], opts: Optional[Options] = None) -> Options:
    opts = opts or Options()
    if not path:
        return opts
    data = tomllib.loads(Path(path).read_text())
    opts.hints_file = str(path)
    for key in ("margin", "base_rate_hz"):
        if key in data:
            setattr(opts, key, float(data[key]))
    if "lower_priority_is_higher" in data:
        opts.lower_priority_is_higher = bool(data["lower_priority_is_higher"])
    for key in ("event_burst", "burst_cycles"):
        if key in data:
            setattr(opts, key, int(data[key]))
    opts.burst.update({k: int(v) for k, v in data.get("burst", {}).items()})
    opts.alloc.update({k: int(v) for k, v in data.get("alloc", {}).items()})
    ign = data.get("ignore", {})
    opts.ignore_rules |= set(ign.get("rules", []))
    opts.ignore_targets |= set(ign.get("targets", []))
    for entry in ign.get("findings", []):
        rule, _, target = str(entry).strip().partition(" ")
        if not rule or not target.strip():
            raise ValueError(f'{path}: [ignore] findings entry {entry!r} must be "RULE target", e.g. "Q005 App.comp"')
        opts.ignore_findings.add((rule, target.strip()))
    return opts
