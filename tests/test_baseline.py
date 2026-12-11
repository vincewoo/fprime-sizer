import json
from dataclasses import asdict

import pytest

from fprime_sizer import baseline
from fprime_sizer.cli import main
from fprime_sizer.model import Finding
from conftest import MINI

DEPLOY = MINI / "project" / "Deploy"


def F(rule, target, severity="warning", current=10, suggested=20):
    return Finding(rule, severity, "queue", target, "t", "m", current=current, suggested=suggested)


def _base(*findings):
    return {"findings": [asdict(f) for f in findings], "summary": {}, "deployment": {"topology": "T"}}


def test_new_resolved_changed_and_unchanged():
    old = _base(F("Q001", "a"), F("Q001", "b"), F("Q002", "c", severity="info"))
    now = [F("Q001", "a"), F("Q001", "b", suggested=30), F("Q005", "d")]
    cmp = baseline.compare(now, old)
    assert [f.target for f in cmp.new] == ["d"]
    assert [f["target"] for f in cmp.resolved] == ["c"]
    assert [(c.finding.target, c.fields) for c in cmp.changed] == [("b", ["suggested"])]
    assert cmp.unchanged == 1
    assert [cmp.status(f) for f in now] == ["unchanged", "changed", "new"]


def test_repeated_rule_and_target_match_in_order():
    old = _base(F("C004", "cq", current=200), F("C004", "cq", current=500))
    now = [F("C004", "cq", current=200), F("C004", "cq", current=500), F("C004", "cq", current=50)]
    cmp = baseline.compare(now, old)
    assert cmp.unchanged == 2 and [f.current for f in cmp.new] == [50]


def test_only_new_or_worse_findings_count_for_fail_on():
    old = _base(F("Q001", "a", severity="error"), F("Q005", "b", severity="info"))
    now = [F("Q001", "a", severity="error"), F("Q005", "b", severity="warning"), F("Q002", "c", severity="info")]
    cmp = baseline.compare(now, old)
    assert cmp.status(now[1]) == "worse"
    assert cmp.new_at_or_above("error") == 0  # the error already existed
    assert cmp.new_at_or_above("warning") == 1  # Q005 got worse
    assert cmp.new_at_or_above("info") == 2


def test_rejects_files_that_are_not_reports(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"hello": 1}')
    with pytest.raises(ValueError, match="not a fprime-sizer report"):
        baseline.load(p)


def test_cli_baseline_marks_changes_and_gates_on_new_findings(tmp_path):
    base = tmp_path / "base.json"
    assert main(["analyze", str(DEPLOY), "--fail-on", "never", "-q", "--json", str(base)]) == 0
    # same deployment against itself: nothing new, so even --fail-on info-level gating passes
    out = tmp_path / "now.json"
    assert main(["analyze", str(DEPLOY), "-q", "--baseline", str(base), "--fail-on", "warning", "--json", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["comparison"]["counts"]["new"] == 0 and set(data["comparison"]["status"]) == {"unchanged"}
    # drop the baseline's findings: everything is new and the error gate trips
    stripped = json.loads(base.read_text())
    stripped["findings"] = []
    base.write_text(json.dumps(stripped))
    assert main(["analyze", str(DEPLOY), "-q", "--baseline", str(base)]) == 1
    assert main(["analyze", str(DEPLOY), "-q", "--baseline", str(tmp_path / "missing.json")]) == 2


def test_fields_missing_from_the_baseline_are_not_changes():
    old = {"findings": [{"rule": "Q001", "target": "a", "severity": "warning"}]}
    cmp = baseline.compare([F("Q001", "a")], old)
    assert cmp.unchanged == 1 and not cmp.changed


def test_html_report_works_as_a_baseline(tmp_path):
    html, js = tmp_path / "base.html", tmp_path / "base.json"
    assert main(["analyze", str(DEPLOY), "--fail-on", "never", "-q", "--html", str(html), "--json", str(js)]) == 0
    from_html, from_json = baseline.load(html), baseline.load(js)
    assert from_html["findings"] == from_json["findings"] and from_html["findings"]
    out = tmp_path / "now.json"
    assert main(["analyze", str(DEPLOY), "-q", "--baseline", str(html), "--fail-on", "warning", "--json", str(out)]) == 0
    assert json.loads(out.read_text())["comparison"]["counts"]["new"] == 0


def test_html_without_report_data_is_rejected(tmp_path):
    p = tmp_path / "page.html"
    p.write_text("<html><body>not a report</body></html>")
    with pytest.raises(ValueError, match="cannot read baseline|not a fprime-sizer report"):
        baseline.load(p)
