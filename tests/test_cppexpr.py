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
