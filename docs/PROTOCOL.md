# Sentinel OptCom IR link — findings

Every claim here carries a confidence tag and the evidence that supports it.

| Tag | Meaning |
|---|---|
| **confirmed** | passed its acceptance criterion in `docs/PLAN.md` §10, with named capture files and tool output |
| **strong** | supported by documentary prior art or repeated observation, not yet by our own capture |
| **tentative** | hypothesis or untested assumption, scheduled for a specific test |

No claim in this file is `confirmed` yet: no real sender has been captured (blocked on
TSOP4838 delivery, see `HANDOFF.md`). That is expected and honest, not a gap to paper over.

---

## 1. Device and link

| Claim | Tag | Evidence |
|---|---|---|
| Target is a Sentinel-family CCR (designed by Kevin Gurr at VR Technology / Closed Circuit Research; VR sold to Avon 2011; Sentinel marketed today by VMS Rebreathers); its optical data link is **OptCom / Optocon** | strong | owner's device knowledge; CCR Explorers Sentinel teardown: *"OptCom is an Infrared (IR) technology to replace the hard-wired cabling"*; Hollis DG05 manual: *"Optocon (IR transmission of PO2/PC link) – No wet connectors"*; trade history: DIVER magazine (Menduno 2014), TDI SDI interview with Gurr |
| **Neither prior-art patent belongs to VR/Sentinel/VMS** — no VR, Hollis, Closed Circuit Research, Sentinel, Optocon or "sending unit" patent filing found | confirmed (searched 2026-12-12, Google Patents assignee/inventor/keyword) | GB2427366A inventor: **Alexander Roger Deas**, individual applicant (Edinburgh; comms/fault-tolerance inventor, later Open Safety Equipment — a *different* rebreather company). WO2014128231A1 inventor: **Arne Sieber**, individual. Gurr's own patents (US9567047B2 dive-computer control; US10792521B2, US12789959B2 filed under **Avon**, 2014+) cover control/voting logic, not the IR link. The two prior-art documents remain exactly that: prior art |
| Optocon is a **product family beyond the CCR itself**: Hollis DG05 computers take Optocon PO₂ interfaces with **single- or triple-cell remote sending units**, and the receiver *auto-detects which device is connected* (*"Automatic external sensor sensing (Xfunc) – the unit knows what is connected to the Optocon port"*, modes `1xo2`/`3xo2`) | strong (existence); tentative (payload consequence) | Hollis DG05 user manual (huishoutdoors.com). Auto-detection implies each transmission identifies its **device type** — expect a device-class field in the payload; M3/M4 look for it. Also asks which variant (1-cell vs 3-cell sender) the owner's unit pairs with |
| The Optocon status screen shows, **per remote device**: battery status, a transmit-quality indicator ("**Rx OK**"), and a "**factory service number** (#10)" | strong (manual); tentative as pairing targets | Hollis DG05 manual. If the owner's set shows a service/serial number per sending unit, it becomes a *third* pairing target — pairing a payload ID field against a displayed number directly identifies which stream is primary vs backup, complementing the differential-gas method. **2026-12-12 update:** the owner's battery screen shows battery boxes only — no service number, no "Rx OK" indicator visible (see battery-screen rows below) |
| Sentinel **cell validation/voting is documented** (receiver side): disable cell if < 0.15 bar or > 3.00 bar; if two cells agree within 0.20 bar, disable the outlier; re-enable all if all fail the same way; **average the enabled cells** | strong | Kevin Gurr's own Sentinel concept description (therebreathersite.nl, "Sensor polling" rules 1–7); teardown: *"average reading from remaining 1, 2 or 3 cells"*. Resolves the old median-vs-min open question at the display/logic level — and it lives entirely in the receiver, consistent with the calibration fact |
| Gurr's documented fault rule: a cell is faulty if *"the output … is substantially the same for a range of different oxygen contents"* | strong (patent text); relevant to us as method | US10792521B2 claim 16 (Avon 2014 priority). This is **exactly** the differential method our gas states implement — `tools/physics.py`'s T5 flatness check is the bench version of the manufacturer's own rule |
| **Kevin Gurr's patent family covers receiver-side control/logic only — never the IR link**. VR-era: US9567047B2 (+US20170106954, US20170283020; filed 2010, Gurr & Bushell personally) = variable-setpoint control (reduction coefficient 0.75–0.95) + dive resource management — the Sentinel/Explorer control logic. Avon-era: US10792521B2/US20170100610 (priority 2014-03-27) = multi-O₂-sensor control using **metadata stored in the sensor's own memory**: unique sensor id, install/manufacture date, expected lifetime, calibration date/time/result, measurement history; controller flags faulty sensors and writes status back into the sensor memory. US12789959B2 (2021): O₂ consumption derived from loop pressure swings | confirmed (claims read 2026-12-12) | Google Patents / USPTO bibliographic + claim texts. **No mention of infrared, optics, Optocon, or sending units in any of them.** Consequence: the metadata fields (sensor id, calibration data, status) are what this designer's systems demonstrably care about carrying — a prior-art nudge that the OptoCon payload contains id/status fields, but no frame or bit-level detail is available anywhere |
| Cells are **Teledyne R-17D → VR-badged Vandagraph** galvanic cells (mini-jack connector), not Aii PSR | strong | CCR Explorers teardown ("O2 Cells" section). R-17-class galvanic cells output **current** ∝ pO₂; the displayed mV is a transimpedance conversion. The Aii 9–14 mV air band remains a plausibility band, not a spec for this device |
| OptCom replaces **multiple internal cables**, not just the O2 senders: the teardown lists both *"cable from o2 sensors into electronic pod"* and *"cable from scrubber (temperature) monitor to electronics"* | strong | CCR Explorers teardown (Wiring Loom section). Consequence: the link may carry **several sender types**; identifying the O2 frames is an explicit decode step (pairing decides it) |
| **No public OptCom specification exists** — protocol internals are unknown, not documented | confirmed (searched 2026-12-12) | VR Systems docs domain (technologyindepth.com, hosted the "What is OptCom?" article) is now a parked placeholder; no spec found via web or patent search. Every encoding/payload claim below is therefore prior-art inference or measurement territory |
| There are **two independent senders** (primary + backup), each broadcasting its own stream | confirmed (owner's OptoCom O2-sending-unit screen shows primary + backup separately, 2026-12-12) | owner device observation; each sending unit has its own cells, battery and IR emitter |
| The link is **simplex** — the sender never reacts to the handset | confirmed (by owner, as fact) | stated by the device owner; consequence: no handshake or addressing exchange exists to find |
| Calibration is performed **only on the receiver side**; the sender's payload is raw | confirmed (by owner, as fact) | stated by the device owner; consequence: our module must own per-cell coefficients |
| The set displays **ppO₂ per cell, 2 decimal places** (`0.21` air, `0.40` at 40 %) | confirmed (by owner, 2026-12-12; cross-checked) | owner statement; consistent with CCR Explorers Sentinel teardown ("ppO2 of each cell is shown… lower button displays milliVolt readings"); physical check: 0.40 is a plausible ppO₂, an impossible mV |
| The set displays **per-cell mV with 1 decimal** (`13.1`) | confirmed (by owner, 2026-12-12; cross-checked) | owner statement; 13.1 mV sits inside the Aii PSR air band (9–14 mV) and 13.1 ata is an impossible ppO₂ — the fields cannot be swapped |
| The OptoCom menu's battery screen lists **five OptoCom devices with battery voltages**: `3xPO2` 2.8 V (primary 3-cell PO₂ sender), `BakPO2` 2.8 V (backup PO₂ sender), `HP Dil` 3.0 V (diluent HP sender), `HP O2` 3.0 V (oxygen HP sender), `TPM` 3.2 V **greyed out** (scrubber temperature stick — currently offline) | confirmed (owner transcription from their set, 2026-12-12) | Owner verbatim. **Full retraction: my photo-derived labels `PY01`/`PY02`/`BB01` and %-values were twice-wrong agent misreads of the photo — only owner transcriptions are evidence.** Each OptoCom unit runs a single 3 V-class cell (2.8–3.2 V) — matches the documented Hollis ORI module (*"single user-replaceable CR123"*). Pairing targets: sender battery fields at the ~2.8 V scale |
| The owner's OptoCom network = **2 PO₂ senders + 2 HP senders + 1 temperature stick** — M3 must expect **≥5 frame families/IDs** (4 online now) and *separate* O₂ frames from HP/TPM frames rather than assume | confirmed (owner 2026-12-12) | Independent agreement with the teardown (*OptCom replaces the O2-sensor cable **and** the scrubber-temperature cable*; *"Digital HP sensors, HP pressure read on primary handset"*) and with WO2014128231A1's package contents (pO₂ + tank pressure + scrubber status). `3xPO2` naming parallels the DG05 `3xo2` 3-cell sender variant |
| The OptoCom O₂-sending-unit screen shows **6 mV values in one view: 3 for `3xPO2` (primary) + 3 for `BakPO2` (backup), side by side** | confirmed (owner 2026-12-12) | Owner. The set therefore has **two complete 3-cell senders (6 cells)**. Log **one session-CSV row per sender per MARK** (`sender=primary`/`backup`, each with its own `display_mv1..3` + `display_battery`); pairing then labels all six payload cell fields by display alone, and a spike labels sender × cell directly. The two PO₂ senders' battery readings are identical (2.8 V), so battery pairs as a value class but **cannot** label primary vs backup — the mV screen does |
| The receiver tracks **online/offline presence per OptoCom device** — the offline `TPM` is greyed out yet still shows a battery value (cached) | confirmed (observation, 2026-12-12); tentative (mechanism) | Owner transcription. Most likely mechanism = presence/absence of a per-ID frame family, not a presence flag; test at M3: remove the TPM stick, capture, look for a vanishing frame family |
| No voted ppO₂ on the display (per-cell only) | strong | owner observation; a consensus field, if the sender carries one at all, must be found by framing/elimination |

## 2. Encoding hypothesis

| Claim | Tag | Evidence |
|---|---|---|
| Carrier is in the 38 kHz class, mark = carrier present | tentative (downgraded from strong 2026-12-12) | **not** documented for OptCom (no public spec). 38 kHz is the consumer IR standard used by the patent prior art below; WO2014128231A1's claims generalize carriers to **25–500 kHz**, so the carrier must be measured at M1. 0.42 ms mark ≈ 16 cycles at 2400 baud sits safely above the TSOP4838 10-cycle floor; ≥ 4800 baud marks fall under it. M1 step 1 calibrates at 38 kHz with a known remote; a 56 kHz probe part tests a different carrier |
| Encoding is **UART-style 8N1 at ~1200–2400 baud**, fixed-length CRC-checked payload, broadcast packages 0.5–2×/s | tentative | **WO2014128231A1** (read in full 2026-12-12): *"a UART asynchronous serial communication protocol with 2400 BAUD can be chosen… emits light for 0.42 ms with a frequency of 38 kHz… The data package is transmitted in predefined intervals, preferable 0.5 to 2 times per s, and includes: Status of the rebreather / Readings of pO₂ sensors / Readings of the tank pressure sensors / Reading of a CO₂ sensor / Scrubber status / Checksum."* **GB2427366A**: *"All data is sent with CRC codes to determine if any bit or bit combination is corrupt up to a designed bit error run length"*; bare LED+photodiode broadcast without fibre; *"asynchronous serial protocol such as that used in RS232 or a PCM stream"*. **Prior art only — not OptCom documentation.** To be tested by `tools/classify.py` validity cliff (M2) |
| Signalling polarity (light = 1 vs light = 0) is an **open parameter**; both are carried through the pipeline | tentative | WO2014128231A1 states light = logical 1 literally — but then idle-high idles the LED on and `0xFF`+stop ≈ 3.75 ms continuous light exceeds TSOP-class AGC suppression (~1.8 ms), so real implementations commonly invert. Complementation maps a UART to another structurally valid UART: the 8N1 cliff cannot decide polarity (proven in selftest stage 3); `classify.py` scans both (`carrier=0`/`carrier=1`), CRC (M3) and pairing (M4) decide |
| Payload carries: sender id, three galvanic cell readings, battery state, status/fault flags, sequence counter, checksum | tentative (**straw man**, not a claim about OptCom) | assembled from (a) what the original receiver displays and (b) the patent descriptions above. `tools/synth.py` uses exactly this shape **as a known-ground-truth harness only**; the real payload is whatever M3/M4 measure. OptCom may instead carry one combined frame type (WO2014128231 puts all sensors in one package) or separate senders per subsystem (O2 units + scrubber temperature) |
| Measurement chain (IR receiver → GPIO ISR → `esp_timer`) quantizes a real 38 kHz transmission to the carrier-cycle grid within ±1 cycle | **confirmed (bench, 2026-12-12)** | VS1838B + edge-mode firmware, 47 frames / 1747 runs from a Panasonic remote: worst deviation 13.1 µs < 26.3 µs (1 cycle); `quantize.py` cliff T = 446.0 µs, coverage 1.000, cells [1,2,3,6]T. Evidence: `captures/bulk/2026-12-12_vs1838b_tvremote.frames.csv`, `docs/SESSIONS.md` |
| The bring-up remote is 38 kHz-class, unit cell ≈ 446 µs — Panasonic/Kaseikyo family (nominal unit 432–444 µs), **not** NEC (562 µs) and not RC5 (889 µs half-bit) | tentative | Owner confirmed a Panasonic remote; measured cell grid matches the documented family unit within ≈3 %; the observed lead-in structure (one 6T mark + 2T space per frame) does not match the documented Kaseikyo header (8T/4T), so family attribution rests on the unit, not the frame; exact model unknown. Ground-truth role (see `docs/PLAN.md` §16-1): the remote calibrates *our measurement chain*, not the Sentinel |

## 3. Physical ground truth (gas and sensor) — this is what makes decoding testable

| Claim | Tag | Evidence |
|---|---|---|
| Air = 0.209 ATA, 40 % state = 0.400 ATA, spike = 1.000 ATA; differential ratios are exact: Δ_global = 0.191 ATA, Δ_spike = 0.791 ATA, **Δ_spike/Δ_global = 4.1414** | confirmed (physics) | arithmetic from the gas states the owner can produce; implemented and tested in `tools/physics.py` (selftest stage 6) |
| Cells are Aii PSR-11-39-JD class: 9–14 mV in air → 43–67 mV/ATA, ±2 % FS, T90 6 s, absolute zero, linear in partial pressure | strong | Analytical Industries PSR-11-39-JD data sheet; used as a plausibility band for the displayed mV, not as a measurement |
| One-point air calibration is sufficient: `k_i = 0.209 ATA / field_i(air)` | strong | sensor accuracy (±2 % FS) dominates the arithmetic error; `tools/physics.py` computes the coefficients; the 40 % state *proves* linearity rather than improving the fit |
| Deliberate miscalibration predicts `0.209² / P_cal`: cal at 0.40 ATA → air reads **0.11**; cal at 1.00 ATA → air reads **0.04** | strong (model prediction) | pure-gain model in `tools/physics.py::miscalibration_predictions`, exercised by selftest stage 6; the real handset's deviation from these numbers reveals its offset/gain model (bench-only test) |

## 4. Capture chain (our own instrumentation — verified against synthetic truth only)

| Claim | Tag | Evidence |
|---|---|---|
| The pipeline can recover bit time, 8N1 structure, checksum, fields, pairing and physics from a duration capture | confirmed **for synthetic ground truth only** | `python3 tools/selftest.py` → SELFTEST PASSED (2026-12-12): bit time 417.0 µs recovered exactly, 100 % 8N1 validity, CRC-8 poly 0x07 found matching all 180 frames, three 16-bit cell fields + 8-bit battery paired to displayed mV within 0.5, T1–T5 physics pass, gain recovered to 0.08 % |
| Bit-time estimation must be scored as residual **per bit time** (mad/T); raw residual always prefers T/2, T/3 aliases | confirmed (method finding) | measured on synthetic capture: raw mad 16.3 µs at T=104.2 vs 17.7 µs at the true 417.0 — the alias *scores better*; fixed in `tools/quantize.py::estimate_bit_time` docstring. A real capture is disambiguated by the 8N1 validity cliff, not by mad alone |
| TSOP4838 (AGC2) cannot see marks shorter than ~10 carrier cycles ≈ 263 µs → **4800 baud and above is invisible**; bursts > ~1.8 ms at high duty are suppressed; output pulls up to its own supply rail | strong | Vishay TSOP4838 datasheet application notes. Consequence for M1: rule out AGC dropout before inventing exotic protocols (`docs/PLAN.md` §6, AGENTS.md rule 6) |
| The capture firmware emits a self-describing CSV stream; truncation is announced, never silent | strong (implemented, not yet bench-verified) | `docs/CAPTURE_FORMAT.md`, `# WARN,overflow` lines; `tools/capture_io.py::validate()`; selftest stage 7 shows a dropped mark surfaces as a wall/sum mismatch |

## 5. Open questions (do not guess — these are M1/M2 measurements)

1. Sender cadence (frames/s) and burst structure; are frames duplicated per burst (GB2427366 describes parallel copies)?
2. Actual bit time — 1200 / 2400 / something else. If ≥ 4800 baud the TSOP4838 is deaf and we escalate parts.
3. Any other displayed value (temperature, scrubber, alarms, tank pressure).
4. Median vs min-of-three voting inside the **control loop** — the display shows ppO₂ per
   cell, but the voted value the loop acts on is not displayed; with gas states
   1.000/0.209/0.209 both candidate rules give the same answer. **Unresolvable** with the
   available states. Record, don't guess.
5. ppO₂ (ata) vs %O₂ in the payload — indistinguishable at constant 1 ATA; the display's
   ata-style values (`0.21`/`0.40`) hint at ata but do not prove the payload's unit.
6. Exact sender variant (Sentinel LSS Level 3 / Expedition / VMS Redbare / Hollis Explorer;
   "dumb" analogue secondary vs iSec).

**Answered 2026-12-12 (owner, cross-checked with the Sentinel teardown):** ppO₂ per cell at
**2 decimals**; mV per cell at **1 decimal**; battery as volts at 1 decimal. Consequence for
pairing: in a spike state the two air cells both display `0.21`, so ppO₂ alone still cannot
separate the two non-spiked fields — **mV (1 dp) is the primary pairing target**, ppO₂ a strong
secondary one. Bench watch-out: confirm a logged `0.40` is a *measured* cell value, not the
*selected setpoint* (the primary handset shows both).

---

## Evidence index

| Evidence | Supports |
|---|---|
| `python3 tools/selftest.py` output, 2026-12-12 | §4 pipeline claims (synthetic ground truth) |
| CCR Explorers, "Sentinel LSS Level 3 Teardown" (2012): OptCom definition, wiring-loom contents, secondary-handset ppO₂-per-cell + mV displays | §1 device/link facts, display resolutions |
| WO2014128231A1, GB2427366A | §2 encoding hypothesis (**prior art, not OptCom docs**) |
| Aii PSR-11-39-JD data sheet | §3 sensor band |
| Vishay TSOP4838 datasheet + application notes | §4 hardware limits |
| Owner statements (device facts in §1) | §1, and the gas-state inventory in `docs/PLAN.md` §2 |

_No capture files yet — the first real capture updates this file in the same commit._
