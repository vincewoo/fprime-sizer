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


def test_dp_packet_overhead_matches_fprime():
    import fprime_sizer.fpp_loader as loader
    from fprime_sizer.project import discover

    seen = []
    orig = loader._buffer_pool

    def spy(ld, *args):
        seen.append((loader._dp_packet_overhead(ld), ld.alias_size("FwSizeStoreType", -1)))
        return orig(ld, *args)

    loader._buffer_pool = spy
    try:
        loader.load(discover(REF))
    finally:
        loader._buffer_pool = orig
    # Fw::DpContainer::Header::SIZE = descriptor 2 + id 4 + priority 4 + time 11 + proc type 1 + user data 32
    # + state 1 + FwSizeStoreType, plus two CRC32 digests
    overhead, size_store = seen[0]
    assert overhead == 55 + size_store + 8


BUILD = REF.parent / "build-fprime-automatic-native"


@pytest.mark.skipif(not (BUILD / "CMakeCache.txt").is_file(), reason="run `fprime-util generate` in TestDeploymentsProject")
def test_ref_as_built_matches_source_tree():
    from fprime_sizer.fpp_loader import load
    from fprime_sizer.project import discover

    src = load(discover(REF))
    built = load(discover(REF, build_dir=BUILD))
    assert built.build_dir == str(BUILD.resolve()) and built.build_checks == []
    assert built.constants == src.constants and built.config == src.config
    assert {k: (s["file"], s["line"]) for k, s in built.config_sources.items()} == \
        {k: (s["file"], s["line"]) for k, s in src.config_sources.items()}
