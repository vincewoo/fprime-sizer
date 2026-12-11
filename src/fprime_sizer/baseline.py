"""Compare an analysis with an earlier run saved with ``--json`` or ``--html``.

Findings are matched on (rule, target). A rule can report the same target more than once (for example one
ComQueue entry each), so the n-th finding of a (rule, target) pair matches the n-th one in the baseline.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model import Finding

SEV_RANK = {"info": 0, "warning": 1, "error": 2}


@dataclass
class Change:
    finding: Finding
    before: dict[str, Any]
    fields: list[str]  # which of severity / current / suggested changed


@dataclass
class Comparison:
    source: str
    baseline: dict[str, Any]  # tool, deployment and summary of the baseline run
    new: list[Finding] = field(default_factory=list)
    resolved: list[dict[str, Any]] = field(default_factory=list)
    changed: list[Change] = field(default_factory=list)
    unchanged: int = 0

    def status(self, f: Finding) -> str:
        """new | changed | worse | unchanged, for a finding of the current run."""
        if any(n is f for n in self.new):
            return "new"
        for c in self.changed:
            if c.finding is f:
                return "worse" if SEV_RANK[f.severity] > SEV_RANK.get(c.before.get("severity"), 0) else "changed"
        return "unchanged"

    def new_at_or_above(self, severity: str) -> int:
        """Findings that are new, or got more severe, at or above ``severity``."""
        floor = SEV_RANK[severity]
        worse = [c.finding for c in self.changed if SEV_RANK[c.finding.severity] > SEV_RANK.get(c.before.get("severity"), 0)]
        return sum(1 for f in [*self.new, *worse] if SEV_RANK[f.severity] >= floor)

    def to_dict(self, findings: list[Finding]) -> dict[str, Any]:
        return {
            "source": self.source,
            "baseline": self.baseline,
            "counts": {"new": len(self.new), "resolved": len(self.resolved), "changed": len(self.changed), "unchanged": self.unchanged},
            "status": [self.status(f) for f in findings],  # parallel to the findings list
            "changed": {str(findings.index(c.finding)): {"before": {k: c.before.get(k) for k in ("severity", "current", "suggested")},
                                                         "fields": c.fields} for c in self.changed},
            "resolved": self.resolved,
        }


_REPORT_DATA = re.compile(r'<script[^>]*\bid="report-data"[^>]*>(.*?)</script>', re.S)


def load(path: str | Path) -> dict[str, Any]:
    """Read a baseline from a ``--json`` file or an ``--html`` report (which embeds the same data)."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise ValueError(f"cannot read baseline {path}: {e}") from e
    m = _REPORT_DATA.search(text) if text.lstrip().startswith("<") else None
    try:
        data = json.loads(m.group(1) if m else text)
    except json.JSONDecodeError as e:
        raise ValueError(f"cannot read baseline {path}: {e}") from e
    if not isinstance(data, dict) or "findings" not in data:
        raise ValueError(f"{path} is not a fprime-sizer report (write one with --json or --html)")
    return data


def compare(findings: list[Finding], baseline: dict[str, Any], source: str = "") -> Comparison:
    old: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for f in baseline.get("findings", []):
        old[(f.get("rule"), f.get("target"))].append(f)
    cmp = Comparison(source=source, baseline={k: baseline.get(k) for k in ("tool", "deployment", "summary", "build")})
    seen: dict[tuple[str, str], int] = defaultdict(int)
    for f in findings:
        key = (f.rule, f.target)
        k = seen[key]
        seen[key] += 1
        if k >= len(old[key]):
            cmp.new.append(f)
            continue
        before = old[key][k]
        # A field missing from the baseline (older or trimmed reports) is unknown, not a change.
        diff = [name for name in ("severity", "current", "suggested") if name in before and before[name] != getattr(f, name)]
        if diff:
            cmp.changed.append(Change(f, before, diff))
        else:
            cmp.unchanged += 1
    for key, olds in old.items():
        cmp.resolved += olds[seen.get(key, 0):]
    return cmp
