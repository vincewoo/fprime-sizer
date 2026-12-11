from fprime_sizer import telemetry


def test_parse_formats():
    assert telemetry.parse_line("2026-01-01 00:00:00: A.b.HiBuffs = 7") == ("A.b.HiBuffs", 7)
    assert telemetry.parse_line("2026-01-01T00:00:00,A.b.comQueueDepth,[3, 0]") == ("A.b.comQueueDepth", [3, 0])
    assert telemetry.parse_line("2026-01-01T00:00:00,0x1 12345,A.b.RgMaxTime,0x2001,1234") == ("A.b.RgMaxTime", 1234)
    assert telemetry.parse_line("2026-01-01T00:00:00: A.b.CPU (0x10) 12.5 41.5") == ("A.b.CPU", 41.5)
    assert telemetry.parse_line("garbage") is None


def test_load_aggregates(mini_telemetry):
    tel = mini_telemetry
    assert tel.lines == 7
    assert tel.max_scalar("Deploy.pool", "HiBuffs") == 6
    assert tel.get("Deploy.pool", "HiBuffs").last == 6
    assert tel.get("Deploy.comQueue", "comManagedDropped").max == [5, 0]
    # unqualified instance lookup
    assert tel.max_scalar("Other.pool", "NoBuffs") == 3


def test_array_max_elementwise():
    st = telemetry.ChannelStats("x")
    st.update([1, 5])
    st.update([4, 2, 1])
    assert st.max == [4, 5, 1]
