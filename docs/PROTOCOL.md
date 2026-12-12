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
| Target is a Sentinel-family CCR (VR Systems / Hollis); its optical data link is called **OptCom** | strong | owner's device knowledge; Sentinel documentation describes OptCom as an infrared link replacing hard-wired handset cabling |
| There are **two independent senders** (primary + backup), each broadcasting its own stream | strong | owner's device knowledge; each sending unit has its own cells, battery and IR emitter |
| The link is **simplex** — the sender never reacts to the handset | confirmed (by owner, as fact) | stated by the device owner; consequence: no handshake or addressing exchange exists to find |
| Calibration is performed **only on the receiver side**; the sender's payload is raw | confirmed (by owner, as fact) | stated by the device owner; consequence: our module must own per-cell coefficients |
| The set displays **ppO₂ per cell, 1 decimal place** (no voted ppO₂ on the display) | confirmed (by owner, 2026-12-12) | owner statement; `docs/PLAN.md` §13 "Answered"; per-cell ppO₂ pairing exercised in selftest stage 5 |
| The set displays **battery as volts, 1 decimal** | confirmed (by owner, 2026-12-12) | owner statement; battery pairing by arithmetic needs no battery disturbance (selftest stage 5: battery byte @7 pairs at scale ×0.1) |

## 2. Encoding hypothesis

| Claim | Tag | Evidence |
|---|---|---|
| Carrier is in the 38 kHz class, mark = carrier present | strong | OptCom is an IR link using consumer-style IR components (prior art below); bench plan verifies with a known 38 kHz TV remote (M1 step 1) |
| Encoding is **UART-style 8N1 at ~1200–2400 baud**, fixed-length CRC-checked payload, several frames per second | tentative | **WO2014128231A1** (rebreather IR data transfer): *"UART asynchronous serial communication protocol with 2400 BAUD. Logical 1 = infrared diode emits light for 0.42 ms at 38 kHz… Data package transmitted 0.5 to 2 times per s… includes status of the rebreather, readings of pO₂ sensors… checksum."* **GB2427366A**: *"All data is sent with CRC codes"*, parallel copies of the same data. To be tested by `tools/classify.py` validity cliff (M2) |
| Payload carries: sender id, three galvanic cell readings, battery state, status/fault flags, sequence counter, checksum | tentative | inferred from what the original receiver displays (per-cell mV, ppO₂, battery) and from patent prior art; each field must be *paired* against a displayed value (M4) before being listed as strong |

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
3. Decimals on the mV display (`11` vs `11.4`) — sets the payload LSB size.
4. Any other displayed value (temperature, scrubber, alarms, tank pressure).
5. Median vs min-of-three voting inside the **control loop** — the display shows ppO₂ per
   cell, but the voted value the loop acts on is not displayed; with gas states
   1.000/0.209/0.209 both candidate rules give the same answer. **Unresolvable** with the
   available states. Record, don't guess.
6. ppO₂ (ata) vs %O₂ in the payload — indistinguishable at constant 1 ATA; the display's
   ata-style values (`0.2`/`0.4`) hint at ata but do not prove the payload's unit.
7. Exact sender variant (Sentinel LSS Level 3 / Expedition / VMS Redbare / Hollis Explorer).

**Answered 2026-12-12 (owner):** ppO₂ per cell at 1 decimal; battery as volts at 1 decimal.
Note the consequence for pairing: at 0.1 ata resolution a spike state shows two cells both at
`0.2`, so the **mV display is the primary pairing target** and per-cell ppO₂ is a corroborating
weak target (selftest stage 5 covers both).

---

## Evidence index

| Evidence | Supports |
|---|---|
| `python3 tools/selftest.py` output, 2026-12-12 | §4 pipeline claims (synthetic ground truth) |
| WO2014128231A1, GB2427366A | §2 encoding hypothesis |
| Aii PSR-11-39-JD data sheet | §3 sensor band |
| Vishay TSOP4838 datasheet + application notes | §4 hardware limits |
| Owner statements (device facts 1–4 in §1) | §1, and the gas-state inventory in `docs/PLAN.md` §2 |

_No capture files yet — the first real capture updates this file in the same commit._
