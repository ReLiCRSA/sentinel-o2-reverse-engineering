# selftest/ — loopback transmitter self-test (IR OUTPUT)

**AGENTS.md rule 2.** This directory is the only transmit code in the repository.
It drives an IR LED so we can loop a *known* signal through *our own* receiver chain.
It is not the receiver build (`../firmware` is), not a dive device, and must never be
flashed on a set that is used in the water. After a loopback session, reflash
`../firmware`.

## What it proves (docs/PLAN.md §10, "loopback proof")

The board transmits a known UART-8N1 stream (11-byte payload, CRC-8 0x07, ID 0xA5,
bit time from config — default 417 µs = 2400 baud, 38 kHz carrier via RMT) while the
same board captures on GPIO27 with the identical edge-mode measurement path as the
receiver build. Ground truth (`# TXn,...` lines, printed per frame) and capture
(`# F,...` lines) land in one tool-parseable log. Acceptance:

1. `quantize.py` recovers the configured bit time (known-answer test);
2. `classify.py` finds the 8N1 cliff with ~100 % validity at that T (polarity check:
   the loopback is emitted with the capture-format convention — MARK = carrier ON —
   so `carrier=0` must win; any other winner is a wiring/inversion fault);
3. every captured frame's payload bytes equal the printed TX payload, byte for byte,
   CRC included;
4. `capture_io.py` integrity stays clean — if long merged runs (> ~1.8 ms) get
   clipped by receiver AGC, the wall-vs-summed check *shows* it rather than hiding
   it (that is a measurement of the AGC, not a failure of the test).

## Wiring (bench only)

```
IR LED:  GPIO4 (CONFIG_IR_TX_GPIO) -> anode -> cathode -> 150-220 Ω -> GND
IR RX:   VS1838B/TSOP4838 OUT -> GPIO27, VCC -> 3V3, GND
distance LED <-> receiver: start at 20-30 cm (closer can saturate the AGC, PLAN §6)
```

## Build / run / analyse

```bash
source ~/esp/esp-idf/export.sh
cd selftest && idf.py set-target esp32 && idf.py build && idf.py -p /dev/ttyUSB0 flash
# console 921600; it emits ~60 frames then idles (reflash ../firmware afterwards)

# capture the whole session:
newgrp uucp -c "stty -F /dev/ttyUSB0 921600 raw -echo; timeout 60 cat /dev/ttyUSB0" \
    > captures/bulk/<date>_loopback.frames.csv

python3 tools/capture_io.py     captures/bulk/<date>_loopback.frames.csv
python3 tools/quantize.py       captures/bulk/<date>_loopback.frames.csv   # expect ~417 us
python3 tools/classify.py       captures/bulk/<date>_loopback.frames.csv   # expect UART HOLDS
# byte-exactness: compare each '# F,' frame parsed at the recovered T against the
# matching '# TXn,' payload (do this with a short python snippet or pairing stage)
```

## Safety

- Bench only, LED pointed at our own receiver. Nothing in this repo may transmit
  control signals to a rebreather; this target only ever transmits *test patterns*
  to *our own decoder*.
- Console banner repeats the rule at every boot.
