Design a dual-supply CAN FD physical layer transceiver for a shared bus with 5 Mb/s data, fault recovery and wake filtering using GF180MCU and Xyce.

Twelve deterministic TT mismatch samples (per-instance-path SHA-256 MOS offsets) cover receiver hysteresis and two-node 5 Mb/s traffic. Across all bus runs, recessive differential residual must stay within 15 mV, dominant common-mode error within 20 mV (whole-trace common-mode excursion within 650 mV), and delay spread within 18 ns per trace. The RXD delay limit is 32 ns at 5 Mb/s and 55 ns at 500 kb/s; receiver hysteresis must stay within 80–280 mV, fault short current within 150 mA, standby current within 550 µA, and active node power within 260 mW.

Submit only `/app/circuit.spi` implementing `.subckt canfd_bus_trx vcc vio vss txd rxd canh canl stb`.

Read `/app/spec/README.md`. Author and run your own local `Xyce` testbenches in the container.
