"""Read F´ GDS event logs (``event.log``, plain or CSV) and count each event.

GDS writes one line per event, in one of four layouts (``--verbose`` and ``--csv`` of the GDS logger)::

    2026-01-01T00:00:01.000000+00:00: ComCcsds.commsBufferManager.NoBuffsAvailable EventSeverity.WARNING_HI : No available buffers of size 1032
    2026-01-01T00:00:01.000000+00:00: ComCcsds.commsBufferManager.NoBuffsAvailable (1280) (2(0)-1:0) EventSeverity.WARNING_HI : No ...
    2026-01-01T00:00:01.000000+00:00,ComCcsds.commsBufferManager.NoBuffsAvailable,EventSeverity.WARNING_HI,No available ...
    2026-01-01T00:00:01.000000+00:00,(2(0)-1:0),ComCcsds.commsBufferManager.NoBuffsAvailable,1280,EventSeverity.WARNING_HI,No ...

The name is ``<instance>.<event>``. Severities may also appear without the ``EventSeverity.`` prefix.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Union

SEVERITIES = ("COMMAND", "ACTIVITY_LO", "ACTIVITY_HI", "WARNING_LO", "WARNING_HI", "DIAGNOSTIC", "FATAL")
WARNINGS = ("WARNING_LO", "WARNING_HI", "FATAL")
_SEV = r"(?:EventSeverity\.)?(?P<sev>" + "|".join(SEVERITIES) + r")"
_NAME = r"(?P<name>[A-Za-z_]\w*(?:\.\w+)+)"
# plain / verbose: "TIME: NAME [(ID) RAWTIME] SEVERITY : TEXT"; the time itself may contain ": "
_TEXT_LINE = re.compile(r"^(?P<time>.*?):\s+" + _NAME + r"\s+(?:\(\s*(?:0x)?[0-9a-fA-F]+\s*\)\s+\S+\s+)?" + _SEV + r"\s+:\s?(?P<text>.*)$")
_CSV_SEV = re.compile(r"^" + _SEV + r"$")
_CSV_NAME = re.compile(r"^" + _NAME + r"$")
MAX_MESSAGES = 50  # distinct message texts kept per event


@dataclass
class EventStats:
    name: str  # instance.event
    severity: str
    count: int = 0
    first: str = ""
    last: str = ""
    messages: Counter = field(default_factory=Counter)  # distinct display texts (up to MAX_MESSAGES)
    rules: list[str] = field(default_factory=list)  # rules the analysis used this event in

    def add(self, time: str, text: str) -> None:
        self.count += 1
        if not self.first:
            self.first = time
        self.last = time
        if text in self.messages or len(self.messages) < MAX_MESSAGES:
            self.messages[text] += 1

    @property
    def event(self) -> str:
        return self.name.rsplit(".", 1)[-1]

    @property
    def instance(self) -> str:
        return self.name.rsplit(".", 1)[0]

    def summary(self) -> dict:
        """What a finding records about the events behind it."""
        top = self.messages.most_common(1)
        return {"name": self.name, "severity": self.severity, "count": self.count, "first": self.first, "last": self.last,
                "message": top[0][0] if top else ""}


@dataclass
class Events:
    events: dict[str, EventStats] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    lines: int = 0

    def get(self, instance: str, event: str) -> Optional[EventStats]:
        """Look up ``instance.event``; falls back to the unqualified instance name (as Telemetry.get does)."""
        key = f"{instance}.{event}"
        if key in self.events:
            return self.events[key]
        short = f"{instance.split('.')[-1]}.{event}"
        for name, st in self.events.items():
            if name == short or name.endswith("." + short):
                return st
        return None

    def named(self, event: str) -> list[EventStats]:
        """Every instance's ``event``."""
        return [st for st in self.events.values() if st.event == event]

    def warnings(self) -> list[EventStats]:
        return [st for st in self.events.values() if st.severity in WARNINGS]

    def __bool__(self) -> bool:
        return bool(self.events)


def _severity(s: str) -> str:
    return s.split(".")[-1]


def parse_line(line: str) -> Optional[tuple[str, str, str, str]]:
    """(time, name, severity, text) of one event log line, or None."""
    line = line.strip()
    if not line:
        return None
    m = _TEXT_LINE.match(line)
    if m:
        return m.group("time").strip(), m.group("name"), _severity(m.group("sev")), m.group("text").strip()
    if "," in line:
        # CSV: time,name,severity,text  or  time,raw_time,name,id,severity,text  (text may hold commas)
        parts = line.split(",")
        for i, p in enumerate(parts[:6]):
            p = p.strip()
            if _CSV_SEV.match(p):
                names = [q.strip() for q in parts[1:i] if _CSV_NAME.match(q.strip())]
                if names:
                    return parts[0].strip(), names[0], _severity(p), ",".join(parts[i + 1 :]).strip()
                return None
    return None


def find_files(paths: Iterable[Union[str, Path]], strict: bool = True) -> list[Path]:
    """Event log files in ``paths``: files as given, directories searched for ``event.log`` and ``*event*.csv``."""
    files: list[Path] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            files += sorted(p.rglob("event.log")) + sorted(p.rglob("*event*.csv"))
        elif p.is_file():
            files.append(p)
        elif strict:
            raise FileNotFoundError(f"Event log path not found: {p}")
    return files


def load(paths: Iterable[Union[str, Path]], strict: bool = True) -> Events:
    ev = Events()
    seen: set[Path] = set()
    for f in find_files(paths, strict):
        r = f.resolve()
        if r in seen:
            continue
        seen.add(r)
        ev.sources.append(str(f))
        with open(f, errors="ignore") as fh:
            for line in fh:
                parsed = parse_line(line)
                if parsed is None:
                    continue
                time, name, sev, text = parsed
                ev.lines += 1
                ev.events.setdefault(name, EventStats(name, sev)).add(time, text)
    return ev
