"""Integration test against a real F´ checkout: set FPRIME_ROOT to run it."""

import os
from pathlib import Path

import pytest

ROOT = os.environ.get("FPRIME_ROOT")
REF = Path(ROOT or ".") / "TestDeploymentsProject" / "Ref"
pytestmark = pytest.mark.skipif(not ROOT or not REF.is_dir(), reason="set FPRIME_ROOT to an F´ v4 checkout")


def test_ref_deployment():
    from fprime_sizer.analysis import analyze
    from fprime_sizer.fpp_loader import load
    from fprime_sizer.project import discover

    d = load(discover(REF))
    assert d.topology == "Ref.Ref"
    assert d.instances["ComCcsds.comQueue"].queue_size == 50
    pool = next(p for p in d.pools if p.instance == "ComCcsds.commsBufferManager")
    assert [(b.size, b.count) for b in pool.bins] == [(2048, 20), (3000, 30)]
    cq = d.comqueues[0]
    assert [e.depth for e in cq.entries] == [200, 500, 100]
    assert sorted(r.divider for r in d.rate_groups) == [1, 2, 4]
    r = analyze(d)
    assert r.counts()["error"] == 0
