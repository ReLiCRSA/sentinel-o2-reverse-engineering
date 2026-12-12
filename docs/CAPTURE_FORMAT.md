# Capture file format

The firmware (`firmware/`) and the analysis tools (`tools/capture_io.py`) both implement
this format. If either changes, change this file in the same commit.

---

## File naming

```
captures/bulk/<name>.frames.csv          # raw captures, not committed
captures/labelled/<name>.frames.csv      # labelled blocks that support a conclusion, committed
captures/labelled/<name>.session.csv     # its session log, committed
```

A capture without a session log is worthless for pairing. Never edit a captured file; if it
is wrong, re-capture.

---

## Frame file (`*.frames.csv`)

Text, one record per line. Two kinds of line.

### Comment / metadata lines — start with `#`

Free-form for the operator. Recognised prefixes:

```
# CAPTURE,<name>,<fw_rev>,<utc_date>
# HW,rx=<module>,gpio=<n>,mode=<rmt|edge>,idle_us=<n>
# BOOT,t0_us=<us>
# MARK,<n>,<t_us>
# HB,<t_us>,<frame_count>
# WARN,<text>,<t_us>
# F,<seq>,<t0_us>,<t1_us>,<n>,<durations...>
```

Everything else beginning with `#` is preserved verbatim and carried through by the tools.
`# F,...` is special: it is parsed as a frame line **and** kept as a comment — used by the
`selftest/` loopback log, where every selftest line is a comment so the log is a legal
capture file whether or not it also carries ordinary `F,` frames.

### Frame lines — start with `F`

```
F,<seq>,<t0_us>,<t1_us>,<n>,<d0>,<d1>,<d2>, ... ,<d(n-1)>
```

| Field | Meaning |
|---|---|
| `seq` | frame index since boot, monotonically increasing |
| `t0_us` | µs since boot of the **first** edge in the frame |
| `t1_us` | µs since boot of the **last** edge in the frame |
| `n` | number of durations that follow; must equal the count of `d` fields |
| `d...` | durations in µs, **signed**, alternating |

**Sign convention (memorise this):**

- `d > 0` → **MARK**: carrier present → receiver output line **LOW** (TSOP/VS output is active-low)
- `d < 0` → **SPACE**: dark → receiver output line **HIGH**

The first duration is a MARK. Signs must alternate; tools flag any frame that violates it.
Durations come from a 1 µs tick, so ±1 carrier cycle (≈26 µs at 38 kHz) of jitter is normal —
never compare durations exactly, always quantize (`tools/quantize.py`).

---

## Session log (`*.session.csv`)

One row per MARK, written by the operator **while running the experiment**, on the laptop.

```
mark,sender,state,po2_ata_c1,po2_ata_c2,po2_ata_c3,display_ppo2_c1,display_ppo2_c2,display_ppo2_c3,display_mv1,display_mv2,display_mv3,display_battery,note
```

| Column | Meaning |
|---|---|
| `mark` | matches the `# MARK,<n>` line in the frame file |
| `sender` | `primary` / `backup` / `both` / `unknown` |
| `state` | block name: `air`, `p40`, `air_spike_c1`, `air_spike_c2`, `air_spike_c3`, `miscal_40`, … |
| `po2_ata_cN` | **known physical PO₂ applied to the cell in socket N**, in ATA (at 1 ATA ambient this equals the O₂ fraction) |
| `display_ppo2_cN` | ppO₂ shown by the original receiver **for cell N** — per cell, **2 decimal places** (e.g. `0.21`, `0.40`). Confirm it is the *measured* value, not the selected setpoint |
| `display_mvN` | per-cell mV shown by the original receiver, **1 decimal** (e.g. `13.1`) |
| `display_battery` | battery reading exactly as shown — the OptoCom battery screen shows **volts per device** (owner's set: PO₂ senders `2.8`, HP senders `3.0`) |
| `note` | anything else, including units, settle time, distance, ambient light |

(The older single `display_ppo2` column is still accepted by `tools/capture_io.py` for
other receivers or older logs.)

**Two senders, one block.** Both O₂ senders broadcast continuously, so every block contains
both streams. Write **two rows sharing the same `mark` number**, one per sender
(`sender=primary`, `sender=backup`), each carrying that sender's `display_mv1..3` and
`display_battery`. The owner's set displays exactly these six mV values side by side on the
OptoCom O₂-sending-unit screen. `tools/capture_io.py`'s `join_with_session` maps every frame
to **all** rows sharing its MARK (implemented 2026-12-12, `docs/PLAN.md` §13-13); the join
cannot say which frame came from which sender — that is Stage C/D work
(`framing.find_sender_id`, `pairing.group_frames_by_sender`, `pairing.py
--sender-id-offset`), and pairing targets are sender-prefixed (`primary:mv_cell1`, …).

Example:

```csv
mark,sender,state,po2_ata_c1,po2_ata_c2,po2_ata_c3,display_ppo2_c1,display_ppo2_c2,display_ppo2_c3,display_mv1,display_mv2,display_mv3,display_battery,note
0,primary,air,0.209,0.209,0.209,0.21,0.21,0.21,13.1,13.3,12.9,2.8,baseline; settle 120s; 30cm dark room
0,backup,air,0.209,0.209,0.209,0.21,0.21,0.21,12.8,13.0,12.6,2.8,same block, read off OptoCom screen
1,primary,p40,0.400,0.400,0.400,0.40,0.40,0.40,25.3,25.6,25.0,2.8,held 90s after settle
1,backup,p40,0.400,0.400,0.400,0.40,0.40,0.40,24.7,25.1,24.4,2.8,same block
2,primary,air_spike_c1,1.000,0.209,0.209,1.00,0.21,0.21,61.2,13.3,12.9,2.8,O2 into socket 1 for 60s; others flat
2,backup,air_spike_c1,0.209,0.209,0.209,0.21,0.21,0.21,12.8,13.0,12.6,2.8,spike in the primary sender only — record which sender was spiked
```

`tools/ingest.py` joins the two files on `mark`: frames between MARK *n* and MARK *n+1*
belong to state *n*.

---

## Frame boundaries

A frame ends when the line stays idle (SPACE) longer than the configured threshold:

| Mode | Threshold | Note |
|---|---|---|
| RMT | `signal_range_max_ns` (default 60 ms) | RMT stops receiving when one level holds longer than this |
| edge | `IDLE_GAP_US` (default 10 ms) | firmware-side frame split |

If a frame is longer than the symbol buffer, the firmware emits a `# WARN,overflow` line.
Any overflow means **the frame is truncated and must not be used for framing analysis.**

---

## Mandatory integrity checks before analysis

Implemented in `tools/capture_io.py::validate()`; run them on every capture:

1. `n` equals the number of duration fields.
2. Signs alternate, starting with a MARK.
3. `t1_us − t0_us` equals the sum of `|d|` within tolerance — a mismatch means the receiver
   dropped time inside the frame (AGC dropout). See `docs/PLAN.md` §6.
4. Frame symbol-count histogram is sharply peaked for a fixed-format protocol — a wide spread
   means marks are being eaten.
5. Repeated captures of an unchanged sender state produce identical decoded frames.
