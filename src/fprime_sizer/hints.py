"""Optional project hints (TOML) that refine the sizing model.

Example ``sizer-hints.toml``::

    margin = 1.25          # safety factor applied to every estimate
    base_rate_hz = 10      # rate of the rate group driver's input tick
    lower_priority_is_higher = true   # VxWorks-style priorities (auto-detected from settings.ini toolchain)
    event_burst = 20       # events emitted back-to-back in a burst
    burst_cycles = 2       # downlink cycles of backlog a ComQueue entry should absorb
    ram_budget = "512 KiB" # RAM the target has for the sized resources (bytes, or K/M/G with optional iB/B)
    stack_margin = 2.0     # suggested stack = measured peak x this, rounded up to 4 KiB
    stack_page_size = 4096 # POSIX page size stacks are rounded down to (0 turns the POSIX stack checks off)

    [stack_used]           # measured peak stack use per thread (bytes or K/M)
    "Ref.cmdSeq" = "12K"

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

import re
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
    ram_budget: Optional[int] = None  # bytes
    stack_used: dict[str, int] = field(default_factory=dict)  # measured peak stack use per thread, bytes
    stack_margin: float = 2.0
    stack_page_size: Optional[int] = None  # None: 4096 on POSIX toolchains; 0: no POSIX stack checks
    hints_file: Optional[str] = None


_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmg]?)(?:i?b)?\s*$", re.I)


def parse_size(value: "str | int | float") -> int:
    """Bytes from 4096, "4096", "512K", "512 KiB", "1.5M" or "2MB" (K, M and G are powers of 1024)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        n = float(value)
    else:
        m = _SIZE.match(str(value))
        if not m:
            raise ValueError(f"cannot read {value!r} as a size; use bytes or a K, M or G suffix, e.g. 512K or 2MiB")
        n = float(m.group(1)) * 1024 ** " kmg".index(m.group(2).lower() or " ")
    if n <= 0:
        raise ValueError(f"size must be positive, got {value!r}")
    return int(n)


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
    if "ram_budget" in data:
        opts.ram_budget = parse_size(data["ram_budget"])
    if "stack_margin" in data:
        opts.stack_margin = float(data["stack_margin"])
    if "stack_page_size" in data:
        opts.stack_page_size = int(data["stack_page_size"])
    opts.stack_used.update({k: parse_size(v) for k, v in data.get("stack_used", {}).items()})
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
