# Experiment sessions — template and running notes

One section per bench session, appended as it happens. The session log CSV is the
machine-readable half; this file is the human-readable half. Both are written
**while running the experiment**, not reconstructed afterwards.

Rules that apply to every block (from `docs/PLAN.md` §7 and AGENTS.md):

- Only three gas states exist: all cells in air; all cells at 40 %; one cell spiked at
  100 % while the others stay in air. Nothing else is achievable — do not plan a block
  that assumes it.
- **Spike upward, never downward** (downward stimulus triggers the control loop).
- Bench only. Never dive during an experiment. Miscalibration blocks end with a restored,
  verified air calibration — write down that you did.
- A capture without a session log is worthless for pairing. Start the session log CSV
  before the first frame.
- Read displayed values off the **original receiver** and write them down verbatim,
  including their units and decimals.
- The set's **OptoCom menu** holds direct pairing targets: a **battery-voltage screen listing
  five OptoCom devices** (`3xPO2` 2.8 V, `BakPO2` 2.8 V, `HP Dil` 3.0 V, `HP O2` 3.0 V, `TPM`
  greyed when offline) and an **O₂ Sending Unit screen with 6 mV values — 3 primary + 3 backup,
  side by side**. Log **one session-CSV row per sender per MARK** (`sender=primary` /
  `sender=backup`, each with its own `display_mv` / `display_battery`) — the display labels
  primary vs backup for free.

---

## Session template

```
### YYYY-MM-DD — <one-line purpose>

Hardware: <module: VS1838B / TSOP4838> on GPIO27, powered from <3V3/VIN>, distance <cm>,
room <light conditions>, firmware <fw rev + mode (edge/rmt)>, capture file <name>.

Plan:
  <ordered list of blocks with expected anchors, e.g. air ≥120 s → p40 ≥90 s → air re-baseline>

Blocks (one line per MARK, mirrored into <name>.session.csv):
  mark 0  state=air          ppO2=0.21/0.21/0.21  mV=13.1/13.3/12.9  batt=7.8  settle … s
  mark 1  state=p40          ppO2=0.40/…          mV=…              batt=…
  …

Observed:
  - cadence: … frames/s (from `stats` / heartbeat lines)
  - frame length: … durations, consistent? overflow warnings?
  - integrity checks (`capture_io.py` validate): …
  - displayed values moved as expected? which ones?

Files:
  captures/bulk/<name>.frames.csv        (or labelled/ if it supports a conclusion)
  captures/labelled/<name>.session.csv

Next: <single concrete action>
```

---

## Pre-flight checklist (every session, before the first MARK)

- [ ] `python3 tools/selftest.py` still green (if `tools/` changed since last session).
- [ ] Firmware flashed; `# CAPTURE,` and `# HW,` header lines look right (mode, GPIO, gap).
- [ ] IR module on **3V3** (its output pulls up to its own supply — never VIN/5 V).
- [ ] Shroud + matte backdrop in place; room dimmed; distance and alignment written down.
- [ ] WiFi off (it is off in `sdkconfig.defaults` — confirm the build says so).
- [ ] Session log CSV header created; cell labels (A/B/C) and socket arrangement written down.
- [ ] Capture directory chosen: `captures/bulk/` while exploring, `captures/labelled/` for blocks that will support a conclusion.

---

## Session log

### 2026-12-12 — VS1838B bench bring-up with a TV remote (M1 step 1): timing path verified

Hardware: ESP32 (MAC c0:49:ef:ca:38:28) on USB0, firmware @ M0 build, **edge mode**
(`CONFIG_IR_MODE_EDGE`), VS1838B on GPIO27 powered from 3V3, remote at ~20–30 cm, room light
normal. Capture: `captures/bulk/2026-12-12_vs1838b_tvremote.frames.csv`.
Console ran at **115200**, not 921600 — the committed `firmware/sdkconfig` predates
`sdkconfig.defaults`'s 921600; align sdkconfig in a chore commit (harmless for the tools).

Plan: capture ~10 remote presses; check run durations quantize to the carrier-cycle grid.

Blocks: **no `# MARK` lines landed (0)** — either MARK (GPIO21→GND) was not pressed during
this run or its wiring needs checking. Open question for the owner.

Observed:
- Heartbeat (`# HB`) fine; `frame_count=0` until presses began → sensor path live.
- 47 frames, fixed-length families (runs: 35×11, 37×22, 39×13, 41×1), frame length ≈22.7 ms;
  repeated presses of the same button produced near-identical frames.
- Bit-time cliff (`quantize.py`): **T = 446.0 µs (≈2242 baud), coverage 1.000**; duration
  clusters [1,2,3,6]T with clean gaps — no half-cells.
- **M1 step 1 core check (`capture_io` + per-run test): worst deviation from the 38 kHz
  carrier-cycle grid = 13.1 µs over 1747 runs — inside ±1 cycle (26.3 µs).** The
  sensor→ISR→esp_timer measurement chain is accurate.
- `classify.py`: **no clean 8N1 fit for this remote** (0 % validity) — expected for a TV
  remote. 446 µs cells match neither NEC (562 µs) nor RC5 (889 µs half-bit). **Owner confirmed
  (2026-12-12): Panasonic remote** — consistent with the Panasonic/Kasei 444 µs unit. A **known
  NEC remote** should still be captured for ground-truth calibration as originally planned.

Files:
- captures/bulk/2026-12-12_vs1838b_tvremote.frames.csv (bulk, not committed)

Next: confirm the remote's brand/model; test the MARK button (touch GPIO21→GND, expect a
`# MARK,` line); repeat bring-up with a known NEC remote.

Addendum — MARK button tests (same night):

- **Test 1** (60 ms debounce): 68 `# MARK` lines — 56 gaps ≥ 300 ms are genuine taps, **11
  bursts at 60–270 ms were switch chatter** slipping past the debounce. Fix: debounce raised
  **60 ms → 250 ms** in `firmware/main/ir_capture.c` (real MARK spacing is seconds apart),
  rebuilt and reflashed.
- **Test 2** (250 ms debounce): **12 marks, all gaps 684–1275 ms — no chatter structure at
  all.** Open question to owner: exactly how many physical taps were made (6 reported vs 12
  recorded)? If truly 6, each tap double-fires ~700 ms apart → suspect the GPIO21 wire acting
  as an antenna (verify the button actually shorts GPIO21 to a solid GND). If 12, the MARK
  path is fully proven.
- Mark lines: `# MARK,<n>,<t_us>,h,unset` — source `h` (hardware button), state `unset`
  (soft-state commands unused), as designed.
- **Root cause resolved (owner 2026-12-12):** truly 6 touches, made with a **hand-held jumper
  GPIO21→GND, no button**. The circuit is correct (internal pull-up + direct short = intended
  NEGEDGE trigger). The doubling is mechanical: hand-held jumper contact unseats/re-seats on a
  ~1 s timescale, and each re-seat is a legitimate well-spaced falling edge — debounce cannot
  fix it. **Action: mount a proper momentary tactile button on GPIO21→GND and retest** (6
  presses → expect 6 marks); until then, hand-presses must be one firm single motion.

Addendum — NEC substitution (same night, owner):

- Owner **has no NEC remote**. The Panasonic capture stands as the calibration of *our
  measurement chain* (±1 carrier cycle, confirmed). Protocol-family note: quantized k-sequences
  of the 47 frames are highly structured (fixed `+6T −2T` lead-in per frame, payload cells
  {1T,2T} with occasional 3T merges, T ≈ 446 µs). That unit matches the documented
  Panasonic/Kaseikyo family (432–444 µs), but the lead-in does **not** match the documented
  Kaseikyo header (8T mark / 4T space) — family attribution stays *tentative*, exact model
  unknown. Known-pattern ground truth is assigned to the `selftest/` loopback target (PLAN §10),
  which requires no external remote. See `docs/PROTOCOL.md` §2 rows and `docs/PLAN.md` §16-1.

Addendum — tactile-button MARK retest (same night, tests 3–4):

- **Test 3** (button, unsecured): 9 marks — 6 deliberate presses + 3 extra falling edges,
  smallest gap 413 ms (debounce floor 250 ms respected; no electrical chatter).
- **Test 4** (button, restarted): 7 marks — **6 presses confirmed by owner**; five gaps at a
  steady 2.4–2.5 s, plus **one ghost edge 260 ms after the first press**.
- Reading: with 250 ms debounce the electrical path and firmware are clean (no sub-debounce
  chatter in any test). All residual doubles trace to **mechanical contact wobble of a switch
  held against pins**. Recommend seating the switch in a breadboard (or soldering) before the
  real gas-state batches. Ghost marks are analysis-safe: a phantom `# MARK` splits a block,
  its frames simply map to an unlabelled block and are excluded from pairing — data is lost,
  never mislabelled.
