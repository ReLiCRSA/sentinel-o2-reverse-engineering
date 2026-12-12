# Sentinel O2 Module — IR Link Reverse Engineering Plan

Status: **M0 complete (repo + firmware + tools + selftest green). M1 blocked on TSOP4838 delivery.**
Working dir: `/home/werner/Projects/sentinel-o2-module`
Last updated: 2026-12-12

---

## 1. Objective

Reverse engineer the infrared link of a Sentinel-family CCR O2 sending unit
(**OptCom**) and build an ESP32 **monitor-only** receiver decoding:

- three galvanic O2 cell readings
- battery state
- status / fault flags

Primary and backup senders must be decoded as two independent streams.

**Hard boundary (AGENTS.md rule 2): monitor-only.** Nothing reverse-engineered
here may touch oxygen injection control on a life-support device. The only
transmit code in this repo is `selftest/`, a clearly-labelled loopback target.

---

## 2. Established facts (do not re-derive these)

| Fact | Consequence |
|---|---|
| Device is a Sentinel-family CCR; its optical link is **OptCom** (infrared, replaced hard-wired cabling) | Target is an IR broadcast link, 38 kHz class |
| Two senders: **primary and backup**, fully independent electronics | Two IDs / possibly two formats; two watchdogs |
| Link is **simplex** — the sender never reacts to anything the handset does | No handshake/pairing/addressing to find. Field↔display pairing is permanent. No retransmit → self-synchronizing framing + staleness watchdog required |
| **Calibration lives only on the receiver**; triggering it does not touch the sender | Payload is raw/uncalibrated. Our module owns per-cell coefficients |
| Original receiver displays **ppO₂ per cell, 1 decimal place** (`0.2`, `0.4`) | per-cell readings confirmed; the display quantizes to 0.1 ata, so mV is the finer pairing target |
| Original receiver displays **per-cell mV** | Physical ground truth for free → decode is *pairing*, not inference |
| Original receiver displays **battery as volts, 1 decimal** (`7.8`) | battery field pairs by the same arithmetic — no need to disturb the battery |
| Available gas states (only these): all cells in air (0.209 ATA); all cells at 40 % (0.400 ATA); one cell spiked with 100 % O₂ (1.000 ATA) while the others stay in air | Cannot hold cells at different levels simultaneously; cannot spike while loop is at 40 % |
| Cells **may be matched** | Identification by *differential* stimulus only, never by gain spread |
| Battery state cannot be easily changed | Identify battery field by elimination + pairing against the displayed battery reading |

---

## 3. Sensor reference — Aii PSR-11-39-JD

Source: Analytical Industries data sheet.

| Parameter | Value |
|---|---|
| Range | 0–100 % O₂, linear |
| Output in air (20.9 %, 25 °C, 1 ATA) | **9–14 mV** |
| Accuracy / linearity | ±2 % of full scale |
| Response T90 | 6 s |
| Temp coefficient | compensated |
| Qualified to | 1.8 ATA |
| Connector | 3.5 mm mini-jack (cells removable) |

Derived scale: 9–14 mV at 0.209 ATA → **43.1–67.0 mV per ATA**; cell-to-cell gain
spread up to 1.55×.

Expected magnitudes (1 ATA): air 9–14 mV · 40 % 17.2–26.8 mV · spike 43.1–67.0 mV.

Galvanic cells: absolute zero, linear in **partial pressure**, one-point calibratable.

---

## 4. Leading hypothesis (falsifiable, cheap to test)

OptCom is most likely **not** a consumer remote protocol. Prior art in the same lineage:

- **WO2014128231A1** — rebreather IR link: *"UART asynchronous serial communication
  protocol with 2400 BAUD. Logical 1 = infrared diode emits light for 0.42 ms at
  38 kHz. Logical 0 = no light. Data package transmitted 0.5 to 2 times per s,
  and includes: status of the rebreather, readings of pO₂ sensors, readings of
  tank pressure sensors, reading of a CO₂ sensor, scrubber status, checksum."*
- **GB2427366A** — infrared link between rebreather base unit and handsets:
  *"All data is sent with CRC codes"*, multiple parallel copies of the same data.

**Working hypothesis:** 38 kHz carrier, UART-style 8N1 at ~1200–2400 baud,
fixed-length CRC-checked payload, several frames per second, one format per sender.

Tested first in M2 because it is cheap to test (`tools/classify.py` gives a
validity-rate cliff for/against 8N1 at the estimated bit time). Nothing else in
the plan depends on it being true.

---

## 5. Capture hardware

### Decision

**Single receiver: Vishay TSOP4838 on GPIO27.** Awaiting delivery. The VS1838B
currently fitted is for firmware bring-up only (TV-remote sanity check); no
protocol conclusions drawn from it.

### TSOP4838 characteristics that constrain the design (AGC2 class)

| Rule | At 38 kHz |
|---|---|
| Carrier cycle | 26.3 µs |
| Minimum burst length: 10 cycles | **≈ 263 µs** — shorter marks are not received at all |
| Gap required after a 10–70 cycle burst: ≥ 14 cycles | ≈ 368 µs |
| Suppresses bursts > ~1.8 ms at high duty cycle | ≈ 68 cycles |
| Max continuous short bursts | ~800–1400 / s |
| Sensitivity (Ee min) | 0.12 mW/m² typical |
| Directivity | ±45° |
| Output | active low, open collector, **pulls up to its own supply** |

### Baud-rate reach (hard limit on M1)

| Baud | Bit time | Cycles/bit | Visible to TSOP4838? |
|---|---|---|---|
| 1200 | 833 µs | 31.7 | Yes, comfortably |
| 2400 | 417 µs | 15.9 | Yes (10-cycle minimum satisfied) |
| 4800 | 208 µs | 7.9 | **No — below the 10-cycle minimum** |
| 9600 | 104 µs | 4.0 | No |

If the sender is ≥ 4800 baud the TSOP4838 is deaf → escalate (short-burst part or
raw photodiode front end). M1's first job is to establish this.

### Why an AGC part is a liability for unknown protocols

A receiver fails two ways: **false positives** (spurious pulses — recoverable,
filtered by duration histograms) and **false negatives** (AGC classifies the data
as disturbance and mutes — fatal: it corrupts bit counts, framing and checksum
search). Vishay: *"the higher the AGC, the better noise is suppressed, but the
lower the code compatibility."* Therefore missing pulses are suspected before
exotic encodings are invented. AGC-dropout detection is a first-class feature of
M1 (§6), not an afterthought.

### Wiring

- Supply from **3V3, not VIN** — output pulls up to its own supply; 5 V would
  drive 5 V into GPIO27.
- 10 µF + 100 nF decoupling at the module; short leads (Vishay application circuit).
- GPIO27 input; module provides idle-high.
- Short shroud over the lens: narrows field of view to the sender, cuts ambient
  false positives. Matte black backdrop; dim room; fixed distance/alignment.
- WiFi disabled during capture (timing jitter + noise). CSV out UART0 @ 921600.
- MARK button GPIO21 → GND (stamps `# MARK` lines without touching the data stream).

### Escalation ladder (if TSOP4838 proves inadequate)

1. Short-burst part (TSOP1838 / TSOP1738) — accepts 6–10 cycle marks.
2. 56 kHz probe part (TSOP38256 / TSOP4856): if it hears the sender better, the
   carrier is not 38 kHz.
3. Raw envelope: IR photodiode (SFH 203FA / BPW21) + transimpedance + comparator
   into a logic analyzer or > 20 MHz scope. **Five raw-envelope frames settle the
   protocol outright** — no AGC decisions involved.

---

## 6. Firmware (implemented, `firmware/`)

ESP-IDF v6.1.1 (`~/esp/esp-idf`). Build:
```bash
source ~/esp/esp-idf/export.sh && cd firmware && idf.py set-target esp32 && idf.py build
```

Two capture modes, selectable in Kconfig:

1. **Edge ISR mode (default, ground truth)** — both-edge interrupt on GPIO27,
   absolute µs timestamps via `esp_timer_get_time()`. Reports true idle
   durations, so any gap another method invents shows up as a mismatch.
   Frame splits on > `IR_IDLE_GAP_US` (default 10 ms) of idle line.
2. **RMT RX mode** — 1 µs ticks, `signal_range_min_ns = 15 000` (glitch gate),
   `signal_range_max_ns = 60 ms` (idle threshold). Same-level symbol runs are
   coalesced back into duration runs before emit.

Output: CSV on UART0 @ 921600 per `docs/CAPTURE_FORMAT.md`. Commands over the
same UART (`mark`, `state <name>`, `stats`, `clear`, `start`, `stop`). Heartbeat
lines every 10 s. Overflow emits `# WARN,overflow` — truncated frames must not
be used for framing analysis.

AGC-dropout detection built into the capture chain (docs/CAPTURE_FORMAT.md
"mandatory integrity checks", implemented in `tools/capture_io.py::validate`):

1. **Frame-length histogram** — fixed-format protocol ⇒ sharply peaked symbol count.
2. **Wall duration vs summed symbol durations** — mismatch ⇒ the receiver dropped
   time inside the frame.
3. **RMT vs edge-mode comparison** per frame (capture the same state in both modes).
4. **Repeatability** — identical sender state 50× ⇒ byte-identical frames.

`selftest/` is a **separate build target** that transmits (AGENTS.md rule 2): it
emits UART-8N1 frames with a synthetic payload for the loopback proof in §10.

---

## 7. Capture schedule

Each block held long enough to median over ≥ 60 s. T90 is 6 s but thermal /
humidity re-equilibration takes minutes, and cylinder gas arrives cold.

| # | State | Physical anchors | Purpose |
|---|---|---|---|
| 1 | **Static, all cells in air** | 0.209 ATA each | baseline; pairing of displayed ↔ payload fields; frozen-state rule finds the counter |
| 2 | **All cells held at 40 %** | 0.400 ATA each | global differential Δ = 0.191 ATA; confirms all three fields move together |
| 3 | **Spike socket 1 with 100 % O₂**, others in air | 1.000 / 0.209 / 0.209 | labels field ↔ socket; Δ = 0.791 ATA |
| 4 | release, re-baseline in air | | re-equilibrate |
| 5 | **Spike socket 2** | as above | labels second field |
| 6 | **Spike socket 3** | as above | labels third field |
| 7 | **Deliberate miscalibration** (receiver side) | calibrate at 0.400, read in air; calibrate at 1.000, read in air | measures the OEM coefficient model |

Rules:

- **Cleanliness criterion:** during a spike, the other two fields must stay flat
  (tested automatically as T5 in `tools/physics.py`). If they move, the control
  loop responded and the block is contaminated.
- **Spike upward, never downward** — median/min voting is barely disturbed by one
  high cell; driving a cell low triggers injection and drags the others.
- Expect a **sensor-disagreement alarm** during spikes — capture it; status/fault
  fields flipping is the cheapest way to find the flag byte.
- Run air → 40 % in one direction within one thermally soaked session; don't interleave.
- Label cells permanently (A/B/C); log socket arrangement per block.
- Don't run long with a cell unplugged; an open input likely reads as a fault.
- **Safety:** miscalibration tests are bench-only; restore a correct air
  calibration afterwards, log and verify it; never dive during experiments or
  with unverified calibration.

---

## 8. Analysis pipeline (`tools/`, implemented)

Stdlib-only Python (no numpy/pandas on this box). `python3 tools/selftest.py`
drives every stage against synthetic captures with known ground truth and must
pass before any change to `tools/` is committed.

| Stage | Tool | What it does |
|---|---|---|
| ingest/validate | `capture_io.py`, `ingest.py` | parse, integrity checks, join frames ↔ session log via MARKs, split per-state blocks |
| A quantify | `quantize.py` | duration histogram → bit time. Scored by **residual per bit time (mad/T)**: raw residual always favours small candidates, and T/2, T/3 aliases always score *better* — normalising by T removes the bias. Never compare raw durations: TSOP output jitters ±1 carrier cycle (~26 µs) |
| B classify | `classify.py` | byte-synchronous UART-8N1 resampling at candidate bit times; validity-rate cliff is the verdict. Also reports NEC-like mark/space and biphase signatures as rival families |
| C framing | `framing.py` | fixed length, frozen-state field kinds (constant/counter/toggle/varying), two-sender disjoint-ID search, checksum sweep (CRC-8 0x07/0x31/0x1D/0x8D, CRC-16 0x8005/0x1021/reflected, XOR, additive) over every span. **M3 = a checksum matching every frame with zero misses** |
| D pairing | `pairing.py` | payload windows (8/16-bit, both endiannesses, every offset, scales 1e-4…1e4) scored against displayed readings in **every labelled state** — multi-state matching makes coincidence essentially impossible |
| E physics | `physics.py` | differential acceptance tests T1–T4 for the spiked cell + **T5 flatness** for the others; display-mV validation against Aii spec; calibration coefficients; miscalibration predictions |
| harness | `synth.py`, `selftest.py` | synthetic ground-truth generator + full-pipeline self-test |

Physics anchors (exact, from the gas):

```
Δ(air → 40 %)              = 0.191 ATA   (global)
Δ(air → spiked cell)      = 0.791 ATA   (one cell)
Δ_spike / Δ_global        = 4.1414      (unit-free, cancels offset/gain/scale)
```

Tests: **T1** `g_spike ≈ g_global` · **T2** Δ-ratio = 4.1414 · **T3** predict v@40
from the spike differential · **T4** extrapolate to zero (galvanic cells have
absolute zero — a wrong decode won't satisfy this by accident) · **T5** non-spiked
cells stayed flat.

### What these states cannot settle (record, don't guess)

- **Median vs min-of-three voting:** with cells at 1.000/0.209/0.209 both equal
  0.209. Separating them requires driving one cell low — not available.
- **PO₂ (ata) vs %O₂ in the payload:** indistinguishable at constant 1 ATA.
  Resolve from display units (`0.40`) or a pressure change. Formatting only.

---

## 9. Calibration model (receiver-side, implemented in `physics.py`)

```
k_i = 0.209 ATA / field_i(air)      ppO2_i = k_i × field_i
```

Accuracy budget: with air fields ~100–140 counts, a ±1 count reading error is
≈ 1 % of ppO₂; cell accuracy is ±2 % FS. **One-point air calibration suffices** —
the sensor limits accuracy before the arithmetic does. The 40 % state *proves*
linearity (T1–T4); it is not needed to improve the fit.

OEM model probe (receiver-side only, bench-only): calibrate while a cell sits at
PO₂ `P_cal`, then read in air. A pure multiplicative gain predicts
`0.209² / P_cal`:

| Calibrate while cell at | Predicted display in air |
|---|---|
| 0.400 ATA | **0.11** |
| 1.000 ATA | **0.04** |

Run both → two equations solve gain and any additive offset without decoding a
single bit. If the handset *refuses* to calibrate at 1.000 ATA, that range guard
reveals the OEM's expected air window. **Restore a correct air calibration
afterwards and log it.**

Common-mode watch: raw counts may be ratiometric to the sender's supply. If all
three cell fields drift together and track the battery field, normalise by it —
otherwise a draining pack will look like cell drift.

---

## 10. Acceptance criteria (definition of "decoded")

- [ ] Every captured frame parses to a fixed structure with no leftovers.
- [ ] Checksum matches **all** frames, zero false positives.
- [ ] Frame structure byte-identical across repeated captures of the same sender state.
- [ ] Each of the three cell fields pairs with a displayed mV, confirmed by a spike moving exactly one field and exactly one displayed mV, and by T5 flatness of the other two.
- [ ] `g_spike ≈ g_global`; `Δ_spike/Δ_global ≈ 4.141`; predicted 40 % value matches; extrapolated zero ≈ 0.
- [ ] Battery field identified (constant while cells move; pairs with the displayed battery reading; monotone decline over a long session; differs between primary and backup).
- [ ] Primary and backup distinguished by an ID field (`framing.find_sender_id`), each stream with its own watchdog.
- [ ] **Loopback proof:** a frame emitted by `selftest/` (RMT TX + IR LED) is captured and decoded by the `firmware/` build end to end, confirming bit time and polarity.
- [ ] The mV display itself validates against the Aii spec (9–14 mV in air, ratios 1.914 and 4.785) before any calibration is built on it.

---

## 11. Receiver implementation (M5, later)

Simplex link ⇒ everything in every frame, receiver defensive alone:

- **Self-synchronizing framing** — join at arbitrary byte offset; boundaries from
  preamble + validating checksum, not timing alone.
- **Staleness watchdog** — the sequence counter must advance; a frozen stream is
  announced loudly. "No data" and "zero oxygen" must never look identical.
- **Two independent streams** — primary and backup, separate IDs, separate
  watchdogs; if only one is heard, say so rather than silently substituting.
- **Calibration persisted per cell** + recalibration action exposed (cells drift;
  coefficients are only as fresh as the last calibration).
- Output: serial and/or OLED, ppO₂ to 0.01 ata — finer than the OEM set's 0.1 dp per-cell
  display (the calibration is computed internally from mV-resolution fields; the sensor's
  ±2 % FS, ≈0.02–0.04 ata, is the real accuracy limit, not the display). Raw-field diagnostic view.

---

## 12. Known risks and mitigations

| Risk | Mitigation |
|---|---|
| Carrier is 40 kHz or 56 kHz, TSOP4838 marginal | Bring-up with a known 38 kHz remote first; 56 kHz probe part if suspicion arises |
| Baud ≥ 4800 → marks below 10-cycle minimum, module deaf | Detect in M1 (§5 table); escalate to short-burst part or photodiode front end |
| AGC mutes on long marks / continuous carrier | Long-mark truncation detection (§6 checks); generous idle threshold; photodiode escalation |
| Sender idles with LED lit (idle-mark) → invisible to any TSOP | Same escalation path |
| Sender cadence exceeds ~800–1400 bursts/s → AGC dropout | Measure cadence in M1; duration-consistency checks |
| Control loop responds during a spike, contaminating other cells | Spike upward only; T5 flatness test (`physics.py`); short holds; bench state with injection inactive |
| Temperature drift between blocks masquerades as nonlinearity | One soaked session, ≥ 60 s settle, one-direction state order, log temperature if available |
| Battery sag shifts sender ADC reference → all cell counts drift together | Long static capture at fixed gas; look for common-mode drift tracking the battery field; normalise |
| Matched cells → no free labelling | Differential stimulus only (the whole §8 Stage D/E design assumes this) |
| Timing jitter ±1 carrier cycle (~26 µs) | Everything quantized to the bit time; tools never compare raw durations |
| Cell aging invalidates stored coefficients | Calibration freshness stamp + recalibrate action (M5) |

---

## 13. Open questions

1. Sender cadence (frames/s) — unknown until M1.
2. Exact sender identity — Sentinel LSS Level 3 / Expedition / VMS Redbare / Hollis Explorer.
3. Decimals on the displayed mV (`11` vs `11.4`) — sets payload LSB size.
4. Any other displayed value (temperature, scrubber, alarms, tank pressure) — each is a field paired by arithmetic.
5. Median vs min-of-three voting inside the **control loop** — the display shows per-cell
   ppO₂, but the voted value the loop acts on is not displayed; still unresolvable with the
   available gas states (§8).
6. PO₂ (ata) vs %O₂ in the payload — unresolvable at 1 ATA (§8). Display shows ata-style
   values (`0.2`/`0.4`), which hints at ata but does not prove the payload's unit.
7. Does the sender transmit duplicated copies per burst (GB2427366 describes parallel copies)?
8. Does the receiver's calibration persist, and can a single cell be calibrated alone?

**Answered 2026-12-12 (owner):** ppO₂ is displayed **per cell** with 1 decimal; battery is
displayed as **volts with 1 decimal**. Consequences: no voted ppO₂ on the display (a consensus
field, if any exists, must be found by framing/pairing instead); the battery field can be
paired from a single steady reading (`7.8 V` → pairs at scale ×0.1 with a payload byte holding
V×10 — the same encoding the synthetic harness uses); ppO₂ at 0.1 ata resolution is a *weak*
pairing target (in a spike state two cells both read `0.2`), so mV remains the primary target.

---

## 14. Repo layout (as built)

```
sentinel-o2-module/
├── AGENTS.md                  operating rules (incl. handoff rule)
├── HANDOFF.md                 start here: state, blockers, next action, session log
├── firmware/                  ESP-IDF capture app (listener, no TX code)
│   └── main/ir_capture.c      edge-ISR + RMT RX modes, MARK button, CSV out
├── selftest/                  SEPARATE loopback transmitter target (IR OUTPUT)
├── tools/                     stdlib-only analysis pipeline + selftest
├── captures/labelled/         committed blocks that support a conclusion
├── captures/bulk/             gitignored bulk captures
├── data/displayed.csv         displayed readings (pairing targets)
└── docs/                      PLAN.md, PROTOCOL.md, SESSIONS.md, CAPTURE_FORMAT.md
```

Every claim in `docs/PROTOCOL.md` is tagged **confirmed / strong / tentative**
with the capture files and tool output that support it.

---

## 15. Milestones

| Milestone | Content | State |
|---|---|---|
| **M0** | Repo scaffold, capture firmware (both modes), capture format, analysis pipeline A–E, synthetic ground-truth selftest | **COMPLETE 2026-12-12 — selftest green, firmware builds** |
| **M1** | Bring-up: TV-remote NEC timing check (±1 carrier cycle) with VS1838B → timing path proven. With TSOP4838: is the sender visible? symbol counts consistent? cadence? AGC dropout? Then the §7 blocks | **blocked on TSOP4838** (TV-remote check can precede it) |
| **M2** | quantize → bit time → classify verdict (confirm or kill UART-8N1) | after M1 |
| **M3** | framing: fixed length, preamble, counter, primary/backup ID, checksum matching every frame | after M2 |
| **M4** | pairing + gas blocks + miscalibration test; physics T1–T5 pass | after M3 |
| **M5** | receiver implementation: self-sync framing, watchdogs, two streams, calibration persistence, loopback proof | after M4 |

---

## 16. Immediate next actions

1. **TV-remote bring-up** with the VS1838B already wired: flash `firmware/`,
   capture a known NEC remote, verify timings quantize to the remote's known
   bit pattern within ±1 carrier cycle. Proves the firmware/serial/analysis chain
   before the real part arrives.
2. **Fill `data/displayed.csv`** with real displayed readings (per-cell mV, per-cell ppO₂ to
   1 dp, battery volts to 1 dp) — ppO₂/battery formats are now known; what is still needed is
   the mV decimals question and an actual batch of readings from the set.
3. On TSOP4838 arrival: wire per §5, run M1 visibility + cadence checks, then
   the §7 capture schedule.
