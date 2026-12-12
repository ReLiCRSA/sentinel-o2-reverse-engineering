# Sentinel O2 Module — IR Link Reverse Engineering Plan

Status: **planning complete, awaiting hardware (TSOP4838)**
Working dir: `/home/werner/Projects/sentinel-o2-module` (currently empty)
Last updated: 2026-12-12

---

## 1. Objective

Reverse engineer the infrared sending unit of a Sentinel rebreather O2 monitoring system
and build an ESP32-based **monitor-only receiver** that decodes:

- three galvanic O2 cell readings
- battery state
- status / fault flags

Primary and backup senders must be decoded as two independent streams.

**Hard boundary: monitor-only.** Nothing reverse-engineered here may touch oxygen
injection control on a life-support device.

---

## 2. Established facts

| Fact | Consequence |
|---|---|
| Device is a Sentinel-family CCR; its optical link is **OptCom** (infrared, replaced hard-wired cabling) | Target is an IR broadcast link, 38 kHz class |
| Two senders: **primary and backup**, independent electronics | Two transmitter IDs / two frame formats possible; two watchdogs needed |
| Link is **simplex** — sender only transmits, never responds to the handset | No pairing/handshake/addressing protocol to discover. Payload meaning is independent of receiver state. No retransmit possible → self-synchronizing framing + staleness watchdog required |
| **Calibration lives only on the receiver.** Triggering calibration does not affect the sender | Sender payload is raw / uncalibrated. Pairing a payload field to a displayed value is permanent |
| Original receiver displays **ppO₂ to 0.01 ata** (`0.40`) | Target output granularity; 0.01 ata ≈ 0.43–0.67 mV at typical cell gain |
| Original receiver displays **per-cell mV** | Physical ground truth available for free → decode becomes *pairing*, not inference |
| Available gas states: **all cells in air**, **all cells at 40 % O₂**, **one cell spiked with 100 % O₂ while the others stay in air** | Cannot hold cells at different levels simultaneously; cannot spike a cell while loop is at 40 % |
| Cells **cannot be relied upon to differ** in output | Cell identification must come from *differential* stimulus, never from natural gain spread |
| Battery value cannot be easily changed | Battery field identified by elimination (constant while cells move) and by pairing against the displayed battery reading |

---

## 3. Sensor reference — Aii PSR-11-39-JD

Source: Analytical Industries data sheet (Dive Gear Express copy).

| Parameter | Value |
|---|---|
| Range | 0–100 % O₂, linear |
| Output in air (20.9 % O₂, 25 °C, 1 ATA) | **9–14 mV** |
| Accuracy / linearity | ±2 % of full scale |
| Response T90 | 6 s |
| Temp coefficient | compensated |
| Qualified | 1.8 ATA |
| Expected life | 42 months |
| Connector | 3.5 mm mini-jack (cells removable) |

**Derived scale:** 9–14 mV at 0.209 ATA → **43.1–67.0 mV per ATA**, cell-to-cell gain
spread up to 1.55×.

### Expected magnitudes per state (1 ATA)

| State | PO₂ | Expected mV |
|---|---|---|
| air | 0.209 | 9 – 14 |
| held 40 % | 0.400 | 17.2 – 26.8 |
| spiked with 100 % O₂ | 1.000 | 43.1 – 67.0 |
| 1.8 ATA (reference) | 1.800 | 77.6 – 120.6 |

Galvanic cells: absolute zero, linear in **partial pressure**, one-point calibratable.

---

## 4. Leading hypothesis (falsifiable, cheap to test)

OptCom is most likely **not** a consumer remote protocol. Prior art in the same lineage:

- **WO2014128231A1** — rebreather IR link: *"UART asynchronous serial communication
  protocol with 2400 BAUD. Logical 1 = infrared diode emits light for 0.42 ms at 38 kHz.
  Logical 0 = no light. Data package transmitted 0.5 to 2 times per s, and includes:
  status of the rebreather, readings of pO₂ sensors, readings of tank pressure sensors,
  reading of a CO₂ sensor, scrubber status, checksum."*
- **GB2427366A** — infrared link between rebreather base unit and handsets:
  *"All data is sent with CRC codes"*, multiple parallel copies of the same data.

**Working hypothesis:** 38 kHz carrier, UART-style 8N1 at ~1200–2400 baud,
fixed-length CRC-checked payload, several frames per second, one frame format per sender.

This is tested first in M2 because it is cheap to test. Nothing else in the plan depends
on it being true.

---

## 5. Capture hardware

### Decision

**Single receiver: Vishay TSOP4838 on GPIO27.** Awaiting delivery. The VS1838B currently
fitted is used only for firmware bring-up (TV-remote sanity check), no protocol conclusions
drawn from it.

### TSOP4838 characteristics that constrain the design (AGC2, "long burst, basic noise suppression")

| Rule | At 38 kHz |
|---|---|
| Carrier cycle | 26.3 µs |
| Minimum burst length: 10 cycles | **≈ 263 µs** — marks shorter than this are not received at all |
| Gap required after a 10–70 cycle burst: ≥ 14 cycles | ≈ 368 µs |
| Suppresses bursts longer than ~1.8 ms at high duty cycle | ≈ 68 cycles |
| Very long bursts need a gap of several × burst length somewhere in the stream | — |
| Max continuous short bursts | ~800–1400 / s |
| Sensitivity (Ee min) | 0.12 mW/m² typical |
| Directivity | ±45° |
| Output | active low, open collector, **pulls up to its own supply** |

### Baud-rate reach of this receiver (important limit)

| Baud | Bit time | Cycles/bit | Visible to TSOP4838? |
|---|---|---|---|
| 1200 | 833 µs | 31.7 | Yes, comfortably |
| 2400 | 417 µs | 15.9 | Yes (10-cycle min satisfied) |
| 4800 | 208 µs | 7.9 | **No — below 10-cycle minimum** |
| 9600 | 104 µs | 4.0 | No |

If the sender turns out to be ≥4800 baud, the TSOP4838 is deaf and a short-burst part
(TSOP1838 / TSOP1738, 6–10 cycle minimum) or a raw photodiode front end is required.
This is the first thing M1 establishes.

### Why an AGC part is a liability for unknown protocols

A receiver fails two ways:

- **False positive** (spurious pulses) → recoverable, filtered in software by the duration histogram.
- **False negative** (AGC classifies the data as disturbance and mutes) → **fatal**, corrupts bit counts, framing and checksum search.

Vishay: *"the higher the AGC, the better noise is suppressed, but the lower the code
compatibility."* Therefore: missing pulses are suspected before exotic encodings are
invented. AGC dropout detection is a first-class feature of M1, not an afterthought.

### Wiring

- Supply from **3V3, not VIN** — output pulls up to its own supply; 5 V would drive 5 V into GPIO27.
- 10 µF + 100 nF decoupling at the module; short leads (Vishay application circuit).
- GPIO27 as input; module provides idle-high.
- Short shroud over the lens: narrows field of view to the sender, reduces ambient false positives.
- Matte black backdrop behind the receiver; capture in a dim room; fixed distance and alignment.
- WiFi disabled during capture (timing jitter + noise). Log over UART at 921600.

### Escalation path (if TSOP4838 proves inadequate)

1. Short-burst part (TSOP1838 / TSOP1738) — accepts 6–10 cycle marks.
2. 56 kHz part (TSOP38256 / TSOP4856) as a **carrier probe**: if it hears the sender better, the carrier is not 38 kHz.
3. Raw envelope: IR photodiode (SFH 203FA / BPW21 / OPT201P) + transimpedance stage + comparator, captured on a logic analyzer or >20 MHz scope. **5 frames of raw envelope settles the protocol ID outright** — no AGC decisions involved.

---

## 6. Firmware design (M1)

ESP-IDF (tree present at `~/esp/esp-idf`, `add_path.sh` available). PlatformIO has only the
`native` platform installed.

### Two capture modes, run side by side

1. **RMT RX channel** — hardware-timed, 1 µs ticks
   - `signal_range_min_ns = 15000` (glitch gate)
   - `signal_range_max_ns = 60 000 000` (do not truncate long marks)
   - idle gap delimits frames; one symbol pair per mark/space
2. **Edge ISR + `esp_timer_get_time()`** — absolute µs timestamps of every transition
   - ground truth for idle durations; reveals AGC truncation and cumulative drift

If the two disagree on long marks, the module is lying.

### AGC-dropout detection (built into capture, not analysis)

1. **Frame-length histogram** — fixed-format protocol ⇒ sharply peaked symbol count. Spread = marks being eaten.
2. **Wall duration vs summed symbol durations** — if `t(last) − t(first)` > sum of durations, time was dropped inside the frame.
3. **RMT vs edge-ISR comparison** per frame.
4. **Repeatability** — same sender state captured 50× must give byte-identical frames. Variation = artifact.

### Capture file schema

```
# meta: device, firmware rev, date
# block: air | air_spike_c1 | air_spike_c2 | air_spike_c3 | p40
# settle_s: <seconds signal was stable before recording>
# distance_mm, angle_deg, ambient, supply
# sender: primary | backup | unknown
# display: ppO2=0.209 mv1=11.4 mv2=11.6 mv3=11.2 batt=...
frame,<seq>,<t0_us>,<t1_us>,<n_symbols>,<d0>,<d1>,<d2>,...
```

Duration convention: durations alternate mark (line low = carrier present), space (line high = dark).
Signed convention retained in raw file; normalised by the analysis tool.

---

## 7. Capture schedule

Each block held long enough to median over ≥ 60 s. T90 is 6 s but thermal/humidity
re-equilibration of a galvanic cell takes minutes, and cylinder gas arrives cold.

| # | State | Physical anchors | Purpose |
|---|---|---|---|
| 1 | **Static, all cells in air** | all three at 0.209 ATA | baseline; pairing of displayed values ↔ payload fields; frozen-state rule finds the counter |
| 2 | **All cells held at 40 %** | all three at 0.400 ATA | global differential Δ = 0.191 ATA; confirms all three fields move together |
| 3 | **Spike cell in socket 1 with 100 % O₂**, others in air | 1.000 / 0.209 / 0.209 | labels field ↔ socket; per-cell Δ = 0.791 ATA |
| 4 | release, re-baseline in air | | re-equilibrate |
| 5 | **Spike socket 2** | as above | labels second field |
| 6 | **Spike socket 3** | as above | labels third field |
| 7 | **Deliberate miscalibration** (receiver side) | calibrate at 0.400, then read in air; calibrate at 1.000, then read in air | measures OEM coefficient model |

### Rules

- **Cleanliness criterion for a spike:** the other two fields must remain flat. If they sag,
  the control loop responded and the capture is contaminated.
- **Spike upward, not downward.** Median/lowest-of-three voting is barely disturbed by one
  high cell (`median(1.000, 0.209, 0.209) = 0.209`); driving a cell low triggers injection
  and drags the other two.
- Expect a **sensor-disagreement alarm** during spikes (1.000 vs 0.209 is a large spread).
  Capture it — status/fault fields flipping is the cheapest way to find the flag byte.
- Run air → 40 % in one direction within a single thermally soaked session; do not interleave.
- Label cells permanently (A/B/C) and log socket arrangement in every block header.
- Do not run the unit with a cell unplugged for long; an open input likely reads as a fault.
- **Safety:** bench only for miscalibration tests. Restore a correct air calibration afterwards,
  log it, verify it, and never dive until verified. Never dive during gas experiments.

---

## 8. Analysis pipeline

Python 3.14 available; numpy/pandas **not installed** — either pip-install them or keep the
pipeline stdlib-only.

### Stage A — quantify

Histogram all mark and space durations, cluster, compute candidate bit time `T` (GCD-like),
report residual spread. A real protocol clusters within a few percent.

### Stage B — classify encoding family

| Signature | Family |
|---|---|
| constant marks, two discrete space lengths | mark/space (NEC-like) |
| all durations equal, information in transitions | biphase (RC5 / Manchester) |
| uniform bit time, frames separated by ≥ 1 `T` idle, start bit then stop bit | **UART 8N1** ← hypothesis to test first |

UART scan: for every candidate bit time 200–2000 µs × every phase offset × both idle
polarities, resample and count valid 8N1 frames. A genuine UART appears as a cliff in the
score.

### Stage C — framing and integrity

- fixed frame length?
- preamble / sync byte?
- **frozen-state rule** (valid because the link is simplex): during a static capture, a field
  that changes while nothing physical has changed can only be a counter, tick, or a decode error.
  - constant → data or padding
  - monotonically incrementing → sequence number / transmission counter
  - toggling between two values → toggle bit / heartbeat flag
  - irregular while everything else frozen → suspect framing first
- a field differing stably between the two senders → **device ID (primary vs backup)**
- checksum sweep: XOR, additive, CRC-8 (0x07, 0x31, 0x1D, 0x8D), CRC-16 (0x8005, 0x1021),
  over every field span. **M3 is done when a checksum matches every captured frame with zero misses.**

### Stage D — pairing against displayed values (primary method)

The original receiver displays per-cell mV, ppO₂ and battery. For each frame, extract every
plausible integer window — 8-bit and 16-bit, big-endian and little-endian, every byte offset,
plus nibble-packed and 12-bit-ADC-aligned variants — and score against the simultaneously
displayed numbers. Scales to test: `mV×1`, `mV×10`, `mV×100`, `mV×1000`.

Expected: each cell field a 16-bit value near **100–700 if mV×10**, three fields close together.

Three displayed numbers per frame (plus battery, plus ppO₂) means a wrong candidate has almost
no chance of matching everything at once.

### Stage E — differential physics tests (offset-, gain-, unit-agnostic)

Available differentials:

```
Δ_global (air → 40 %)          = 0.191 ATA   (all three cells)
Δ_spike  (air → spiked cell)   = 0.791 ATA   (one cell)
```

Per-cell scale estimates:

```
g_spike  = Δ_spike  / 0.791
g_global = Δ_global / 0.191
```

**Four independent acceptance tests:**

1. `g_spike ≈ g_global` — two unrelated experiments give the same scale factor → over-determined proof of linearity.
2. `Δ_spike / Δ_global ≈ 0.791 / 0.191 = 4.14` — no scaling, gain or units in the expression.
3. Predict then measure the 40 % value per cell:
   `v@40 = v@air + Δ_spike × (0.191 / 0.791) = v@air + 0.24147·Δ_spike`
4. **Extrapolate to zero:** `v@0 = v@air − g_spike × 0.209`. A galvanic cell has absolute
   zero, so this must land near zero. Strongest test in the set — a wrong decode would not
   satisfy it by accident.

Also validate the mV display itself against physics:

```
mV(air)              ≈ 9–14 mV          (Aii spec)
mV(40 %)  / mV(air)  should = 1.914
mV(spike)  / mV(air)  should = 4.785
```

If those fail, the "mV" shown by the receiver is derived, not raw — must be known before building on it.

### Stage F — voting function

If a consensus/voted ppO₂ field exists:

- spike one cell high (1.000 / 0.209 / 0.209): consensus unchanged → **median or min-of-three**;
  consensus rises to 0.472 → **mean of three**.
- **Known limitation:** median vs min-of-three cannot be separated with available states
  (both equal 0.209). Separating them requires driving one cell low, which is not available.
  Record as an open point; do not guess.

---

## 9. Calibration model (receiver-side)

Calibration coefficients live in the receiver, so **our module owns them**.

```
k_i = 20.9 % / raw_i(air)      equivalently  k_i = 0.209 ata / mV_i(air)
ppO2_i = k_i × mV_i
```

### Measuring the OEM model by deliberate miscalibration

Calibrate while a cell is at PO₂ `P_cal` (deliberately wrong), then read the display in air.
For a pure multiplicative gain with no offset:

```
displayed_in_air = 0.209² / P_cal
```

| Calibrate while cell at | Predicted display in air |
|---|---|
| 0.400 ATA | **0.11** |
| 1.000 ATA (spiked cell) | **0.04** |

Run both. Two equations → solve for gain and any additive offset. If measurements land on
0.11 and 0.04, the OEM model is pure gain and one coefficient per cell is fully characterized.

If the handset **refuses** to calibrate while a cell reads 1.000 ATA, that range guard reveals
the OEM's expected air mV window — independent evidence for the payload's mV scaling.

### Accuracy budget

`k_i = 0.209 / mV_air` with mV in 10–14: a 0.1 mV reading error propagates to ~1–2 % in ppO₂.
Cell accuracy is ±2 % FS. **One-point air calibration is already sufficient** — the sensor
limits accuracy before the arithmetic does. The 40 % state is captured to *prove* linearity,
not to improve the fit.

Display target: 0.01 ata ≈ 0.43–0.67 mV ⇒ **0.1 mV payload resolution is sufficient** for a 16-bit field.

---

## 10. Acceptance criteria (definition of "decoded")

- [ ] Every captured frame parses to a fixed structure with no leftovers.
- [ ] Checksum matches **all** frames, zero false positives.
- [ ] Frame structure byte-identical across repeated captures of the same sender state.
- [ ] Each of the three cell fields pairs with a displayed mV, confirmed by a spike moving exactly one field and exactly one displayed mV by 4.785×.
- [ ] `g_spike ≈ g_global` within noise; `Δ_spike/Δ_global ≈ 4.14`.
- [ ] Extrapolated zero lands near zero.
- [ ] Battery field identified (constant while cells move; pairs with displayed battery reading; monotone decline over a long session; differs between primary and backup).
- [ ] Primary and backup distinguished by an ID/counter field, each with its own watchdog.
- [ ] **Loopback proof:** a frame synthesized on an RMT TX channel + IR LED is received and decoded by our own module, confirming bit time and polarity end to end.

---

## 11. Receiver implementation (M5)

Simplex link ⇒ everything must be in every frame, and the receiver is defensive alone:

- **Self-synchronizing framing** — join at arbitrary byte offset; boundaries from preamble +
  validating checksum, not timing alone.
- **Staleness watchdog** — sequence number must advance; a frozen stream is announced loudly.
  "No data" and "zero oxygen" must never look identical to the diver.
- **Two independent streams** — primary and backup, separate IDs, separate watchdogs. If only
  one is heard, say so rather than silently substituting.
- **Calibration persisted per cell** + recalibration action exposed (cells drift; coefficients
  are only as fresh as the last calibration).
- Output: serial and/or OLED, ppO₂ to 0.01 ata to match the original display.
- Optional raw-mV view for diagnostics.

---

## 12. Known risks and mitigations

| Risk | Mitigation |
|---|---|
| Carrier is 40 kHz or 56 kHz, TSOP4838 is marginal | Bring-up with a known 38 kHz remote first; 56 kHz probe part if suspicion arises |
| Baud ≥ 4800 → marks below the 10-cycle minimum, module is deaf | Detect in M1; escalate to short-burst part or raw photodiode front end |
| AGC mutes on long marks / continuous carrier (idle-mark UART) | Long-mark truncation detection (§6); generous `signal_range_max_ns`; photodiode escalation |
| Sender idles with LED lit → invisible to any TSOP | Same escalation path |
| Sender cadence exceeds ~800–1400 bursts/s → AGC dropout | Frame-length + duration-consistency checks; measure cadence in M1 |
| Control loop responds during a spike, contaminating other cells | Spike upward only, short holds, require other two fields flat, bench state with injection inactive (manual/bypass/sensor-disable) |
| Temperature drift between blocks masquerading as nonlinearity | Single soaked session, ≥60 s settle, one-direction state order, log temperature if available |
| Battery sag changes sender ADC reference → all cell counts drift together | Long static capture at fixed gas; look for common-mode drift tracking the battery field; normalize if found |
| Cells matched → no free labelling | Differential stimulus only; never rely on gain spread |
| Timing jitter from module (±1 carrier cycle ≈ 26 µs) | Quantize to bit time; never compare raw durations exactly |
| Cell aging/drift invalidates stored coefficients | Freshness stamp on calibration; recalibrate action exposed |

---

## 13. Open questions

1. **Sender cadence** — frames per second (unknown until M1).
2. **Exact sender identity** — Sentinel LSS Level 3 / Expedition / VMS Redbare / Hollis Explorer. Affects whether OptCom feeds handsets, HUD, or both.
3. **ppO₂ shown per cell or as one voted value** (determines whether a consensus field exists).
4. **Decimals on the displayed mV** (`11` vs `11.4`) — sets payload LSB size.
5. **Battery display format** — volts / percent / bars, and resolution. If volts with decimals, the battery field is paired by the same method as the cells and never needs to be disturbed.
6. **Any other displayed value** — temperature, scrubber status, alarms, depth, tank pressure. Each is a field paired by arithmetic.
7. **Median vs min-of-three voting** — unresolvable with available states.
8. **PO₂ (ata) vs %O₂ in the payload** — indistinguishable at constant 1 ATA. Resolve from display units (`0.40`) or from a pressure change. Affects formatting only, not the decode.
9. **Whether the sender transmits duplicated copies of the payload per burst** (GB2427366 describes multiple parallel copies) — affects frame parsing and validation.
10. **Does calibration persist, and is it per-cell independent / can a single cell be calibrated alone.**

---

## 14. Repo layout

```
sentinel-o2-module/
├── firmware/                 ESP-IDF component
│   ├── CMakeLists.txt
│   ├── main/
│   │   ├── ir_capture.c      RMT RX + edge-ISR modes, CSV out
│   │   ├── ir_decode.c       framing, checksum, field extraction
│   │   └── display.c         serial / OLED output, watchdogs
│   └── components/
├── tools/                    Python analysis
│   ├── ingest.py             capture files → frames
│   ├── quantize.py           duration histogram → bit time
│   ├── classify.py           encoding-family tests + UART scan
│   ├── framing.py            preamble / counter / ID / CRC sweep
│   ├── pairing.py            payload windows ↔ displayed values
│   ├── physics.py            Δ ratios, extrapolated zero, acceptance tests
│   └── replay.py             synthesize frames for loopback proof
├── captures/                 raw CSV + block metadata + display readings
├── data/
│   └── displayed.csv         observed receiver readings (the pairing targets)
└── docs/
    ├── PROTOCOL.md           findings with confidence levels per claim
    └── SESSIONS.md           experiment log
```

Every claim in `PROTOCOL.md` tagged **confirmed / strong / tentative**, with the capture
files and experiments that support it.

---

## 15. Milestones

| Milestone | Content | State |
|---|---|---|
| **M0** | Repo layout, ESP-IDF capturer written, CSV schema, analysis skeleton | **can start now**, independent of hardware |
| **M1** | Bring-up: TV-remote NEC timing check (±1 carrier cycle) with VS1838B → firmware/timing path proven. Then with TSOP4838: is the sender visible at all? symbol counts consistent? cadence measured? AGC dropout present? | blocked on TSOP4838 for sender work |
| **M2** | Quantize → bit time → encoding family verdict (confirm or kill UART-8N1) | after M1 |
| **M3** | Framing: fixed length, preamble, sequence counter, primary/backup ID, checksum that matches every frame | after M2 |
| **M4** | Field labelling: pairing against displayed mV/ppO₂/battery + gas blocks + miscalibration test; physics acceptance tests pass | after M3 |
| **M5** | Receiver implementation, calibration persistence, watchdogs, loopback proof | after M4 |

---

## 16. Immediate next actions

1. **Send a batch of displayed readings** (`data/displayed.csv`) — ppO₂, per-cell mV, battery,
   anything else shown — with what was happening at each reading. The pairing harness is built
   around exactly this table.
2. Confirm open questions 3–6 (display fields, decimals, battery format).
3. Write M0 (firmware + analysis skeleton) — no hardware needed.
4. On TSOP4838 arrival: M1 bring-up, then M2.
