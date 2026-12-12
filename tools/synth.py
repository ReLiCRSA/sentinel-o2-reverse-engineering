"""synth — synthetic capture generator with a known ground truth.

Produces captures in the exact docs/CAPTURE_FORMAT.md layout so the whole analysis
pipeline (capture_io → quantize → classify → framing → pairing → physics) can be
exercised against known answers (AGENTS.md rule 5: selftest must pass).

The synthetic protocol deliberately matches the working hypothesis in docs/PLAN.md §4
(38 kHz-class UART 8N1, fixed payload, CRC-8) — **that is a harness, not evidence
about the real sender.** Selftest passing proves the tools work; it proves nothing
about the Sentinel until real captures replace these files.

The physics ground truth (gains, offsets, gas states) is fully independent of the
bit-level protocol, so the Stage-E tests are validated against physical anchors,
not against the synthetic framing choices.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from capture_io import Frame, Mark, SessionRecord

AIR_ATA = 0.209
P40_ATA = 0.400
SPIKE_ATA = 1.000


@dataclass
class SynthGround:
    """Everything the generator knows and the selftest checks recovery against."""
    bit_us: float
    frames_per_state: int
    id_byte: int                          # primary sender ID
    id_byte_backup: int                   # backup sender ID (two senders per MARK block)
    gains_by_sender: dict               # sender -> cell gains (mV×10 per ATA)
    cells_mv10: list[int]                 # payload values in air (mV x 10)
    cell_gains: list[float]               # primary gains, kept for stage 6 ground truth
    batt10: int
    crc_poly: int
    crc_init: int
    jitter_us: int
    states: list[str] = field(default_factory=list)


@dataclass
class SessionPlan:
    """Known physical states + what the (simulated) original receiver displayed."""
    spike_socket: int                     # 0-based socket index spiked in air_spike state
    po2_by_state: dict[str, list[float]]  # state -> per-cell PO2 (ATA)
    ground: SynthGround


def crc8(data: bytes, poly: int, init: int = 0x00) -> int:
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _po2_for_state(plan: SessionPlan, state: str) -> list[float]:
    if state in plan.po2_by_state:
        return plan.po2_by_state[state]
    raise KeyError(f"unknown state {state!r}")


def cell_counts(plan: SessionPlan, cell: int, state: str,
                sender: str = "primary") -> int:
    """True payload count for one cell field in one state (no noise)."""
    g = plan.ground
    po2 = _po2_for_state(plan, state)[cell]
    return round(g.gains_by_sender[sender][cell] * po2)


def default_plan(frames_per_state: int = 60) -> SessionPlan:
    gains_primary = [480.0, 495.0, 512.0]        # mV×10 per ATA → 48.0/49.5/51.2 mV/ATA
    gains_backup = [523.0, 540.0, 556.0]         # distinct spread: the two senders must
    # be separable by pairing exactly like the real primary/backup will be
    ground = SynthGround(
        bit_us=417.0,                      # ≈2400 baud
        frames_per_state=frames_per_state,
        id_byte=0xA5,
        id_byte_backup=0x5A,
        gains_by_sender={"primary": gains_primary, "backup": gains_backup},
        cells_mv10=[100, 104, 107],        # air readings, mV×10 (10.0..10.7 mV: in spec)
        cell_gains=gains_primary,          # stage-6 ground truth = primary sender
        batt10=78,
        crc_poly=0x07,
        crc_init=0x00,
        jitter_us=26,                      # ±1 carrier cycle at 38 kHz
        states=["air", "air_spike_c1", "p40"],
    )
    spike = 0
    return SessionPlan(
        spike_socket=spike,
        po2_by_state={
            "air": [AIR_ATA] * 3,
            "air_spike_c1": [SPIKE_ATA, AIR_ATA, AIR_ATA],
            "p40": [P40_ATA] * 3,
        },
        ground=ground,
    )


def build_payload(ground: SynthGround, state: str, plan: SessionPlan,
                  seq: int, rng: random.Random, sender: str = "primary") -> bytes:
    c = [cell_counts(plan, i, state, sender) for i in range(3)]
    for i in range(3):                     # quantisation / ADC noise, ±2 counts
        c[i] += rng.randint(-2, 2)
    batt = ground.batt10 + rng.randint(-1, 1)
    flags = 0x08 if state.startswith("air_spike") else 0x00  # disagreement alarm
    payload = bytearray()
    payload.append(ground.id_byte if sender == "primary" else ground.id_byte_backup)
    for v in c:
        payload.append((v >> 8) & 0xFF)
        payload.append(v & 0xFF)
    payload.append(batt & 0xFF)
    payload.append(flags)
    payload.append(seq & 0xFF)
    payload.append(crc8(bytes(payload), ground.crc_poly, ground.crc_init))
    return bytes(payload)


def encode_uart8n1(payload: bytes, bit_us: float, idle_bits: int,
                   jitter_us: int, rng: random.Random) -> list[int]:
    """Encode payload as UART-8N1 mark/space durations with merged runs.

    Convention (docs/CAPTURE_FORMAT.md): positive = MARK = line low = carrier on.
    Idle line is high (SPACE). A frame record starts at its first MARK.
    """
    bits: list[int] = [1] * idle_bits      # idle line is HIGH = logical 1 = SPACE
    for b in payload:
        bits.append(0)                     # start bit = MARK (line low = logical 0)
        bits.extend((b >> i) & 1 for i in range(8))
        bits.append(1)                     # stop bit = SPACE
    # duration of each bit, jittered at the edge that closes it
    durs: list[tuple[int, bool]] = []      # (µs, is_mark)
    for bit in bits:
        d = round(bit_us + rng.uniform(-jitter_us, jitter_us))
        durs.append((max(1, d), bit == 0))
    # merge consecutive same-level bits — a capture can only see edges
    runs: list[int] = []
    for d, is_mark in durs:
        signed = d if is_mark else -d
        if runs and (runs[-1] > 0) == (signed > 0):
            runs[-1] += signed
        else:
            runs.append(signed)
    # drop the leading idle SPACE: frame records begin with a MARK
    while runs and runs[0] < 0:
        runs.pop(0)
    return runs


def generate(plan: SessionPlan, seed: int = 1234) -> tuple[dict, list[SessionRecord]]:
    """Build (capture dict as in capture_io.read_capture, session records)."""
    rng = random.Random(seed)
    ground = plan.ground
    comments = [
        "# CAPTURE,synthetic_selftest,synth,static",
        "# HW,rx=synthetic,gpio=none,mode=edge,idle_us=10000,tick_us=1",
        "# NOTE:synthetic ground truth — harness for tools/selftest.py, not a measurement",
    ]
    frames: list[Frame] = []
    marks: list[Mark] = []
    session: list[SessionRecord] = []

    t = 1_000_000
    seq = 0
    senders = sorted(plan.ground.gains_by_sender)
    for k, state in enumerate(ground.states):
        comments.append(f"# MARK,{k},{t},s,{state}")
        marks.append(Mark(index=k, t_us=t, source="s", state=state))
        po2 = _po2_by_state(plan, state)
        # docs/CAPTURE_FORMAT.md: one session row per sender per MARK — the
        # OptoCom screen displays primary and backup mV side by side.
        for sender in senders:
            gains = ground.gains_by_sender[sender]
            mv_disp = [round(gains[i] * po2[i] / 10.0 + rng.uniform(-0.1, 0.1), 1)
                       for i in range(3)]
            # Sentinel displays ppO2 per cell, 1 decimal place
            pp_disp_cell = [round(po2[i], 1) for i in range(3)]
            batt10 = ground.batt10 if sender == "primary" else ground.batt10 - 3
            session.append(SessionRecord(
                mark=k, sender=sender, state=state,
                po2_ata=list(po2),
                display_ppo2=None,
                display_ppo2_cell=pp_disp_cell,
                display_mv=mv_disp,
                display_battery=f"{batt10 / 10:.1f}V",
                note="synthetic",
            ))
        # interleave the two senders' broadcasts inside the block, as on the bench;
        # each sender keeps its own sequence counter (real senders never share one)
        per_sender_frames = {s: 0 for s in senders}
        for _ in range(ground.frames_per_state):
            for sender in senders:
                payload = build_payload(ground, state, plan,
                                        per_sender_frames[sender], rng, sender)
                per_sender_frames[sender] += 1
                runs = encode_uart8n1(payload, ground.bit_us, 20, ground.jitter_us, rng)
                t0 = t + rng.randint(500, 2000)
                total = sum(abs(d) for d in runs)
                frames.append(Frame(seq=seq, t0_us=t0, t1_us=t0 + total, durations=runs))
                seq += 1
                t = t0 + total + rng.randint(8000, 15000)
    return ({"comments": comments, "frames": frames, "marks": marks,
             "frame_lines": len(frames)}, session)


def _po2_by_state(plan: SessionPlan, state: str) -> list[float]:
    return _po2_for_state(plan, state)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="output *.frames.csv path")
    ap.add_argument("--session-out", help="output *.session.csv path")
    ap.add_argument("--frames-per-state", type=int, default=60)
    ap.add_argument("--bit-us", type=float, default=417.0,
                    help="synthetic bit time in µs (417 ≈ 2400 baud)")
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args(argv)

    plan = default_plan(frames_per_state=args.frames_per_state)
    plan.ground.bit_us = args.bit_us
    cap, session = generate(plan, seed=args.seed)
    write_capture_out = None
    from capture_io import write_capture

    write_capture(args.out, cap["comments"], cap["frames"])
    print(f"wrote {args.out}: {len(cap['frames'])} frames, {len(cap['marks'])} marks")
    if args.session_out:
        import csv

        with open(args.session_out, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["mark", "sender", "state", "po2_ata_c1", "po2_ata_c2",
                        "po2_ata_c3", "display_ppo2_c1", "display_ppo2_c2",
                        "display_ppo2_c3", "display_mv1", "display_mv2",
                        "display_mv3", "display_battery", "note"])
            for r in session:
                w.writerow([r.mark, r.sender, r.state, *r.po2_ata,
                            *r.display_ppo2_cell, *r.display_mv,
                            r.display_battery, r.note])
        print(f"wrote {args.session_out}: {len(session)} records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
