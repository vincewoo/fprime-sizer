// Rate group dividers: rg1 runs every tick, rg2 every second tick.
Svc::RateGroupDriver::DividerSet rateGroupDivisorsSet{{{1, 0}, {2, 0}}};
static const U32 RG_CONTEXT_BASE = 7;

void configureTopology() {
    Deploy::rgDriver.configure(rateGroupDivisorsSet);
    Deploy::rg2.configure(RG_CONTEXT_BASE);
    // no buffer_size argument: TcpClient default (1024) applies
    Deploy::driver.configure("127.0.0.1", 50000);
}
