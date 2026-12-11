"""Read F´ GDS telemetry logs (``channel.log``, plain or CSV) and summarise channels.

GDS writes one line per channel update::

    2026-01-01T00:00:01.000: ComCcsds.commsBufferManager.HiBuffs = 7
    2026-01-01T00:00:01.000,ComCcsds.commsBufferManager.HiBuffs,7          (--csv)
    2026-01-01T00:00:01.000: CdhCore.cmdDisp.CommandsDispatched (0x...) 12.5 3   (verbose)

Array values such as ``[3, 0]`` are kept element-wise.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Union

Number = Union[int, float]

_PLAIN = re.compile(r"^(?P<time>.*?):\s+(?P<name>[A-Za-z_]\w*(?:\.\w+)+)\s+=\s+(?P<value>.*)$")
_VERBOSE = re.compile(r"^(?P<time>.*?):\s+(?P<name>[A-Za-z_]\w*(?:\.\w+)+)\s+\((?:0x)?[0-9a-fA-F]+\)\s+\S+\s+(?P<value>.*)$")
_NAME = re.compile(r"^[A-Za-z_]\w*(?:\.\w+)+$")
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*(?:[eE][-+]?\d+)?|0[xX][0-9a-fA-F]+)")


@dataclass
class ChannelStats:
    name: str
    samples: int = 0
    max: Optional[Union[Number, list[Number]]] = None
    last: Optional[Union[Number, list[Number]]] = None

    def update(self, value: Union[Number, list[Number]]) -> None:
        self.samples += 1
        self.last = value
        if self.max is None:
            self.max = value
        elif isinstance(value, list) and isinstance(self.max, list):
            n = max(len(value), len(self.max))
            a = self.max + [0] * (n - len(self.max))
            b = value + [0] * (n - len(value))
            self.max = [max(x, y) for x, y in zip(a, b)]
        elif not isinstance(value, list) and not isinstance(self.max, list):
            self.max = max(self.max, value)


@dataclass
class Telemetry:
    channels: dict[str, ChannelStats] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    lines: int = 0

    def get(self, instance: str, channel: str) -> Optional[ChannelStats]:
        """Look up ``instance.channel``; falls back to the unqualified instance name."""
        key = f"{instance}.{channel}"
        if key in self.channels:
            return self.channels[key]
        short = f"{instance.split('.')[-1]}.{channel}"
        for name, st in self.channels.items():
            if name == short or name.endswith("." + short):
                return st
        return None

    def max_scalar(self, instance: str, channel: str) -> Optional[Number]:
        st = self.get(instance, channel)
        if st is None or st.max is None:
            return None
        return max(st.max) if isinstance(st.max, list) else st.max

    def __bool__(self) -> bool:
        return bool(self.channels)


def _parse_value(text: str) -> Optional[Union[Number, list[Number]]]:
    text = text.strip()
    if text.startswith("[") or text.startswith("("):
        nums = [_to_num(x) for x in _NUM.findall(text)]
        return [n for n in nums if n is not None]
    m = _NUM.search(text)
    if not m:
        return None
    return _to_num(m.group(0))


def _to_num(s: str) -> Optional[Number]:
    try:
        if s.lower().startswith(("0x", "+0x", "-0x")):
            return int(s, 16)
        f = float(s)
        return int(f) if f.is_integer() and "." not in s and "e" not in s.lower() else f
    except ValueError:
        return None


def parse_line(line: str) -> Optional[tuple[str, Union[Number, list[Number]]]]:
    line = line.strip()
    if not line:
        return None
    for pat in (_PLAIN, _VERBOSE):
        m = pat.match(line)
        if m:
            v = _parse_value(m.group("value"))
            return (m.group("name"), v) if v is not None else None
    if "," in line:
        # CSV: time,name,value  or  time,raw_time,name,id,value
        parts = [p.strip() for p in re.split(r",(?![^\[]*\])", line)]
        for i, p in enumerate(parts):
            if _NAME.match(p) and i + 1 < len(parts):
                rest = parts[i + 1 :]
                if len(rest) >= 2 and re.fullmatch(r"(?:0x)?[0-9a-fA-F]+", rest[0]) and len(parts) >= 5:
                    rest = rest[1:]
                v = _parse_value(",".join(rest))
                return (p, v) if v is not None else None
    return None


def load(paths: Iterable[Union[str, Path]]) -> Telemetry:
    tel = Telemetry()
    files: list[Path] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            files += sorted(p.rglob("channel.log")) + sorted(p.rglob("*channel*.csv"))
        elif p.is_file():
            files.append(p)
        else:
            raise FileNotFoundError(f"Telemetry path not found: {p}")
    for f in files:
        tel.sources.append(str(f))
        with open(f, errors="ignore") as fh:
            for line in fh:
                parsed = parse_line(line)
                if parsed is None:
                    continue
                name, value = parsed
                tel.lines += 1
                tel.channels.setdefault(name, ChannelStats(name)).update(value)
    return tel
