"""Paths: single routes of a buffer or link message, shown in the report's Paths tab."""

import json
import os
from pathlib import Path

import pytest

from fprime_sizer.analysis import analyze
from fprime_sizer.report import html, json_out


def by_title(result):
    return {(p["kind"], p["title"]): p for p in result.paths}


def names(p):
    return [s["instance"] for s in p["stages"]]


def finding_rules(result, p):
    """(rule, stages) of a path's findings, leaving out stack findings (the mini fixture's 8 KiB stacks raise S003)."""
    return {(result.findings[x["i"]].rule, tuple(x["stages"])) for x in p["findings"] if result.findings[x["i"]].category != "stack"}


def test_mini_paths(mini_deployment):
    r = analyze(mini_deployment)
    paths = by_title(r)
    assert set(paths) == {
        ("uplink", "driver → consumer"),
        ("downlink", "tlm → comQueue comPacketQueueIn[0]"),
        ("downlink", "w1 → comQueue comPacketQueueIn[1]"),
        ("buffer", "driver → consumer"),
        ("rategroup", "rg1 → tlm"),
        ("rategroup", "rg2 → health"),
    }
    ids = [p["id"] for p in r.paths]
    assert len(ids) == len(set(ids))

    up = paths[("uplink", "driver → consumer")]
    assert names(up) == ["Deploy.driver", "Deploy.consumer"]
    assert up["stages"][0]["allocates"] == [{"pool": "Deploy.pool", "size": 1024}]
    via = mini_deployment.connections[up["stages"][1]["via"]]
    assert (via.src_port, via.dst_port, via.dst_kind) == ("recv", "dataIn", "async")
    # pool findings sit on the allocating stage, queue findings on the queue
    assert ("B001", (0,)) in finding_rules(r, up)
    assert ("Q005", (1,)) in finding_rules(r, up)

    buf = paths[("buffer", "driver → consumer")]
    assert [s.get("holds") for s in buf["stages"]] == [[{"n": 1, "what": "allocated"}], [{"n": 3, "what": "queue"}]]
    assert buf["held_total"] == 4


def test_comqueue_findings_follow_their_entry(mini_deployment):
    r = analyze(mini_deployment)
    paths = by_title(r)
    e0 = paths[("downlink", "tlm → comQueue comPacketQueueIn[0]")]
    e1 = paths[("downlink", "w1 → comQueue comPacketQueueIn[1]")]
    assert e0["stages"][1]["entry"] == {"port": "comPacketQueueIn", "index": 0, "depth": 1, "priority": 0}
    assert {rule for rule, _ in finding_rules(r, e0)} == {"C001"}
    assert {rule for rule, _ in finding_rules(r, e1)} == {"C002"}
    c001 = next(f for f in r.findings if f.rule == "C001")
    assert c001.scope == ["comPacketQueueIn[0]"]


def test_pool_findings_are_scoped_to_allocators(mini_deployment):
    r = analyze(mini_deployment)
    b001 = next(f for f in r.findings if f.rule == "B001")
    assert b001.scope == ["Deploy.driver"]
    b002 = next(f for f in r.findings if f.rule == "B002")
    assert b002.scope == []  # bin order concerns the whole pool


def test_paths_in_outputs(mini_deployment):
    r = analyze(mini_deployment)
    data = json.loads(json.dumps(json_out.to_dict(r), default=str))
    assert [p["id"] for p in data["paths"]] == [p["id"] for p in r.paths]
    for p in data["paths"]:
        for s in p["stages"][1:]:
            c = data["connections"][s["via"]]
            assert c["dst"] == s["instance"]
        for x in p["findings"]:
            assert 0 <= x["i"] < len(data["findings"])
    page = html.render(r)
    assert 'data-tab="paths"' in page and 'id="tab-paths"' in page


# --------------------------------------------------------------------------- F´ Ref

ROOT = os.environ.get("FPRIME_ROOT")
REF = Path(ROOT or ".") / "TestDeploymentsProject" / "Ref"
needs_ref = pytest.mark.skipif(not ROOT or not REF.is_dir(), reason="set FPRIME_ROOT to an F´ v4 checkout")


@pytest.fixture(scope="module")
def ref_result():
    from fprime_sizer.fpp_loader import load
    from fprime_sizer.project import discover

    return analyze(load(discover(REF)))


@needs_ref
def test_ref_uplink(ref_result):
    paths = by_title(ref_result)
    up = paths[("uplink", "comDriver → fileUplink")]
    assert names(up) == ["Ref.comDriver", "ComCcsds.comStub", "ComCcsds.frameAccumulator", "ComCcsds.tcDeframer",
                         "ComCcsds.spacePacketDeframer", "ComCcsds.fprimeRouter", "FileHandling.fileUplink"]
    last = ref_result.deployment.connections[up["stages"][-1]["via"]]
    assert (last.src_port, last.dst_kind, last.queue_full) == ("fileOut", "async", "assert")
    # the router also passes commands on: a branch to the other uplink path
    assert [(b["at"], b["to"]) for b in up["branches"]] == [(5, "CdhCore.cmdDisp")]
    assert paths[("uplink", "comDriver → cmdDisp")]["id"] == up["branches"][0]["path"]


@needs_ref
def test_ref_downlink(ref_result):
    paths = by_title(ref_result)
    down = paths[("downlink", "tlmSend → comQueue comPacketQueueIn[1] → comDriver")]
    assert names(down) == ["CdhCore.tlmSend", "ComCcsds.comQueue", "ComCcsds.spacePacketFramer", "ComCcsds.aggregator",
                           "ComCcsds.framer", "ComCcsds.comStub", "Ref.comDriver"]
    # the driver allocates for what it receives, which is not this path
    assert "allocates" not in down["stages"][-1]
    assert down["stages"][2]["allocates"][0]["pool"] == "ComCcsds.commsBufferManager"


@needs_ref
def test_ref_buffer_holds_match_in_flight_bound(ref_result):
    """Every allocator's routes together hold exactly what B003 and the Buffer pools tab count."""
    routes = {}
    for p in ref_result.paths:
        if p["kind"] == "buffer":
            routes.setdefault((p["subject"], p["stages"][0]["instance"]), []).append(p)
    assert routes
    for (pool, alloc), ps in routes.items():
        stores = {}
        for p in ps:
            for s in p["stages"]:
                stores[s["instance"]] = sum(h["n"] for h in s.get("holds", []))
        item = next(i for i in ref_result.items if i.category == "buffer-pool" and i.target == pool)
        assert sum(stores.values()) == item.extra["requests"][alloc]["held"] == ps[0]["held_total"]


# --------------------------------------------------------------------------- buffer tracks and returns


def ports(result, via):
    cs = result.deployment.connections
    return [f"{cs[i].src.split('.')[-1]}.{cs[i].src_port}" for i in via]


def test_mini_tracks(mini_deployment):
    r = analyze(mini_deployment)
    up = by_title(r)[("uplink", "driver → consumer")]
    (t,) = up["tracks"]
    assert (t["from"], t["to"], t["owner"], t["pool"], t["size"]) == (0, 1, "Deploy.driver", "Deploy.pool", 1024)
    # the consumer hands it back to the driver, which deallocates it
    assert ports(r, t["return"]["via"]) == ["consumer.dataReturnOut", "driver.deallocate"]
    assert t["return"]["complete"] and t["return"]["to"] == "Deploy.pool"
    assert t["holds"] == [{"stage": 0, "n": 1, "what": "allocated"}, {"stage": 1, "n": 3, "what": "queue"}]
    # 4 held; no bin fits the 1024 B request
    assert t["budget"] == {"held": 4, "fits": 0, "pool_total": 6}
    # a ComQueue packet carries no buffer to track
    assert by_title(r)[("downlink", "tlm → comQueue comPacketQueueIn[0]")]["tracks"] == []


@needs_ref
def test_ref_uplink_hands_off_at_the_accumulator(ref_result):
    up = by_title(ref_result)[("uplink", "comDriver → fileUplink")]
    assert [(t["from"], t["to"], t["owner"]) for t in up["tracks"]] == [
        (0, 2, "Ref.comDriver"), (2, 6, "ComCcsds.frameAccumulator")]
    read, frame = up["tracks"]
    assert ports(ref_result, read["return"]["via"]) == [
        "frameAccumulator.dataReturnOut", "comStub.drvReceiveReturnOut", "comDriver.deallocate"]
    assert ports(ref_result, frame["return"]["via"]) == [
        "fileUplink.bufferSendOut", "fprimeRouter.dataReturnOut", "spacePacketDeframer.dataReturnOut",
        "tcDeframer.dataReturnOut", "frameAccumulator.bufferDeallocate"]
    assert frame["budget"]["held"] == 11  # the accumulator's buffer + a full fileUplink queue


@needs_ref
def test_ref_downlink_owners(ref_result):
    down = by_title(ref_result)[("downlink", "tlmSend → comQueue comPacketQueueIn[1] → comDriver")]
    assert [(t["from"], t["to"], t["owner"].split(".")[-1], t["pool"]) for t in down["tracks"]] == [
        (1, 2, "comQueue", None), (2, 3, "spacePacketFramer", "ComCcsds.commsBufferManager"),
        (3, 4, "aggregator", None), (4, 6, "framer", None)]
    # the driver sends synchronously: comStub returns the framer's buffer
    last = down["tracks"][-1]["return"]
    assert last["start"] == 5 and ports(ref_result, last["via"]) == ["comStub.dataReturnOut"]


@needs_ref
def test_ref_every_buffer_returns(ref_result):
    for p in ref_result.paths:
        for t in p["tracks"]:
            assert t["return"]["complete"], (p["title"], t["owner"])
    sg1 = by_title(ref_result)[("buffer", "dpMgr → SG1")]
    assert ports(ref_result, sg1["tracks"][0]["return"]["via"]) == [
        "SG1.productSendOut", "dpMgr.productSendOut", "dpBufferAccumulator.bufferSendOutDrain",
        "dpWriter.deallocBufferSendOut", "dpBufferAccumulator.bufferSendOutReturn"]


def test_mini_rate_groups(mini_deployment):
    r = analyze(mini_deployment)
    rg = by_title(r)[("rategroup", "rg1 → tlm")]
    assert rg["listed"] is True and rg["members"] == 1 and rg["group"] == "Rate groups"
    assert rg["stages"][-1]["member"] == {"order": 0, "of": 1}
    assert "rate_group" in next(s for s in rg["stages"] if s["instance"].endswith("rg1"))
    assert not [p for p in r.paths if p["kind"] == "message"]  # the only async data is on the buffer paths


@needs_ref
def test_ref_message_loop(ref_result):
    msgs = [p for p in ref_result.paths if p["kind"] == "message"]
    loop = next(p for p in msgs if names(p) == ["Ref.cmdSeq", "CdhCore.cmdDisp"])
    c = ref_result.deployment.connections[loop["loop"]["via"]]
    assert (c.src, c.src_port, c.dst, c.dst_port) == ("CdhCore.cmdDisp", "seqCmdStatus", "Ref.cmdSeq", "cmdResponseIn")
    assert loop["loop"]["to"] == 0
    # messages already on a link or buffer path are not repeated
    covered = {s["via"] for p in ref_result.paths if p["kind"] in ("uplink", "downlink", "buffer") for s in p["stages"]}
    assert not (covered & {s["via"] for p in msgs for s in p["stages"]}) - {None}


@needs_ref
def test_ref_rate_groups(ref_result):
    rgs = [p for p in ref_result.paths if p["kind"] == "rategroup"]
    listed = [p for p in rgs if p["listed"]]
    assert sorted(p["subject"] for p in listed) == ["Ref.rateGroup1Comp", "Ref.rateGroup2Comp", "Ref.rateGroup3Comp"]
    for p in listed:  # the listed entry is the worst member path of its rate group
        assert p["worst"] == max(q["worst"] for q in rgs if q["root"] == p["root"])
    rg1 = sorted((p for p in rgs if p["subject"] == "Ref.rateGroup1Comp"), key=lambda p: p["stages"][-1]["member"]["order"])
    assert [p["stages"][-1]["instance"] for p in rg1][:2] == ["Ref.SG1", "Ref.SG2"]
    assert names(rg1[0])[:2] == ["Ref.rateGroupDriverComp", "Ref.rateGroup1Comp"]
    assert len(rg1[0]["branches"]) == len(rg1) - 1
