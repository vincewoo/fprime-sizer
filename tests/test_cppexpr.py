from fprime_sizer import cppexpr

CONSTS = {"A.B.size": 256, "Ports.EVENTS": 0, "Ports.NUM_CONSTANTS": 2, "FW_COM_BUFFER_MAX_SIZE": 512}


def res(name):
    return CONSTS.get(name)


def test_evaluate_arithmetic_and_symbols():
    assert cppexpr.evaluate("A::B::size * 2 + 0x10", res) == 528
    assert cppexpr.evaluate("Ports::NUM_CONSTANTS + 1", res) == 3
    assert cppexpr.evaluate("static_cast<U32>(FW_COM_BUFFER_MAX_SIZE) / 4u", res) == 128
    assert cppexpr.evaluate("(U32) 100UL", res) == 100
    assert cppexpr.evaluate("Unknown::thing + 1", res) is None
    assert cppexpr.evaluate("", res) is None
    assert cppexpr.evaluate("010 + 001", res) == 9  # C++ octal literals
    assert cppexpr.evaluate("0", res) == 0


def test_extract_bins_and_entries():
    code = """
    // comment bins[9].bufferSize = 1;
    bins.bins[0].bufferSize = A::B::size;
    bins.bins[0].numBuffers = 4;
    configurationTable.entries[Ports::EVENTS].depth = 10;
    configurationTable.entries[Ports::NUM_CONSTANTS + 0].priority = 2;
    """
    bins = cppexpr.extract_bins(code)
    assert bins == {"0": {"bufferSize": "A::B::size", "numBuffers": "4"}}
    entries = cppexpr.extract_entries(code)
    assert entries["Ports::EVENTS"]["depth"] == "10"
    assert entries["Ports::NUM_CONSTANTS + 0"]["priority"] == "2"


def test_find_calls_and_dividers():
    code = 'Ns::frameAccumulator.configure(det, 1, alloc, Cfg::size); other.configure(x);\n' \
           'Svc::RateGroupDriver::DividerSet divs{{{1, 0}, {2, 0}, {4, 1}}};'
    assert cppexpr.find_calls(code, "Ns::frameAccumulator", "configure") == [["det", "1", "alloc", "Cfg::size"]]
    assert cppexpr.extract_divider_sets(code) == {"divs": [("1", "0"), ("2", "0"), ("4", "1")]}
    assert cppexpr.using_namespaces("using namespace ComCcsds;") == ["ComCcsds"]


def test_bin_initializer_and_consts():
    code = """
    static const U32 ALLOC = 1024;
    static const Svc::BufferManager::BufferBins BINS = { { ALLOC, 20 } };
    """
    assert cppexpr.extract_cpp_consts(code)["ALLOC"] == "1024"
    assert cppexpr.extract_bin_initializers(code) == {"BINS": {"0": {"bufferSize": "ALLOC", "numBuffers": "20"}}}


def test_bins_in_struct_initializer():
    code = """
    struct Config { Svc::BufferManager::BufferBins bins; U16 id; };
    static const Config small = { .bins = { { 64 * KB, 4 }, { 1024, 8 } }, .id = 3 };
    static const Config dp = {
        .bins = { { Fw::DpContainer::getPacketSizeForDataSize(Cfg::Size), Cfg::Count } },
        .id = 4
    };
    """
    got = cppexpr.extract_bin_initializers(code)
    assert got["small.bins"] == {"0": {"bufferSize": "64 * KB", "numBuffers": "4"}, "1": {"bufferSize": "1024", "numBuffers": "8"}}
    assert got["dp.bins"] == {"0": {"bufferSize": "Fw::DpContainer::getPacketSizeForDataSize(Cfg::Size)", "numBuffers": "Cfg::Count"}}


def test_dp_packet_size_for_data_size():
    r = {"Fw.DpContainer.MIN_PACKET_SIZE": 67, "Cfg.Size": 1000}.get
    assert cppexpr.evaluate("Fw::DpContainer::getPacketSizeForDataSize(Cfg::Size)", r) == 1067
    assert cppexpr.evaluate("2 * Fw::DpContainer::getPacketSizeForDataSize(Cfg::Size + 8)", r) == 2150
    assert cppexpr.evaluate("Fw::DpContainer::getPacketSizeForDataSize(Unknown)", r) is None


def test_expand_entry_code_loop_and_alias():
    code = """
    for (FwIndexType i = 0; i < Svc::ComQueue::COM_PORT_COUNT; i++) {
        t.entries[i].depth = Cfg::unused;
        t.entries[i].priority = 1;
    }
    Svc::ComQueue::QueueConfigurationEntry& hub = t.entries[Svc::ComQueue::COM_PORT_COUNT + 0];
    hub.depth = 5;
    hub.priority = 0;
    """
    consts = {"Svc.ComQueue.COM_PORT_COUNT": 2, "Cfg.unused": 1}
    entries = cppexpr.extract_entries(cppexpr.expand_entry_code(code, consts.get))
    assert entries["0"] == {"depth": "Cfg::unused", "priority": "1"}
    assert entries["1"]["depth"] == "Cfg::unused"
    assert entries["Svc::ComQueue::COM_PORT_COUNT + 0"] == {"depth": "5", "priority": "0"}


def test_enum_constants():
    code = """
    enum {
      STORE_SIZE = 64,   // bytes
      QUEUE_SIZE = 6,
      MGR_ID = 201
    };
    enum class Mode : U8 { A, B = 5, C };
    """
    c = cppexpr.extract_cpp_consts(code)
    assert (c["STORE_SIZE"], c["QUEUE_SIZE"], c["MGR_ID"]) == ("64", "6", "201")
    assert (c["A"], c["B"], c["C"]) == ("0", "5", "6")


def test_config_headers_read_bool_flags(tmp_path):
    from fprime_sizer import config_headers

    (tmp_path / "PassiveRateGroupCfg.hpp").write_text(
        "namespace Svc {\nnamespace PassiveRateGroupCfg {\nconstexpr bool PortCycleTime = false;\nconstexpr bool Other = true;\n}\n}\n")
    values, _ = config_headers.read_config([tmp_path], lambda n: None)
    assert values["PortCycleTime"] == 0 and values["Other"] == 1


def test_find_calls_ignores_comments_inside_arguments():
    code = "Ns::acc.configure(det, 1, alloc, /* frame buffer size */ 128 // bytes\n);"
    assert cppexpr.find_calls(code, "Ns::acc", "configure") == [["det", "1", "alloc", "128"]]


HANDLERS = """
void Mgr::recvIn_handler(FwIndexType portNum, Fw::Buffer& buf, const Drv::ByteStreamStatus& status) {
    if (status == OK) { this->parse(buf.getData(), buf.getSize()); }
    // this->stash(buf);
    this->recvReturnOut_out(0, buf);
}
void Mgr::fwdIn_handler(FwIndexType portNum, Fw::Buffer& fwBuffer) {
    if (fwBuffer.getSize() == 0) { this->bufferReturn_out(0, fwBuffer); return; }
    this->dataOut_out(static_cast<FwIndexType>(portNum), fwBuffer, ctx);
}
void Mgr::keepIn_handler(FwIndexType portNum, Fw::Buffer& buffer) {
    this->m_queue.enqueue(buffer);
}
void OtherMgr::recvIn_handler(FwIndexType portNum, Fw::Buffer& b) { this->m_held = b; }
"""


def test_buffer_forwards_from_handler_code():
    assert cppexpr.buffer_forwards(HANDLERS, "Mgr", "recvIn") == ["recvReturnOut"]
    assert cppexpr.buffer_forwards(HANDLERS, "Mgr", "fwdIn") == ["bufferReturn", "dataOut"]
    assert cppexpr.buffer_forwards(HANDLERS, "Mgr", "keepIn") is None  # stored: unknown
    assert cppexpr.buffer_forwards(HANDLERS, "OtherMgr", "recvIn") is None
    assert cppexpr.buffer_forwards(HANDLERS, "Mgr", "missingIn") is None
