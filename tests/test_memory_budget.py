import pytest

from fprime_sizer.analysis import analyze, memory_summary
from fprime_sizer.cli import main
from fprime_sizer.hints import Options, load_hints, parse_size
from fprime_sizer.model import Deployment, Instance


def _dep(**config) -> Deployment:
    d = Deployment(name="T", topology="T", deployment_dir="", fprime_root=None)
    d.config.update({k: v for k, v in config.items() if k.isupper() and not k.startswith("FW_")})
    d.constants.update({k: v for k, v in config.items() if k.startswith("FW_") or not k.isupper()})
    return d


def _active(d, name, stack, component="App.Worker"):
    d.instances[name] = Instance(name, component, "active", "App", stack_size=stack, priority=10)


def _mem(result, category):
    return {m["target"]: m["bytes"] for m in result.memory if m["category"] == category}


@pytest.mark.parametrize("text,expected", [
    (4096, 4096), ("4096", 4096), ("512K", 512 * 1024), ("512 KiB", 512 * 1024), ("1.5M", 1536 * 1024),
    ("2MB", 2 * 1024 * 1024), ("1g", 1024 ** 3),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("bad", ["", "lots", "-1K", "0", "12 KB extra"])
def test_parse_size_rejects_nonsense(bad):
    with pytest.raises(ValueError):
        parse_size(bad)


def test_budget_from_hints_file(tmp_path):
    f = tmp_path / "hints.toml"
    f.write_text('ram_budget = "256 KiB"\n')
    assert load_hints(str(f)).ram_budget == 256 * 1024


def test_over_budget_is_an_error_and_close_to_it_a_warning():
    d = _dep()
    _active(d, "a", 64 * 1024)
    _active(d, "b", 64 * 1024)
    rules = lambda r: {(f.rule, f.severity) for f in r.findings}  # noqa: E731
    over = analyze(d, Options(ram_budget=100 * 1024))
    assert ("M014", "error") in rules(over)
    f = next(f for f in over.findings if f.rule == "M014")
    assert f.current == 128 * 1024 and "28.0 KiB over" in f.message and "stacks" in f.message
    close = analyze(d, Options(ram_budget=136 * 1024))
    assert ("M015", "warning") in rules(close)
    assert not {r for r, _ in rules(analyze(d, Options(ram_budget=1024 * 1024)))} & {"M014", "M015"}
    assert not {r for r, _ in rules(analyze(d))} & {"M014", "M015"}  # no budget, no check


def test_memory_summary_reports_budget_use():
    d = _dep()
    _active(d, "a", 64 * 1024)
    s = memory_summary(analyze(d, Options(ram_budget=128 * 1024)))
    assert s["budget"] == 128 * 1024 and s["budget_used"] == pytest.approx(0.5) and s["at_suggested"] == s["total"]
    assert memory_summary(analyze(d))["budget_used"] is None


def test_framework_tables_and_component_buffers_are_counted():
    d = _dep(PRMDB_NUM_DB_ENTRIES=10, CMD_DISPATCHER_DISPATCH_TABLE_SIZE=100, CMD_DISPATCHER_SEQUENCER_TABLE_SIZE=10,
             FILEDOWNLINK_INTERNAL_BUFFER_SIZE=512, MAX_PACKETIZER_CHANNELS=50,
             FW_PARAM_BUFFER_MAX_SIZE=200, FW_COM_BUFFER_MAX_SIZE=512)
    d.constants["Svc.MAX_PACKETIZER_PACKETS"] = 4
    for name, comp in (("prm", "Svc.PrmDb"), ("disp", "Svc.CommandDispatcher"), ("fdl", "Svc.FileDownlink"),
                       ("pkt", "Svc.TlmPacketizer")):
        d.instances[name] = Instance(name, comp, "passive", "App")
    r = analyze(d)
    tables, buffers = _mem(r, "framework tables"), _mem(r, "component buffers")
    assert tables["prm"] == 2 * 10 * (200 + 48)  # active + staging database (fprime_root unknown: current F´)
    assert tables["disp"] == 100 * 40 + 10 * 24
    assert tables["pkt"] == 50 * 72
    assert buffers["fdl"] == 512
    assert buffers["pkt"] == 4 * (512 + 16 + 48)


def test_prmdb_with_a_single_database_counts_one_copy(tmp_path):
    hdr = tmp_path / "Svc" / "PrmDb" / "PrmDbImpl.hpp"
    hdr.parent.mkdir(parents=True)
    hdr.write_text("class PrmDbImpl { PrmDbStore m_db; };\n")
    d = _dep(PRMDB_NUM_DB_ENTRIES=10, FW_PARAM_BUFFER_MAX_SIZE=200)
    d.fprime_root = str(tmp_path)
    d.instances["prm"] = Instance("prm", "Svc.PrmDb", "passive", "App")
    assert _mem(analyze(d), "framework tables")["prm"] == 10 * (200 + 48)


def test_cli_ram_budget_on_mini_deployment(capsys, tmp_path):
    from pathlib import Path
    proj = Path(__file__).parent / "fixtures" / "mini"
    out = tmp_path / "r.json"
    code = main(["analyze", str(proj / "project" / "Deploy"), "--fprime-root", str(proj / "fw"), "--ram-budget", "1K",
                 "--json", str(out), "-q", "--no-provenance", "--fail-on", "error"])
    assert code == 1
    import json
    data = json.loads(out.read_text())
    assert data["options"]["ram_budget"] == 1024 and data["memory"]["budget"] == 1024
    assert any(f["rule"] == "M014" for f in data["findings"])
