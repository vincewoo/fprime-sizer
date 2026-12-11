import json

from fprime_sizer.analysis import analyze, nice
from fprime_sizer.cli import main
from fprime_sizer.hints import Options, load_hints
from conftest import MINI

DEPLOY = MINI / "project" / "Deploy"


def rules(result):
    return {(f.rule, f.target) for f in result.findings}


def test_model(mini_deployment):
    d = mini_deployment
    assert d.topology == "Deploy.Deploy"
    assert len(d.instances) == 13
    assert d.instances["Deploy.consumer"].queue_size == 3
    assert d.instances["Deploy.w1"].queue_size == 10  # resolved through Cfg.workerQueue
    assert d.config["BUFFERMGR_MAX_NUM_BINS"] == 1  # project config header
    pool = d.pools[0]
    assert [(b.size, b.count) for b in pool.bins] == [(256, 4), (128, 2)]
    assert pool.allocators == ["Deploy.driver"]
    cq = d.comqueues[0]
    assert [(e.port, e.port_index, e.depth) for e in cq.entries] == [
        ("comPacketQueueIn", 0, 1), ("comPacketQueueIn", 1, None), ("bufferQueueIn", 0, 3)]
    rgs = {r.instance: r for r in d.rate_groups}
    assert rgs["Deploy.rg1"].divider == 1 and rgs["Deploy.rg2"].divider == 2
    assert rgs["Deploy.rg1"].members == [("Deploy.tlm", "Run")]
    # call arguments resolve through constants defined in the topology .cpp
    assert d.instances["Deploy.rg2"].settings["resolved_args"]["RG_CONTEXT_BASE"] == 7
    # buffer handlers are read from the C++ next to the component's .fpp
    assert d.instances["Deploy.consumer"].settings["buffer_forwards"] == {"dataIn": ["dataReturnOut"]}
    # a driver's read thread comes from its start() call
    assert d.instances["Deploy.driver"].settings["thread"] == {"priority": 12, "cpu": 1}


def test_static_findings(mini_deployment):
    r = analyze(mini_deployment)
    got = rules(r)
    for expected in [("Q001", "Deploy.health"), ("B001", "Deploy.pool"), ("B002", "Deploy.pool"), ("B009", "Deploy.pool"),
                     ("C002", "Deploy.comQueue"), ("C001", "Deploy.comQueue"), ("C003", "Deploy.comQueue"), ("R001", "Deploy.rg1")]:
        assert expected in got, expected
    q = next(f for f in r.findings if f.rule == "Q001")
    assert q.severity == "error" and q.current == 2 and q.suggested == 5
    b = next(f for f in r.findings if f.rule == "B001")
    assert b.suggested == 1024
    # No telemetry rules without telemetry
    assert not {"B006", "B007", "C006", "R002"} & {f.rule for f in r.findings}


def test_telemetry_findings(mini_deployment, mini_telemetry):
    r = analyze(mini_deployment, Options(), mini_telemetry)
    got = {f.rule for f in r.findings}
    assert {"B006", "B007", "C005", "C006", "R002", "R003"} <= got
    pool_item = next(i for i in r.items if i.category == "buffer-pool")
    assert pool_item.observed == 6 and pool_item.suggested == nice(6 * 1.25)


def test_hints(tmp_path, mini_deployment):
    h = tmp_path / "hints.toml"
    h.write_text('margin = 2.0\n[alloc]\n"Deploy.driver" = 200\n[burst]\n"Deploy.health.PingReturn" = 1\n[ignore]\nrules = ["R001"]\n')
    opts = load_hints(str(h))
    r = analyze(mini_deployment, opts)
    got = {f.rule for f in r.findings}
    assert "B001" not in got  # 200 B fits in the 256 B bin
    assert "Q001" not in got  # burst overridden to 1
    assert "R001" not in got  # ignored
    assert opts.margin == 2.0


def test_cli_outputs_and_exit_codes(tmp_path):
    html, js = tmp_path / "r.html", tmp_path / "r.json"
    rc = main(["analyze", str(DEPLOY), "--html", str(html), "--json", str(js), "-q"])
    assert rc == 1  # errors present
    data = json.loads(js.read_text())
    assert data["deployment"]["topology"] == "Deploy.Deploy"
    assert data["summary"]["error"] >= 4
    text = html.read_text()
    assert "report-data" in text and "cytoscape" in text and "Deploy.Deploy" in text
    assert "</script" not in text.split('id="report-data">', 1)[1].split("</script>", 1)[0]
    assert main(["analyze", str(DEPLOY), "--fail-on", "never", "-q"]) == 0


def test_cli_bad_topology():
    assert main(["analyze", str(DEPLOY), "--topology", "Nope", "-q"]) == 2


def test_nice_rounding():
    assert [nice(x) for x in (0.2, 1, 9.1, 11, 51, 201, 1001)] == [1, 1, 10, 15, 60, 250, 1100]


def test_base_rate_inferred_from_rate_group_names():
    from fprime_sizer.model import Deployment, RateGroup
    d = Deployment(name="x", topology="x", deployment_dir=".", fprime_root=None)
    d.rate_groups = [RateGroup("Deploy.rg1Hz", "Svc.ActiveRateGroup", None, 1, 64, None, 11),
                     RateGroup("Deploy.rg64Hz", "Svc.ActiveRateGroup", None, 0, 1, None, 10)]
    analyze(d)
    assert d.base_rate_hz == 64 and d.base_rate_inferred and not d.base_rate_assumed
    assert {r.instance: r.rate_hz for r in d.rate_groups} == {"Deploy.rg1Hz": 1.0, "Deploy.rg64Hz": 64.0}
