import json
from pathlib import Path

from fprime_sizer import events
from fprime_sizer.analysis import analyze
from fprime_sizer.cli import main
from fprime_sizer.hints import Options

from conftest import MINI

DEPLOY = MINI / "project" / "Deploy"
LOGS = MINI / "logs"
T = "2026-12-01T10:00:01.000000+00:00"


def test_parse_gds_layouts():
    name, text = "A.pool.NoBuffsAvailable", "No available buffers of size 200"
    want = (T, name, "WARNING_HI", text)
    assert events.parse_line(f"{T}: {name} EventSeverity.WARNING_HI : {text}") == want
    assert events.parse_line(f"{T}: {name} (512) (2(0)-1:0) EventSeverity.WARNING_HI : {text}") == want
    assert events.parse_line(f"{T},{name},EventSeverity.WARNING_HI,{text}") == want
    assert events.parse_line(f"{T},(2(0)-1:0),{name},512,EventSeverity.WARNING_HI,{text}") == want
    # no enum prefix, a time with ": " in it, commas in the text
    assert events.parse_line(f"TB_NONE: 12.000000s, context=0: {name} WARNING_HI : {text}") == \
        ("TB_NONE: 12.000000s, context=0", name, "WARNING_HI", text)
    assert events.parse_line(f"{T},A.b.Ev,EventSeverity.ACTIVITY_HI,x, y, z")[3] == "x, y, z"
    assert events.parse_line("2026-12-01 10:00:00: A.b.HiBuffs = 7") is None  # a channel line
    assert events.parse_line("garbage") is None


def test_load_counts_and_lookup():
    ev = events.load([LOGS])
    assert ev.lines == 8 and len(ev.events) == 7
    st = ev.get("Deploy.pool", "NoBuffsAvailable")
    assert st.count == 2 and st.first == T and st.last.startswith("2026-12-01T10:00:01.2")
    assert ev.get("Other.pool", "NoBuffsAvailable") is st  # unqualified instance lookup
    assert {s.name for s in ev.warnings()} >= {"Deploy.consumer.SomethingOdd", "Deploy.rg1.RateGroupCycleSlip"}
    assert "Deploy.rg1.RateGroupStarted" not in {s.name for s in ev.warnings()}


def test_event_findings_and_corroboration(mini_deployment, mini_telemetry):
    ev = events.load([LOGS])
    r = analyze(mini_deployment, Options(), mini_telemetry, ev)
    by = {(f.rule, f.target): f for f in r.findings}
    e1 = by[("E001", "Deploy.pool")]
    assert e1.severity == "error" and e1.evidence == "events"
    assert "200 B" in e1.message and "256 B bin" in e1.message and e1.current == 4
    assert e1.events[0]["count"] == 2
    e4 = by[("E004", "Deploy.comQueue")]
    assert e4.scope == ["comPacketQueueIn[0]"] and e4.current == 1 and e4.suggested == 2
    assert ("E010", "Deploy.rg1") in by
    assert by[("E007", "TLMCHAN_HASH_BUCKETS")].current == 128
    e11 = by[("E011", "Deploy.w2")]  # ping entry "Deploy_w2" resolved to the instance
    assert e11.severity == "warning" and e11.category == "health"
    # predicted findings now carry the events
    assert by[("B006", "Deploy.pool")].evidence == "telemetry+events"
    assert by[("C001", "Deploy.comQueue")].evidence == "static+events"
    assert by[("R002", "Deploy.rg1")].events[0]["name"] == "Deploy.rg1.RateGroupCycleSlip"
    assert all(not f.events for f in r.findings if f.severity == "info")
    # the unrelated warning is kept for the report, not used
    assert ev.get("Deploy.consumer", "SomethingOdd").rules == []
    assert ev.get("Deploy.pool", "NoBuffsAvailable").rules == ["E001"]


def _events(*lines):
    ev = events.Events()
    for line in lines:
        time, name, sev, text = events.parse_line(line)
        ev.events.setdefault(name, events.EventStats(name, sev)).add(time, text)
    return ev


def test_queue_full_assert_and_client_allocation(mini_deployment):
    ev = _events(
        f"{T}: Deploy.fatalAdapter.AF_ASSERT_1 EventSeverity.FATAL : Assert in file /x/ConsumerComponentAc.cpp, line 412: 8",
        f"{T}: Deploy.fatalAdapter.AF_ASSERT_1 EventSeverity.FATAL : Assert in file /x/WorkerComponentAc.cpp, line 99: 8",
        f"{T}: Deploy.fatalAdapter.AF_ASSERT_1 EventSeverity.FATAL : Assert in file /x/Foo.cpp, line 1: 8",
        f"{T}: Deploy.driver.NoBuffers EventSeverity.WARNING_HI : ran out",
    )
    r = analyze(mini_deployment, Options(), None, ev)
    by = {(f.rule, f.target): f for f in r.findings}
    assert by[("E012", "Deploy.consumer")].severity == "error"
    w = by[("E012", "Worker")]  # four instances share the generated file
    assert "Deploy.w1" in w.message and "Deploy.w4" in w.message
    assert sum(f.rule == "E012" for f in r.findings) == 2
    e3 = by[("E003", "Deploy.pool")]
    assert e3.scope == ["Deploy.driver"] and "Deploy.driver.NoBuffers ×1" in e3.message
    assert by[("B001", "Deploy.pool")].evidence == "static+events"


def test_cli_reads_event_log_from_log_dir(tmp_path):
    js = tmp_path / "r.json"
    assert main(["analyze", str(DEPLOY), "-t", str(LOGS), "--json", str(js), "-q"]) == 1
    data = json.loads(js.read_text())
    assert data["events"]["lines"] == 8
    assert data["events"]["warnings"][0]["rules"] == ["E001"]
    assert any(f["rule"] == "E004" for f in data["findings"])
    # --events with a file, given twice, is read once
    f = str(LOGS / "event.log")
    assert main(["analyze", str(DEPLOY), "-e", f, "-e", f, "--json", str(js), "-q"]) == 1
    assert json.loads(js.read_text())["events"]["lines"] == 8
    assert main(["analyze", str(DEPLOY), "-e", str(tmp_path / "missing.log"), "-q"]) == 2
    # without event logs nothing changes
    assert main(["analyze", str(DEPLOY), "-t", str(LOGS / "channel.log"), "--json", str(js), "-q"]) == 1
    data = json.loads(js.read_text())
    assert data["events"] is None and not any(f["rule"].startswith("E") for f in data["findings"])
