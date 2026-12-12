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

_None yet — first entry will be the VS1838B TV-remote bring-up (M1 step 1), which proves
the timing path with a known 38 kHz protocol before any real sender capture._
