# AGENTS.md — sentinel-o2-module

Operating rules for any agent (or human) working in this repository. Read this file
before making changes.

---

## Rule 1 — Keep `HANDOFF.md` current (mandatory)

`HANDOFF.md` is the entry point for a clean session. A new session must be able to resume
work from that file alone, with no other context.

**You must update `HANDOFF.md` in the same commit as the work it describes.** Update it:

- when a milestone (M0–M5) starts or finishes;
- when an experiment/capture block is run — record what was measured and what it proved;
- when any protocol claim moves between `tentative` → `strong` → `confirmed`;
- when a decision is made (hardware, framing, scaling, baud) — record the decision *and* why;
- when something fails or a constraint is discovered (AGC dropout, baud too fast, carrier mismatch);
- **before ending a working session**, even if the work is unfinished — state exactly where
  you stopped and what the next concrete action is.

Format for each dated entry (newest first, at the top of the "Session log" section):

```
### YYYY-MM-DD — <one-line summary>
- Done: <what changed, with file paths>
- Learned: <facts established, and the evidence for them>
- Blocked on: <hardware / information / decision, or "nothing">
- Next: <the single next concrete action>
```

Rules for writing it:

- Facts carry evidence. Write *which capture file* or *which tool run* supports a claim.
- Do not delete history. Append. Move stale material to the "Archive" section at the bottom.
- Keep the top "Current state" block accurate: milestone, blockers, next action. That block
  is what a new session reads first.
- If you change anything in `docs/PLAN.md`, say so in `HANDOFF.md`.

---

## Rule 2 — This device is life-support equipment. Monitor-only.

- Nothing in this repository may transmit control signals to a rebreather, drive an oxygen
  solenoid, or otherwise influence injection. `firmware/` is a **listener**.
- Any transmit capability (RMT TX, IR LED) exists solely for loopback self-test of our own
  decoder, and must be built into a clearly-labelled self-test target, not the receiver build.
- Gas experiments (100 % O₂, deliberate miscalibration) are bench-only. Never dive while an
  experiment is in progress. Restore a correct air calibration after a miscalibration test
  and record that you did.

---

## Rule 3 — Evidence discipline

- `docs/PROTOCOL.md` states every claim with a confidence tag: `confirmed` / `strong` /
  `tentative`, plus the capture files and tool output that support it.
- A claim is not `confirmed` until the acceptance checklist in `docs/PLAN.md` §10 passes for it.
- Prefer differential measurements (differences between known gas states) over absolute fits —
  they cancel offset, gain, scaling and units.
- Do not hard-code a protocol assumption before it is measured. The UART-8N1 hypothesis is a
  hypothesis until `tools/classify.py` says otherwise.

---

## Rule 4 — Captures are data, treat them as such

- Labelled blocks that support a conclusion are **committed** (`captures/labelled/`).
- Bulk/unlabelled captures are **not committed** (`captures/bulk/`, gitignored).
- Every capture needs a session log recording state, gas fraction, and the displayed values
  read off the original receiver. A capture with no session log is worthless for pairing.
- Never edit a captured file. If it is wrong, re-capture.

---

## Rule 5 — Tooling conventions

- Analysis tools live in `tools/`, Python 3, **standard library only** (no numpy/pandas —
  this box does not have them installed).
- Every tool must be runnable as `python3 tools/<name>.py --help`.
- Analysis logic lives in importable functions, not only in `__main__`, so `tools/selftest.py`
  can drive it.
- **`python3 tools/selftest.py` must pass before committing any change to `tools/`.** It runs
  the whole pipeline against synthetic captures with a known ground truth.
- Firmware builds with ESP-IDF (`~/esp/esp-idf`, v6.1.1):
  ```bash
  source ~/esp/esp-idf/export.sh
  cd firmware && idf.py set-target esp32 && idf.py build
  ```

---

## Rule 6 — Do not guess at hardware limits

The capture device (TSOP4838, AGC2) has hard limits: minimum burst 10 carrier cycles
(≈263 µs at 38 kHz), suppression of bursts longer than ~1.8 ms at high duty cycle, and it
pulls its output up to its own supply rail. When a result looks exotic, first rule out AGC
dropout and truncation using the checks in `docs/PLAN.md` §6 before believing a protocol.

---

## Key files

| File | Purpose |
|---|---|
| `HANDOFF.md` | **Start here.** Current state, blockers, next action, session log |
| `docs/PLAN.md` | Full reverse-engineering plan, acceptance criteria, risks |
| `docs/PROTOCOL.md` | Findings, tagged with confidence + evidence |
| `docs/SESSIONS.md` | Human-readable experiment log template and notes |
| `docs/CAPTURE_FORMAT.md` | Exact capture file format (firmware and tools agree on this) |
| `firmware/` | ESP-IDF capture firmware (listener) |
| `tools/` | Python analysis pipeline + self-test |
| `captures/` | Capture files + session logs |
| `data/displayed.csv` | Values read off the original receiver (pairing targets) |
