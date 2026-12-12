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
| Device is a Sentinel-family CCR; its optical link is **OptCom** — an IR transport that **replaces internal cabling**, not one cable: both the O2-sensor cable *and* the scrubber-temperature cable run over it (teardown) | Target is an IR broadcast link. **The link may carry several sender types** — identifying which frames are the O2 cells is an explicit decode step (pairing decides it), not an assumption. **No public OptCom specification exists** (old VR docs domain is dead); everything about its internals is measurement territory or prior-art inference |
| Two senders: **primary and backup**, fully independent electronics | Two IDs / possibly two formats; two watchdogs |
| Link is **simplex** — the sender never reacts to anything the handset does | No handshake/pairing/addressing to find. Field↔display pairing is permanent. No retransmit → self-synchronizing framing + staleness watchdog required |
| **Calibration lives only on the receiver**; triggering it does not touch the sender | Payload is raw/uncalibrated. Our module owns per-cell coefficients |
| Original receiver displays **ppO₂ per cell, 2 decimal places** (`0.21`, `0.40`) | per-cell readings confirmed; strong secondary pairing target |
| Original receiver displays **per-cell mV, 1 decimal place** (`13.1`) | Physical ground truth for free → decode is *pairing*, not inference; mV remains the primary target |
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

OptCom is most likely **not** a consumer remote protocol. Prior art in the same lineage
(both patents read in full, 2026-12-12):

- **WO2014128231A1** (A. Sieber, 2013) — mouthpiece-HUD → secondary-HUD IR link. The
  only prior art that states concrete *structure*:
  - *"a UART asynchronous serial communication protocol with 2400 BAUD can be chosen"*;
  - *"the infrared diode 49 emits light for 0.42 ms with a frequency of 38 kHz. When
    transmitting a logical '0' no light is emitted"* → light-on = logical 1, mark =
    0.42 ms ≈ **16 carrier cycles** at 38 kHz (comfortably above the TSOP4838 10-cycle
    floor; at 4800+ baud the mark would drop under 8 cycles and start disappearing);
  - cadence: *"the data package is transmitted in predefined intervals, preferable 0.5
    to 2 times per s"* — one broadcast package, not a stream;
  - one **combined** package for everything: *"Status of the rebreather / Readings of
    pO₂ sensors / Readings of the tank pressure sensors / Reading of a CO₂ sensor /
    Scrubber status / Checksum"*;
  - claims generalize the carrier to **25 kHz … 500 kHz** and explicitly claim the
    *unidirectional* (simplex) variant — OptCom's actual carrier could be outside the
    38 kHz band; the 56 kHz probe part and the raw-photodiode escalation ladder stay
    justified.
  - engineering caveat: taken literally, light=idle-high means a byte like `0xFF` +
    stop = ~3.75 ms of continuous light at 2400 baud — past the ~1.8 ms AGC-suppression
    window of TSOP-class receivers. If OptCom idles the LED *off*, its bits/line are
    inverted relative to the patent wording. `tools/classify.py` therefore tests
    **both polarities** (`carrier=0` / `carrier=1`) and reports the ambiguity; CRC +
    pairing (M3/M4) decide it, the 8N1 cliff alone cannot (selftest stage 3 proves
    both readings are structurally valid).
- **GB2427366A** (2005, withdrawn) — fault-tolerant rebreather; the link is described
  at system level, not bit level:
  - *"All data is sent with CRC codes to determine if any bit or bit combination is
    corrupt up to a designed bit error run length"* → checksum on every datum, sized
    against burst errors;
  - the optical path is a bare **LED + photodiode broadcast** ("without any optical
    cable"), alongside *wired* copies of the same data — receivers verify CRC and pick
    a source; multiple parallel copies of data and of whole blocks;
  - voting/validation is **receiver-side** (data verifiers vote, tag raw data, forecast
    failed sensors) — consistent with the owner's fact that calibration/logic lives in
    the receiver;
  - voice/HUD channels use *"an asynchronous serial protocol such as that used in
    RS232 or a PCM stream"* — again UART-family, no baud or framing detail given.

**Working hypothesis:** 38 kHz-class carrier, UART-style 8N1 at ~1200–2400 baud,
fixed-length CRC-checked payload, several packages per second, one format per sender.
Polarity (light = 1 vs light = 0) is an open parameter, carried explicitly.

Tested first in M2 because it is cheap to test (`tools/classify.py` gives a
validity-rate cliff for/against 8N1 at the estimated bit time). Nothing else in
the plan depends on it being true.

**Source hygiene (what the payload model is *not* based on):** no public OptCom
specification exists. The synthetic payload in `tools/synth.py` (id + 3×16-bit
cells + battery + flags + counter + CRC8) is a **straw man** — a self-consistent
target with known ground truth so the analysis pipeline can be proven end to end.
Its field list is suggested by (a) what the handset displays and (b) the patent
descriptions above; it is not claimed as OptCom's actual structure. If the real
payload differs, the pipeline must still work — that is the point of the harness.
Note also that the Sentinel teardown shows OptCom replacing *two* cables (O2
sensors **and** scrubber temperature), and WO2014128231 puts *all* sensor readings
in *one* package — so the real design may be one frame type carrying everything,
or separate senders per subsystem. M1–M3 must establish which; a temperature-like
field that pairs with no display is a clue either way.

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
- MARK button GPIO21 → GND (stamps `# MARK` lines without touching the data stream). Use a
  proper momentary tactile switch: a hand-held jumper contact wobbles and double-triggers
  (established 2026-12-12, `docs/SESSIONS.md`).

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
| C framing | `framing.py` | fixed length, frozen-state field kinds (constant/counter/toggle/varying), two-sender disjoint-ID search, checksum sweep (CRC-8 0x07/0x31/0x1D/0x8D, CRC-16 0x8005/0x1021/reflected, XOR, additive) over every span. **M3 = a checksum matching every frame with zero misses.** If OptCom carries non-O2 senders (e.g. scrubber temperature), frame families must first be separated here; which family is the O2 stream is then *decided by pairing*, not assumed |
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
- [ ] **Loopback proof:** a frame emitted by `selftest/` (RMT TX + IR LED) is captured and decoded by the `firmware/` build end to end, confirming bit time and polarity. *(target built 2026-12-12 — `selftest/` emits known frames + captures on the same board; bench run pending IR LED wiring, procedure in `selftest/README.md`)*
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
| OptCom carries several sender types (O2 units **and** scrubber-temperature cable are OptCom-replaceable) → O2 frames mixed with other traffic | Separate frame families in M3 (structure + ID grouping + per-state field behaviour: a temperature field moves with scrubber use, not with gas states); pairing against mV/ppO₂ displays declares which family is the O2 stream |
| Timing jitter ±1 carrier cycle (~26 µs) | Everything quantized to the bit time; tools never compare raw durations |
| Cell aging invalidates stored coefficients | Calibration freshness stamp + recalibrate action (M5) |

---

## 13. Open questions

1. Sender cadence (frames/s) — unknown until M1.
2. Exact sender identity — Sentinel LSS Level 3 / Expedition / VMS Redbare / Hollis Explorer.
   (Secondary vs iSec matters too: the older "dumb" secondary is analogue with a coin-adjusted
   calibration; the iSec is computer-based — which one pairs with the OptCom senders in use?)
3. Any other displayed value (temperature, scrubber, alarms, tank pressure) — each is a field paired by arithmetic.
5. ~~Median vs min-of-three voting~~ — **answered by documentation** (not by our gas states):
   the Sentinel receiver's actual algorithm is published (Gurr's own concept description):
   disable cells outside 0.15–3.00 bar, disable the outlier when two cells agree within
   0.20 bar, then **average the enabled cells**. Receiver-side; our monitor only needs to
   reproduce or display around it. `docs/PROTOCOL.md` §1.
6. PO₂ (ata) vs %O₂ in the payload — unresolvable at 1 ATA (§8). Display shows ata-style
   values (`0.21`/`0.40`), which hints at ata but does not prove the payload's unit.
7. Does the sender transmit duplicated copies per burst (GB2427366 describes parallel copies)?
8. Does the receiver's calibration persist, and can a single cell be calibrated alone?
9. **New (from the Hollis DG05 manual):** the owner's set shows the Optocon **factory service
   number** per sending unit (the DG05 does: "a factory service number (#10)")? If yes it is a
   *third pairing target* — pairing a payload ID field against the displayed number would label
   primary vs backup directly, without any gas experiment.
   **2026-12-12 update:** the owner's battery screen (photo) shows **no** service number — three
   % boxes labelled `PY01` / `PY02` / `BB01` instead. Whether a per-sender service number exists
   on another screen of the set is still open.
10. **New:** do the frames carry a *device-type* field? The DG05 auto-detects what is plugged
    into its Optocon port (`Xfunc` selects `1xo2` vs `3xo2` mode automatically), which implies
    each Optocon transmission identifies its sender type. M3/M4 should look for a constant
    device-class byte.
11. **New:** is there per-sender "battery" AND a link-quality ("Rx OK") counter the set shows?
    Battery per remote device is confirmed for the DG05 Optocon screen; "Rx OK" suggests the
    sender counts or timestamps transmissions — a counter field candidate for M3.
    **2026-12-12 update:** partially answered — the owner's set does show a per-unit battery
    screen (integer %), but no "Rx OK"-style indicator was visible on it.
12. ~~Battery-screen labels~~ — **resolved 2026-12-12 by owner transcription**: the OptoCom
    battery screen lists **five devices** — `3xPO2` 2.8 V (primary 3-cell PO₂ sender), `BakPO2`
    2.8 V (backup sender), `HP Dil` 3.0 V, `HP O2` 3.0 V, `TPM` 3.2 V greyed/offline (scrubber
    temperature stick). My photo-derived `PY01`/`PY02`/`BB01` labels and %-values were misreads
    — fully retracted. The OptoCom O₂ screen shows **6 mV values, 3 primary + 3 backup side by
    side**. Residual questions: does the payload carry battery as volts (a 2.8–3.2 V-class
    field), and is device presence carried on the link or receiver-cached? Test at M3: remove
    the TPM stick, look for a vanishing frame family. Consequence: **M3 expects ≥5 frame
    families/IDs** (4 online now) — separate O₂ vs HP vs TPM frames by pairing, do not assume.
13. **Pre-M4 tools task — DONE 2026-12-12:** log **one session row per sender per MARK**
    (primary + backup, each with its own `display_mv1..3` / `display_battery`).
    `capture_io.join_with_session` now maps each frame to **all** rows sharing its MARK
    (sender dimension preserved); pairing targets are sender-prefixed
    (`primary:mv_cell1`, `backup:mv_cell1`, …); `pairing.group_frames_by_sender` clusters a
    block's frames into per-sender streams (by sender-ID offset from framing, or by payload
    cluster) and assigns clusters to senders by aggregate pairing error. Selftest extended
    (two interleaved synthetic senders, per-sender pairing + physics) and green.
    **Known limit recorded:** two senders whose displayed values are identical in every state
    cannot be told apart by pairing; and a merged multi-sender block hides per-sender sequence
    counters (counter steps 2) — the sender split must precede field classification (selftest
    stage 4 proves both).

**Answered 2026-12-12 (owner, verified same day):** ppO₂ is displayed **per cell, 2 decimals**
(`0.21` air, `0.40` at 40 %); mV is displayed **per cell, 1 decimal** (`13.1`); battery is
displayed per OptoCom unit as **volts** on the OptoCom menu's battery screen — owner
transcription 2026-12-12: `3xPO2` 2.8 V, `BakPO2` 2.8 V, `HP Dil` 3.0 V, `HP O2` 3.0 V, `TPM`
3.2 V (offline, greyed). My photo-derived labels/percent readings were misreads — fully
retracted; see §13-12. Cross-checked against CCR Explorers' Sentinel teardown:
the secondary handset "shows ppO2 of each cell; pressing/holding the lower button displays
milliVolt readings, directly off the cells". Physical consistency check: 13.1 is a plausible
air mV (Aii spec: 9–14 mV) and an impossible ppO₂; 0.40 is a plausible 40 %-O₂ ppO₂ and an
impossible mV — the two fields cannot be swapped. **Watch-out:** the *primary* handset shows
both a *measured* and a *selected set-point* (teardown shows "SP – 0.4"); when logging `0.40`,
confirm it is the measured cell value, not the selected setpoint. Consequences: the mV display
has decimals → primary pairing target is finer than assumed; per-cell ppO₂ at 0.01 ata is a
strong secondary target (in a spike state the two air cells display the same `0.21`, so ppO₂
alone still cannot separate the two non-spiked fields — mV does).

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

1. **TV-remote bring-up** with the VS1838B already wired: **DONE 2026-12-12** — flashed
   `firmware/`, captured 47 frames from a Panasonic remote; timings quantize within ±1
   carrier cycle (see `docs/SESSIONS.md`). **Owner has no NEC remote (2026-12-12);**
   substitution decision: the Panasonic remote (documented Kaseikyo-family unit ≈444 µs,
   measured cliff 446 µs) calibrates *our measurement chain*, which is what this step was
   for; exact known-pattern ground truth comes from the §10 **loopback proof** (`selftest/`
   RMT-TX target), which needs no external remote at all.
2. **Fill `data/displayed.csv`** with real displayed readings (per-cell mV to 1 dp, per-cell
   ppO₂ to 2 dp, battery volts to 1 dp) — formats are now known and cross-checked; what is
   still needed is an actual batch of readings from the set (air + 40 % + a spike if possible).
3. On TSOP4838 arrival: wire per §5, run M1 visibility + cadence checks, then
   the §7 capture schedule.
