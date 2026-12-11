// Rate group dividers: rg1 runs every tick, rg2 every second tick.
Svc::RateGroupDriver::DividerSet rateGroupDivisorsSet{{{1, 0}, {2, 0}}};

void configureTopology() {
    Deploy::rgDriver.configure(rateGroupDivisorsSet);
    // no buffer_size argument: TcpClient default (1024) applies
    Deploy::driver.configure("127.0.0.1", 50000);
}
