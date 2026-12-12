# HANDOFF — sentinel-o2-module

> A new session should be able to resume from this file alone. Rule 1 of `AGENTS.md`
> requires it to be updated in the same commit as the work it describes.

---

## Current state

| | |
|---|---|
| **Milestone** | **M1 bring-up step 1 done (bench): VS1838B→ESP32 timing chain verified — 1747 runs, worst deviation 13.1 µs < 1 carrier cycle @38 kHz** (M0 scaffold complete) |
| **Next milestone** | M1 sender-side visibility checks (needs hardware) |
| **Blocked on** | TSOP4838 delivery for any sender-side measurement |
| **Next concrete action** | Bench (loopback, unblocked by owner's spare IR LED): wire LED (GPIO4 → anode, cathode → 150–220 Ω → GND; receiver stays GPIO27), flash `selftest/`, capture ~60 s, run the four acceptance checks (`selftest/README.md`) → tick PLAN §10 loopback box → reflash `firmware/`. Bench (small): **seat the tactile switch** (breadboard/solder) — ghost MARK edges trace to an unseated switch; optionally retest after seating. My chores: align `firmware/sdkconfig` console baud with `sdkconfig.defaults` (115200 vs 921600). Pre-M4 tools task (join/pairing per sender) is **DONE 2026-12-12** — selftest covers two interleaved senders end to end. NEC remote not needed (owner has none; Panasonic remote + loopback target cover ground truth, PLAN §16-1). On TSOP4838 arrival: M1 sender checks → M2 classify → M3 framing (≥5 frame families, find sender IDs) → M4 pairing (`pairing.py --sender-id-offset`; session rows per sender per MARK) |
| **Decisions made** | Single receiver = TSOP4838 on GPIO27, powered from 3V3. ESP-IDF (v6.1.1 at `~/esp/esp-idf`), not Arduino/PlatformIO. Stdlib-only Python. Capture labelling by physical MARK button, not by time sync. Custom RMT encoder **dropped** in favour of IDF's built-in copy encoder (see session log) |

---

## What this project is

Reverse-engineer the infrared link of a **Sentinel-family CCR** O2 sending unit (OptCom IR
link) and build an ESP32 **monitor-only** receiver decoding 3 galvanic O2 cell readings,
battery state, and status flags, from **two independent senders** (primary + backup).

Full plan: `docs/PLAN.md`. Findings so far: `docs/PROTOCOL.md`.

---

## Established facts (do not re-derive these)

1. **The link is simplex.** The sender only transmits. Handset communication never changes sender state.
   → No handshake/pairing/addressing exchange to find. Payload meaning is permanent.
2. **Calibration lives only on the receiver.** Triggering calibration does not touch the sender.
   → The sender's payload is raw/uncalibrated. Our module must own per-cell coefficients.
3. **Original receiver displays ppO₂ per cell, 2 decimals** (`0.21`, `0.40`) — verified
   2026-12-12. Strong secondary pairing target. In a spike state the two air cells both
   display `0.21`, so ppO₂ alone cannot separate them; mV does.
4. **Original receiver displays per-cell mV, 1 decimal** (`13.1`) ← the single most valuable
   fact: decoding is *pairing a payload field against a displayed number*, not inference.
   mV is the **primary** pairing target.
   Physical cross-check (a value can only belong to one field — the two displays cannot be
   swapped): 13.1 mV is inside the Aii air band (9–14 mV) while 13.1 ata is an impossible
   ppO₂; 0.40 is a plausible 40 %-O₂ ppO₂ and an impossible mV.
4a. **The OptoCom battery screen lists five OptoCom devices with battery voltages** (owner
   transcription from their set, 2026-12-12): `3xPO2` 2.8 V (primary 3-cell PO₂ sender),
   `BakPO2` 2.8 V (backup sender), `HP Dil` 3.0 V, `HP O2` 3.0 V, `TPM` 3.2 V greyed out
   (scrubber temperature stick, currently offline). My photo-derived labels `PY01`/`PY02`/`BB01`
   and %-values were misreads — **fully retracted; only owner transcriptions are evidence**.
   Each OptoCom unit runs a single 3 V-class cell (cf. Hollis ORI: one CR123). The main unit's
   own battery (volts, `7.8`) is a *different* reading, unchanged.
   Bench watch-out: the primary handset shows *measured* AND *selected set-point* (teardown
   shows "SP – 0.4") — log the measured one.
4b. **The OptoCom O₂-sending-unit screen shows 6 mV values in one view: 3 primary (`3xPO2`) +
   3 backup (`BakPO2`), side by side** (owner 2026-12-12). The set has **two complete 3-cell
   senders = 6 cells**. Pairing: log one session-CSV row **per sender per MARK**
   (`sender=primary`/`backup`, each with its own `display_mv1..3`); the six payload cell fields
   then label by display alone, and spikes label sender × cell. Primary-vs-backup labelling
   comes from the mV screen (the two PO₂ senders' battery readings are identical, 2.8 V).
   `framing.find_sender_id` + the `sender` column support this; `join_with_session` needs a
   pre-M4 fix to allow multiple rows per MARK (PLAN §13-13).
5. **Available gas states (only these three):**
   - all cells in ambient air (0.209 ATA)
   - all cells held at 40 % O₂ (0.400 ATA)
   - one cell spiked with 100 % O₂ (1.000 ATA) **while the others stay in air**
   You cannot hold cells at different levels at once, and you cannot spike a cell while the
   loop is at 40 %.
6. **Cells may be matched.** Never rely on cell-to-cell gain spread for identification —
   identify by *differential* stimulus.
7. **Battery state cannot be easily changed.** Identify the battery field by elimination and
   by pairing against the displayed battery reading.
8. **Sensor:** Aii PSR-11-39-JD — 9–14 mV in air (0.209 ATA) → **43–67 mV per ATA**; ±2 % FS;
   T90 6 s; linear in partial pressure; absolute zero.
9. **OptCom is a shared IR transport, and it has no public specification** (verified 2026-12-12).
   The Sentinel teardown: *"OptCom is an Infrared (IR) technology to replace the hard-wired
   cabling"* — and the loop's two cables (O2 sensors → electronic pod, scrubber temperature →
   electronics) can **both** be replaced by it. So the IR link may carry **several sender
   types**; which frames are the O2 cells must be established by framing + pairing, not assumed.
   Our payload shape (id/cells/battery/flags/counter/CRC) is a labelled **straw man** for the
   analysis harness — see `docs/PROTOCOL.md` §2.

---

## Session log (newest first)

### 2026-12-12 (late night 2) — `selftest/` loopback transmitter target built (owner has an IR LED)

- **Done**
  - New top-level `selftest/` ESP-IDF target (PLAN §layout, AGENTS rule 2 — the repo's
    only transmit code, loud banner in code and README): RMT TX + 38 kHz carrier on
    GPIO4 drives the IR LED; the same board captures on GPIO27 with the identical
    edge-mode path; emits a fully tool-parseable log where every selftest line is a
    comment: `# TXn,...` = per-frame ground truth (11-byte payload, CRC-8 0x07, ID A5,
    known 417 µs bit), `# F,...` = captured frames, plus HB. Builds clean for esp32
    (IDF v6 API: `rmt_new_tx_channel` + `rmt_apply_carrier` + simple-encoder callback;
    merged runs emitted as symbol pairs because one 16-bit duration field cannot hold
    a 26-bit UART run).
  - `tools/capture_io.py`: `# F,` comment-frame lines now parse as frames (and stay
    comments); documented in `docs/CAPTURE_FORMAT.md`; selftest stage 9 proves the
    round trip (360/360 identical).
  - `selftest/README.md`: wiring (LED + 150–220 Ω to GND, 20–30 cm from receiver),
    run recipe, four acceptance checks (bit time known-answer, 8N1 cliff + polarity
    must come out `carrier=0`, byte-exact payloads, AGC clipping visible not hidden).
- **Learned** IDF v6 RMT renames (`clk_src`, `rmt_new_tx_channel`, no level encoder —
  simple-encoder callback used) — recorded here so the next build does not re-learn it.
- **Blocked on** bench step: owner wires the IR LED (which series resistor on hand?);
  TSOP4838 sender-side work unchanged.
- **Next** wire LED → flash `selftest/` → 60 s capture → run the four checks → tick
  PLAN §10 loopback box → reflash `firmware/`.

### 2026-12-12 (late night) — MARK retest with tactile button: firmware path clean, switch needs seating

- **Done** Two button MARK tests (`captures/bulk/2026-12-12_mark_test3/4_button.frames.csv`):
  test 3 = 9 marks (6 presses + 3 wobble edges, min gap 413 ms); test 4 = 7 marks from owner's
  confirmed 6 presses — five gaps a steady 2.4–2.5 s, one ghost edge 260 ms after press 1.
- **Learned** No sub-debounce chatter in any run → ISR/debounce/print path proven. All residual
  doubling is mechanical (switch held against pins). Ghost MARKs are analysis-safe: a phantom
  mark splits a block; its frames map to an unlabelled block and are excluded from pairing
  (data lost, never mislabelled) — verified behaviour of `join_with_session`.
- **Blocked on** nothing new; TSOP4838 unchanged.
- **Next** Seat the switch (breadboard or solder) before real gas-state batches; optionally one
  confirmation test after seating. My open chore: `sdkconfig` baud alignment.

### 2026-12-12 (night 2) — no NEC remote needed; pre-M4 two-sender tooling implemented (PLAN §13-13 done)

- **Done**
  - Owner: **no NEC remote available.** Decision recorded (`docs/PLAN.md` §16-1): the
    captured Panasonic remote fulfils the M1 bring-up role (it calibrates *our measurement
    chain*); exact known-pattern ground truth moves to the §10 **loopback proof**
    (`selftest/` RMT-TX target, not yet built). Two rows added to `docs/PROTOCOL.md` §2:
    measurement chain ±1-cycle accuracy **confirmed (bench)**; remote family
    (Kaseikyo/Panasonic, unit ≈446 µs measured vs 432–444 µs documented) **tentative** —
    the observed lead-in (6T mark + 2T space) does not match the documented Kaseikyo
    header (8T/4T), so family rests on the unit only.
  - `tools/capture_io.py`: `join_with_session` now returns frame → **list** of session
    rows (all rows sharing the MARK): the (mark, sender) dimension survives the join.
  - `tools/pairing.py`: targets sender-prefixed (`primary:mv_cell1`, `backup:battery`, …);
    new `group_frames_by_sender()` splits a MARK block's frames into per-sender streams —
    cluster by sender-ID offset (from framing) or payload cluster, assign clusters to
    senders by aggregate mean error of perfectly-pairing windows (hit-counts alone tie —
    measured); CLI gained `--sender-id-offset`.
  - `tools/synth.py` + `tools/selftest.py`: two interleaved synthetic senders (distinct IDs
    0xA5/0x5A, distinct gains, own seq counters, one session row per sender per MARK);
    stage 5 pairs and stage 6 physics-validates **each sender separately**; all green
    (`python3 tools/selftest.py` → SELFTEST PASSED).
  - `docs/CAPTURE_FORMAT.md`: example updated to the two-row-per-MARK form; "known gap"
    note replaced by how the join + Stage C/D attribution actually work.
- **Learned**
  - A merged two-sender block **hides per-sender sequence counters** (counter steps 2 →
    classified "varying"): the sender split must precede field classification — now proven
    in selftest stage 4.
  - Pairing limit (recorded): two senders with identical display rows in every state are
    indistinguishable by values. The real primary/backup batteries are identical (2.8 V),
    but their mV spreads differ, so pairing can label them — matching the earlier reasoning
    that the mV screen, not the battery, labels primary vs backup.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — tactile MARK button mounted + 6-press retest (expect 6 marks); `sdkconfig`
  baud chore; when TSOP4838 lands: M1 sender checks → M2 → M3 (find sender IDs; expect
  ≥5 frame families) → M4 pairing via `pairing.py --sender-id-offset`.

### 2026-12-12 (late) — MARK path proven; debounce raised 60→250 ms after observed chatter

- **Done** MARK test: first run showed 11 chatter bursts (60–270 ms gaps) past the 60 ms
  debounce → `mark_isr` debounce raised to **250 ms**, rebuilt, reflashed. Second run: 12
  marks, all gaps ≥ 684 ms, zero chatter structure. Panasonic remote confirmed by owner
  (matches the 444 µs Kasei-family unit).
- **Learned** GPIO21 button interrupts + queue + print path work end-to-end (`h`/`unset`
  fields as designed).
- **Blocked on** nothing new; one open question: owner's actual tap count in test 2 (6 reported
  vs 12 recorded). If truly 6, suspect floating GPIO21 wiring double-firing — verify a solid
  GPIO21→GND short.
- **Next** owner answers the tap-count question; known-NEC remote capture for calibration
  ground truth.

### 2026-12-12 (night) — bench bring-up executed: timing measurement chain verified (M1 step 1)

- **Done**
  - Flashed `firmware/` (edge mode) to the ESP32 on `/dev/ttyUSB0` (port access via
    `newgrp uucp` — the login session predates group membership) and captured 47 TV-remote
    frames with the VS1838B: `captures/bulk/2026-12-12_vs1838b_tvremote.frames.csv`.
  - First entry written in `docs/SESSIONS.md`.
- **Learned**
  - **M1 step 1 core claim holds:** worst per-run deviation from the 38 kHz carrier-cycle grid
    = **13.1 µs < 1 cycle (26.3 µs)** over 1747 runs; `quantize.py` finds a clean cliff at
    T = 446 µs, coverage 1.000, cells [1,2,3,6]T. Sensor→ISR→timestamp chain is accurate.
  - The remote used is **not NEC and not RC5** (446 µs cells; consistent with Panasonic/Kasei
    444 µs unit); `classify.py` finds no 8N1 fit — expected, and a useful negative control:
    our classifier correctly rejects a non-UART protocol. A **known NEC remote** still needs
    capturing for calibration ground truth.
  - **MARK recorded 0 lines** — either MARK wasn't pressed during the run or GPIO21 wiring
    needs checking (owner question).
  - Console baud discrepancy: board ran at **115200** (committed `firmware/sdkconfig` predates
    `sdkconfig.defaults`' 921600). Chore: regenerate/align sdkconfig. Tools don't care.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — MARK button test; identify remote brand/model; capture a known NEC remote; sdkconfig
  baud chore. Pairing-batch + `join_with_session` fix (evening-4 entry) unchanged as pre-M4 work.

### 2026-12-12 (evening 4) — owner transcribes the OptoCom screens: five devices with battery volts; O₂ mV screen shows 6 values (3 primary + 3 backup)

- **Done**
  - Owner transcribed the OptoCom battery screen verbatim: `3xPO2` 2.8 V (primary 3-cell PO₂
    sender), `BakPO2` 2.8 V (backup sender), `HP Dil` 3.0 V, `HP O2` 3.0 V, `TPM` 3.2 V
    **greyed/offline** (scrubber temperature stick). **Full retraction of my photo-derived
    labels `PY01`/`PY02`/`BB01` and %-values — both were misreads.** Rewrote: HANDOFF facts
    4a/4b, `docs/PROTOCOL.md` §1 (four confirmed rows replacing three superseded ones),
    `docs/PLAN.md` §13 (item 12 resolved, new item 13), `docs/CAPTURE_FORMAT.md` (per-sender
    multi-row session convention), `docs/SESSIONS.md` logging rules.
  - Owner transcribed the O₂-sending-unit mV screen: **6 mV values, 3 primary + 3 backup, same
    screen side by side**.
- **Learned**
  - OptoCom device inventory on this set = **2 PO₂ senders + 2 HP senders + 1 temperature
    stick** → M3 must expect **≥5 frame families/IDs** (4 online) and sort O₂ vs HP vs TPM
    frames by pairing, never assume. This independently corroborates the teardown (OptCom
    carries O₂-sensor + scrubber-temperature cabling; digital HP sensors) and mirrors
    WO2014128231A1's package contents (pO₂ + tank pressure + scrubber status).
  - The set runs **two complete 3-cell senders (6 cells total)**. The mV screen labels primary
    vs backup for free; the two PO₂ senders' battery readings are identical (2.8 V), so battery
    pairs as a value class but cannot label senders.
  - Offline devices stay listed greyed-out with a cached battery value → presence is tracked per
    device; likeliest mechanism = presence/absence of a per-ID frame family (testable at M3 by
    removing the TPM stick).
  - Each OptoCom unit appears to run a single 3 V-class cell (2.8–3.2 V) — matches the Hollis
    ORI module ("single user-replaceable CR123").
  - Process: second misread from the same photo in one day. **Standing rule: photo values enter
    the docs only via owner transcription, never agent reading.**
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — pre-M4 tools task (PLAN §13-13): `join_with_session` must accept multiple session
  rows per MARK keyed by `sender`, pairing targets sender-prefixed. Owner: file the photo as
  `docs/evidence/2026-12-12_battery_screen.jpg`.

### 2026-12-12 (evening 3) — owner clarification: battery screen is **under the OptoCom menu** and shows **volts**; an O2-sending-unit mV screen (primary + backup) exists

- **Done**
  - Owner clarified the battery screen from evening 2: it sits **under the OptoCom menu** and
    the readings are **battery voltages of the OptoCom units** `PY01` / `PY02` / `BB01`. My
    earlier transcription (`85 %` / `90 %` / `100 %`) was **wrong** — retracted. Corrected:
    HANDOFF fact 4a, `docs/PROTOCOL.md` §1 battery rows, `docs/PLAN.md` §13 answered block and
    item 12. The original "battery as volts, 1 decimal" display report is **reinstated**.
  - Owner reports an **O2 Sending Unit screen** under the same menu: **just the mV readings,
    for primary and backup** senders. Recorded as HANDOFF fact 4b; new confirmed row in
    `docs/PROTOCOL.md` §1; the "two independent senders" row upgraded strong → confirmed;
    `docs/SESSIONS.md` logging rules gained a bullet for these screens.
- **Learned**
  - The battery boxes name **remote IR units**, not internal packs → battery state is payload
    data; the battery field exists in the sender frames in some form.
  - **Three** battery-bearing OptoCom units vs **two** O2 senders → a **third OptoCom device**
    exists on this set (CO₂ monitor? HP/whip transmitter? something else?). M3 should expect
    ≥3 frame families/IDs; identifying the third unit is an open question (PLAN §13-12).
  - Primary-vs-backup identification now has a **display shortcut**: pair each sender's payload
    against its labelled mV screen; spikes are then needed only for cell ordering *within* a
    sender. `SessionRecord.sender` + `framing.find_sender_id` already support this — no tool
    change needed.
  - Process lesson (rule 3): values from a photo must be transcribed by the owner, not inferred
    by an agent.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — ask the owner: (a) exact `PY01`/`PY02`/`BB01` voltage values; (b) which physical
  unit each label names (and what the third OptoCom unit is); (c) whether the O2-sending-unit
  screen shows 3 mV values per sender. Owner to save the photo as
  `docs/evidence/2026-12-12_battery_screen.jpg`.

### 2026-12-12 (evening 2) — owner photo: per-unit battery screen `PY01 85 % / PY02 90 % / BB01 100 %`; battery display corrected to percent

- **Done**
  - Owner supplied a photo of their set's per-unit battery screen: three labelled boxes —
    `PY01 85 %`, `PY02 90 %`, `BB01 100 %`. Recorded in `docs/PROTOCOL.md` §1 (two new rows);
    HANDOFF fact 4a rewritten (volts claim **demoted to unverified**); `docs/PLAN.md` §13
    answered-block corrected and items 9/11 updated, new item 12 added.
  - %-style battery display is now *documented* for this product line: VR's own battery
    instructions say *"90 to 99 % indicates a fully charged battery"*.
- **Learned**
  - The Sentinel has exactly **three** batteries (teardown: *"2 double packs + 1 single
    pack"* — primary + secondary for the primary handset controller, one for the secondary
    handset; Gurr: *"triple-redundant … The backup display has its' own battery"*). The three
    boxes map 1:1 onto that architecture under the tentative PY/PY/BB reading. No public
    source names the labels (searched 2026-12-12) — the owner's set is the authority.
  - Pairing consequence, decision-relevant: if PY/BB name **internal packs** (all physically
    inside the electronics pod), the O2 senders may carry **no user-visible battery field**,
    and the battery pairing target must come from a sender-specific screen instead. If they
    name **remote OptoCom devices**, their % values are payload fields and become pairing
    targets. Whatever the primary handset displays about the *secondary handset* must reach it
    over the link, so a battery-state field in some transmission is plausible but unproven.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — ask the owner: (a) the menu path/title of this battery screen; (b) whether any
  screen names the **O2 sending units** themselves (battery, service number); (c) a
  transcription of the INFO-panel cell-mV readings partially visible in the photo. The owner
  should save the photo into the repo as `docs/evidence/2026-12-12_battery_screen.jpg` so the
  evidence is committed (AGENTS rule 4).

### 2026-12-12 (late night) — patent provenance check: neither prior-art patent is VR/Sentinel; OptoCon documented in Hollis DG05 manual

- **Done**
  - Answered the owner's question: **neither WO2014128231A1 nor GB2427366A refers to VR
    Technology, the Sentinel, or VMS.** Inventors: Arne Sieber (individual) and **Alexander
    Roger Deas** (individual; later Open Safety Equipment — a different company). Keyword and
    assignee searches (VR Technology / Closed Circuit Research / Hollis / Sentinel+infrared /
    Optocon / "sending unit") found **no VR-era filing covering the IR link** — recorded with
    date in `docs/PROTOCOL.md` §1.
  - Read Kevin Gurr's (Sentinel designer) patent family: VR-era US9567047B2 (+2 continuations)
    = variable-setpoint control + resource management; Avon-era US10792521B2 = multi-O₂-sensor
    control using metadata in the sensor's own memory (unique id, install/calibration dates,
    measurement history); US12789959B2 = O₂ consumption from loop pressure swings. **None
    mentions infrared/OptoCon/sending units.** All logged in `docs/PROTOCOL.md` §1 with claim
    citations.
  - Mined two better-than-patent documentary sources and added them to `docs/PROTOCOL.md` §1:
    - **Hollis DG05 user manual** (huishoutdoors.com): the link family is branded **OptoCon**
      ("IR transmission of PO2/PC link – no wet connectors"); remote sending units exist in
      **1-cell and 3-cell variants**; the receiver **auto-detects the device type** (`Xfunc`
      `1xo2`/`3xo2`); status screen shows **per-remote battery**, an **"Rx OK"** transmit
      indicator, and a **"factory service number"**.
    - **Kevin Gurr's own Sentinel concept description** (therebreathersite.nl, "Sensor
      polling"): the documented receiver voting algorithm (0.15/3.00 bar validity limits,
      0.20 bar agreement outlier rule, average the enabled cells) — **closes the
      median-vs-min open question** at receiver level. Cells are **Teledyne R-17D →
      Vandagraph** galvanic (mini-jack), not Aii PSR — the mV display is a transimpedance
      reading of a current-output cell.
  - `docs/PLAN.md` §13: voting question closed; three **new open questions** added (service
    number on the owner's set? device-class field in frames? battery/Rx-OK counters?).
- **Learned**
  - OptoCon is a *product family* spanning CCR electronics and Hollis dive computers — the
    same IR senders pair with DG05 computers. Everything the DG05 shows per remote device
    (battery, service number, Rx status) must exist **as fields in the broadcast payload**:
    these are free pairing targets, potentially making primary-vs-backup identification a
    display-pairing exercise instead of a gas experiment.
  - Gurr's own fault rule — faulty cell = *"output substantially the same for a range of
    different oxygen contents"* (US10792521B2 claim 16) — is the manufacturer's statement of
    the differential method our gas blocks already implement (our `physics.py` T5 flatness
    check is the bench equivalent).
  - No document anywhere gives OptoCon's bit time, framing, or checksum. Prior-art status of
    WO/GB unchanged: inspiration + candidate structure, not evidence.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — flash `firmware/` + TV-remote bring-up (unchanged); plus ask the owner: does the
  handset/OptoCon screen show a **factory service number** per sending unit, and what battery
  screen text appears per unit? Both are direct pairing targets.

### 2026-12-12 (night) — display resolutions corrected; patents read in full; polarity handled

- **Done**
  - Owner supplied real readings (`0.40` ppO₂ at 40 %, `13.1` mV) and asked whether the two
    were swapped. Verified **not swapped** by physics (13.1 is a valid air mV — Aii band
    9–14 mV — and an impossible ppO₂; 0.40 is a valid ppO₂ and an impossible mV) and by the
    CCR Explorers Sentinel teardown ("ppO2 of each cell is shown … lower button displays
    milliVolt readings"). **Corrected the earlier claim: ppO₂ per cell = 2 decimals
    (`0.21`/`0.40`), mV per cell = 1 decimal (`13.1`).** Updated `docs/PLAN.md` §2/§13,
    `docs/PROTOCOL.md` §1, `docs/CAPTURE_FORMAT.md` (header + example rows), `docs/SESSIONS.md`
    template, HANDOFF established facts 3/4/4a. Bench watch-out recorded: the primary handset
    shows *measured* AND *selected* set-point ("SP – 0.4") — log the measured one.
  - Read both prior-art patents in full (WO2014128231A1, GB2427366A) and wrote their concrete
    structural content into `docs/PLAN.md` §4 and `docs/PROTOCOL.md` §2 (see Learned).
  - `tools/classify.py`: UART parse no longer bakes in one polarity — `parse_uart8n1_runs`
    takes `mark_is_zero`, `scan_uart` tests both mappings per candidate bit time and reports
    `polarity` (`carrier=0`/`carrier=1`); verdict string includes it.
  - `tools/selftest.py` stage 3: builds a complement-polarity capture from the same payloads
    and checks (a) it re-parses with payloads recovered under `carrier=1`, (b) the *wrong*
    mapping still parses structurally but yields different bytes — i.e. polarity is a real
    ambiguity that only CRC (M3) / pairing (M4) can decide. `python3 tools/selftest.py` →
    **SELFTEST PASSED** (now incl. 3 new stage-3 checks).
- **Learned**
  - WO2014128231A1's concrete claims: UART 2400 baud *choosable*; light = logical 1; mark
    0.42 ms at 38 kHz = ~16 carrier cycles (safe vs TSOP's 10-cycle floor; ≥ 4800 baud would
    break it); one combined package 0.5–2×/s with *status + pO₂ + tank pressure + CO₂ +
    scrubber status + checksum*; simplex explicitly claimed; claims cover carriers **25–500 kHz**
    — OptCom's real carrier is unmeasured territory, the 56 kHz probe stays justified.
  - GB2427366A gives no bit-level detail: CRC on *all* data sized against burst-error runs,
    bare LED+photodiode broadcast (no fibre), duplicate wired+optical copies, receiver-side
    voting — consistent with owner's "calibration/logic live in the receiver" fact.
  - Light/dark complementation maps a UART waveform to another *structurally valid* UART
    (start/stop flip consistently, boundaries unchanged) — proven in selftest stage 3. The 8N1
    cliff determines bit time, never polarity. If OptCom idles its LED off (likely — idling
    on would burn power and trip AGC suppression on `0xFF`-like bytes), the harness polarity
    `carrier=0` matches; the patent's literal wording is the opposite. Both are carried.
  - Teardown wording (earlier today): OptCom replaces *two* loop cables (O2 sensors **and**
    scrubber temperature) — recorded in facts §9; frame-family separation added to M3 plan.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — unchanged: flash `firmware/`, TV-remote (NEC) bring-up with the VS1838B; collect
  a batch of real displayed readings into `data/displayed.csv`.

### 2026-12-12 (evening) — display formats established: per-cell ppO₂ (1 dp), battery volts (1 dp)
*(superseded the same night: ppO₂ is 2 dp, mV 1 dp — see entry above; battery fact stands)*

- **Done**
  - Owner answered open questions: **ppO₂ is displayed per cell with 1 decimal**, **battery is
    displayed as volts with 1 decimal**.
  - `docs/CAPTURE_FORMAT.md` session-log format extended: `display_ppo2_c1/c2/c3` replace the
    single `display_ppo2` column (old column still accepted by the parser). `data/displayed.csv`
    header updated to match.
  - `tools/`: `capture_io.SessionRecord.display_ppo2_cell`, `synth.py` now simulates the
    per-cell 1-dp display, `selftest.py` stage 5 gained three per-cell ppO₂ pairing checks, and
    `pairing.py`'s scale ladder widened from {1e-3…1e3} to **1e-4…1e4 (1-2-5 per decade)**.
    `python3 tools/selftest.py` → **SELFTEST PASSED** (all stage-5 targets pair through the
    expected windows: cells @1/@3/@5 16b big, battery @7 8b ×0.1, ppO₂ at scale ×0.002).
  - `docs/PLAN.md` §2/§11/§13 and `docs/PROTOCOL.md` §1/§5 updated (AGENTS.md rule 1: PLAN
    changes recorded here).
- **Learned**
  - At 0.1 ata display resolution, ppO₂ is a **corroborating** pairing target, not a primary
    one: in `air_spike_c1` two cells both display `0.2`, so ppO₂ alone cannot separate the two
    non-spiked cell fields — the mV display (finer) remains the primary target. Recorded in
    `docs/PROTOCOL.md` §5.
  - A ppO₂ (ata) display paired against a mV×10 payload needs scale ≈ 2×10⁻⁴ — the old ladder
    bottoming at 10⁻³ silently missed it (first selftest run: 3 FAILs with empty candidate
    lists). Fixed and covered by checks.
  - Battery pairing needs no battery disturbance after all: `7.8` display + a payload byte at
    V×10 pairs at scale ×0.1 (already modelled in the harness).
  - No voted ppO₂ exists on the display. If the sender carries a consensus/voted field at all,
    it must be found by framing + elimination, not by pairing against a display value.
- **Blocked on** — unchanged: TSOP4838 arrival for sender-side measurements.
- **Next** — unchanged: flash `firmware/`, TV-remote (NEC) bring-up with the VS1838B; collect a
  batch of real displayed readings (mV, incl. its decimals) into `data/displayed.csv`.

### 2026-12-12 (later) — M0 verification pass: self-test green, both firmware builds green

- **Done**
  - `python3 tools/selftest.py` → **SELFTEST PASSED** (8 stages, synthetic ground truth):
    bit time 417.0 µs exact, 100 % 8N1 validity, CRC-8 poly 0x07 matches all 180 frames,
    three 16-bit cell fields + battery @7 8b paired to displayed mV (tol 0.5), physics
    T1–T5 pass, gain recovered to 0.08 %, 1200-baud variant also recovered.
  - Tool fixes made while getting there (all inside `tools/`, covered by selftest):
    - `quantize.py`: bit-time score is now **residual per bit time (mad/T)** — raw mad always
      prefers T/2, T/3 aliases (measured: 16.3 µs at the alias 104.2 vs 17.7 µs at the true
      417.0). Aliases are killed by the 8N1 validity cliff in `classify.py`, not by mad.
    - `classify.py`: UART parser rewritten **byte-synchronous** (phase resets at each start
      bit, like a real UART receiver; trailing idle capped to the stop bit). Whole-bit tiling
      with phase carry failed on real synth jitter.
    - `synth.py`: idle line is logical **1** (SPACE), not 0 — a sign bug that made every
      frame unparseable.
    - `framing.py`: counter detection now tolerant of wraps/gaps (per-pair increments).
    - `pairing.py`: scale sweep widened to 0.001…1000 (mV×10 payload vs mV display needs ×0.1);
      battery targets parsed from the display string.
    - `physics.py`: added **T5** — non-spiked cells must stay flat during a foreign spike
      (the experiment's own cleanliness criterion); `--spike-cell` added to the CLI.
    - `physics.py` argparse `metavar` fixed for `--nargs=9` (Python 3.14 rejects `...`).
  - `firmware/` builds clean for esp32 (`sentinel_ir_capture.bin` 0x25b70). Fixes: edge mode
    never installed its GPIO ISR handler (`gpio_isr_handler_add` was missing — the ground-truth
    mode was inert); deprecated `esp_rom_uart.h` → `esp_rom_serial_output.h`; xtensa
    `uint32_t` is `long unsigned int`, so all printf formats moved to `PRIu32`/`PRId32`.
  - `selftest/` builds clean for esp32 (`sentinel_ir_selftest.bin` 0x26a80).
  - `docs/PROTOCOL.md` and `docs/SESSIONS.md` written; `captures/`, `data/displayed.csv`
    created; git initialised and everything committed.
- **Learned**
  - ESP-IDF v6.1.1 API facts (measured against the tree, not remembered): `rmt_transmit_config_t`
    has **no** `encoding_wait_ticks` anymore (only `loop_count` + `eot_level`/`queue_nonblocking`
    flags); `rmt_tx_channel_config_t` has `flags.init_level` and `invert_out`; private struct
    members (`mem_block_symbols` via the handle) are inaccessible from components; the built-in
    `rmt_new_copy_encoder()` writes a symbol array verbatim and chunks it across channel memory.
    **Decision:** dropped the hand-written `rmt_symenc` component — the built-in copy encoder does
    exactly what is needed, and re-deriving driver internals for the 6.0→6.1 reorganisation is a
    maintenance trap. `docs/PLAN.md` §14 updated (the repo no longer has `components/rmt_symenc`).
  - The RMT TX symbol-pair alternation constraint is real: runs of equal level must never land
    in adjacent symbol slots. `selftest/` handles it explicitly — natural alternation where the
    run boundary allows it, a documented **1 µs opposite-level blip** where two same-level runs
    meet (below the TSOP minimum burst ≈263 µs and below our 15 µs glitch gate, so invisible to
    both sides). Disclosed in the source comment rather than hidden.
  - Half-bit aliasing is the central quantization trap and it is *fundamental*: T/2, T/3 align
    every duration. The discriminator is protocol structure (8N1 start/stop grouping), recorded
    in `docs/PROTOCOL.md` §4.
- **Blocked on** — TSOP4838 arrival for any sender-side measurement; nothing else blocks M0.
- **Next** — flash `firmware/`, run the TV-remote (NEC) bring-up with the VS1838B already wired,
  and log it as the first entry in `docs/SESSIONS.md`.

### 2026-12-12 — M0 scaffold: repo, capture firmware, analysis pipeline, self-test

- **Done**
  - Repo scaffold created (git init + first commit followed in the same day's later entry,
    see above). `AGENTS.md` (operating rules, incl. this handoff rule),
    `docs/PLAN.md` (full plan), `docs/CAPTURE_FORMAT.md`, `docs/PROTOCOL.md`, `docs/SESSIONS.md`,
    `captures/`, `data/`.
  - `firmware/` — ESP-IDF capture app: RMT RX mode (1 µs ticks) **and** ground-truth edge-ISR
    mode, selectable at build time; MARK button on GPIO21; heartbeat lines; CSV frames on
    UART0 at 921600. Builds clean for `esp32`.
  - `tools/` — `capture_io.py`, `synth.py`, `quantize.py`, `classify.py`, `framing.py`,
    `pairing.py`, `physics.py`, `selftest.py`. Stdlib only.
  - Self-test runs the whole pipeline against synthetic captures with known ground truth.
- **Learned**
  - ESP-IDF v6.1.1 toolchain and source tree are present and working
    (`source ~/esp/esp-idf/export.sh`). PlatformIO has only the `native` platform installed —
    do not plan around Arduino.
  - numpy/pandas are **not** installed. Tools are stdlib-only by decision.
  - TSOP4838 (AGC2) cannot resolve marks shorter than ~263 µs, i.e. **4800 baud and above is
    invisible**. This is a hard limit on M1, see `docs/PLAN.md` §5.
- **Blocked on** — TSOP4838 arrival for any sender-side measurement.
- **Next** — Flash the firmware and prove the timing path with a known 38 kHz TV remote
  (M1 step 1), which can be done with the VS1838B already wired, before the TSOP4838 lands.

---

## Archive

_Nothing archived yet._

---

## Resume checklist for a new session

1. Read this file, then `docs/PLAN.md` §2 (established facts) and §15 (milestones).
2. `source ~/esp/esp-idf/export.sh && cd firmware && idf.py build` — confirm the toolchain still works.
3. `python3 tools/selftest.py` — confirm the analysis pipeline is green.
4. Pick up "Next concrete action" above.
5. When you finish, **append a dated entry to the session log above** before committing.
