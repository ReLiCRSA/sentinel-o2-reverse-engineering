"""pairing — payload field ↔ displayed value pairing (pipeline Stage D).

The original receiver displays per-cell mV and per-cell ppO2 (1 decimal, ata).
Because the link is simplex and calibration never touches the sender, a payload
field that equals a displayed value (at the right scale) does so *permanently*.
Decoding is therefore a search with known targets, not inference.

For every byte window (8/16 bit, both endiannesses, every offset) and every scale
(1e-4 … 1e4), the candidate must hit the displayed value in *every*
labelled gas state. Three or more independent states make a coincidental match
essentially impossible — that is the point of the differential design.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median


@dataclass(frozen=True)
class Window:
    offset: int
    width: int          # 8 or 16 bits
    endian: str         # 'big' | 'little'
    scale: float        # displayed_value = payload_value * scale

    def __str__(self) -> str:
        return f"@{self.offset} {self.width}b {self.endian} ×{self.scale:g}"


@dataclass
class PairCandidate:
    window: Window
    state_values: dict[str, float] = field(default_factory=dict)   # state -> median payload value
    state_targets: dict[str, float] = field(default_factory=dict)  # state -> displayed value
    hit_states: int = 0
    states: int = 0
    mean_err: float = 0.0
    max_err: float = 0.0

    @property
    def hit_ratio(self) -> float:
        return self.hit_states / self.states if self.states else 0.0


def window_value(data: bytes, w: Window) -> int | None:
    if w.width == 8:
        if w.offset + 1 > len(data):
            return None
        return data[w.offset]
    if w.offset + 2 > len(data):
        return None
    if w.endian == "big":
        return (data[w.offset] << 8) | data[w.offset + 1]
    return (data[w.offset + 1] << 8) | data[w.offset]


def all_windows(frame_len: int, scales: list[float]) -> list[Window]:
    out: list[Window] = []
    for off in range(frame_len):
        for width in (8, 16):
            if off + width // 8 > frame_len:
                continue
            for endian in ("big", "little") if width == 16 else ("big",):
                for scale in scales:
                    out.append(Window(off, width, endian, scale))
    return out


def pair_states(state_frames: dict[str, list[bytes]],
                state_targets: dict[str, dict[str, float]],
                scales: list[float] | None = None,
                tol: float = 2.0,
                min_hit_ratio: float = 1.0) -> dict[str, list[PairCandidate]]:
    """Search payload windows against displayed values across labelled states.

    state_frames : state -> decoded frame byte lists
    state_targets: state -> {target name -> displayed value}   (raw display units)
    Scale semantics: displayed_value = payload_value × scale. A payload holding mV×10
    pairs with a mV display at scale 0.1 and with a per-cell ppO2 (ata) display at
    scale ≈ 2e-4; scales span 1e-4 … 1e4 (1-2-5 per decade) so any sane fixed-point
    encoding is covered.

    Returns {target name -> candidates ranked by hit ratio then mean error}.
    A candidate is reported only when it hits ≥ min_hit_ratio of the states.
    """
    scales = scales or [s for decade in (-4, -3, -2, -1, 0, 1, 2, 3, 4)
                        for s in (10.0 ** decade, 2.0 * 10.0 ** decade,
                                  5.0 * 10.0 ** decade)]
    names = sorted({n for d in state_targets.values() for n in d})
    frame_lens = {len(b) for frames in state_frames.values() for b in frames}
    if not frame_lens:
        return {n: [] for n in names}
    if len(frame_lens) > 1:
        raise ValueError(f"frames are not fixed length: {sorted(frame_lens)} — "
                         "fix framing (Stage C) before pairing")
    frame_len = max(frame_lens)
    windows = all_windows(frame_len, scales)

    # per (window, state): median payload value over that state's frames
    medians: dict[tuple, dict[str, float]] = {}
    for w in windows:
        per_state: dict[str, float] = {}
        for state, frames in state_frames.items():
            vals = [v for b in frames if (v := window_value(b, w)) is not None]
            if vals:
                per_state[state] = median(vals)
        medians[w] = per_state

    results: dict[str, list[PairCandidate]] = {}
    for name in names:
        targets = {s: t[name] for s, t in state_targets.items() if name in t}
        cands: list[PairCandidate] = []
        for w in windows:
            mvals = medians[w]
            if not all(s in mvals for s in targets):
                continue
            cand = PairCandidate(window=w, states=len(targets))
            errs: list[float] = []
            for s, target in targets.items():
                v = mvals[s] * w.scale
                cand.state_values[s] = mvals[s]
                cand.state_targets[s] = target
                err = abs(v - target)
                errs.append(err)
                if err <= tol:
                    cand.hit_states += 1
            cand.mean_err = sum(errs) / len(errs)
            cand.max_err = max(errs)
            if cand.hit_ratio >= min_hit_ratio:
                cands.append(cand)
        cands.sort(key=lambda c: (-c.hit_ratio, c.mean_err))
        results[name] = cands
    return results


# ---------------------------------------------------------------------------
# differential consistency (links pairing to Stage E physics)
# ---------------------------------------------------------------------------

def differential_ratio_ok(state_values: dict[str, float], state_po2: dict[str, float],
                          s1: str, s2: str, tol: float = 0.05) -> dict:
    """Check Δ(payload) between two states against the known Δ(PO2) ratio.

    Ratio of differences cancels offset, gain and units entirely.
    """
    dv = state_values[s1] - state_values[s2]
    dp = state_po2[s1] - state_po2[s2]
    ok = abs(dv) > 0 and abs(dp) > 0
    return {
        "delta_payload": dv,
        "delta_po2": dp,
        "counts_per_ata": (dv / dp) if ok else None,
        "meaningful": ok,
        "note": "pair Δ values against a second differential for the acceptance test (physics.py)",
        "tol_note": tol,
    }


# ---------------------------------------------------------------------------
# sender grouping (two senders in one MARK block — docs/CAPTURE_FORMAT.md)
# ---------------------------------------------------------------------------

def group_frames_by_sender(state_frames: dict[str, list[bytes]],
                           senders: list[str],
                           state_targets: dict[str, dict[str, float]],
                           id_offsets: list[int] | None = None,
                           ignore_offsets: set[int] | None = None,
                           tol: float = 2.0) -> dict[str, dict[str, list[bytes]]]:
    """Split each state's frames into per-sender groups and name them.

    A MARK block carries the broadcasts of several senders (primary + backup). The
    join (capture_io.join_with_session) knows which *rows* exist per block but not
    which frame is whose — the sender dimension is recovered here:

    1. cluster frames by the bytes at ``id_offsets`` (sender-ID offsets discovered by
       framing.find_sender_id); with no IDs known, cluster by the whole frame minus
       ``ignore_offsets`` (counter/CRC positions) and keep clusters that recur in
       at least two states;
    2. score every cluster against every sender's target namespace (target names are
       prefixed ``"<sender>:mv_cell1"`` etc.): the score is the *aggregate mean error*
       of the perfectly-hitting windows for that sender's own display rows — a wrong
       cluster either finds no perfect window (penalty) or hits at visibly larger
       error. Counting hits alone ties when display values are close (measured on
       the synthetic harness), so errors decide;
    3. assign greedily, lowest score first, one cluster per sender.

    Senders whose rows are identical in every state (e.g. two senders with equal
    batteries *and* equal cell readings) cannot be told apart by values — that is a
    known limit, not a tool failure: they will share a cluster or go unassigned.

    Returns {sender -> {state -> [frames]}}; unassigned senders are absent.
    """
    if id_offsets:
        keyf = lambda b: tuple(b[o] for o in id_offsets if o < len(b))
    else:
        ig = ignore_offsets or set()
        keyf = lambda b: tuple(byte for i, byte in enumerate(b) if i not in ig)

    # candidate clusters, keyed per state; drop unstable clusters (singletons)
    clusters: dict[tuple, dict[str, list[bytes]]] = {}
    for state, frames in state_frames.items():
        for b in frames:
            g = clusters.setdefault(keyf(b), {})
            g.setdefault(state, []).append(b)
    candidates = [g for g in clusters.values()
                  if sum(1 for s in state_frames if s in g) >= 2]

    NO_MATCH_PENALTY = 1000.0
    scored: list[tuple[float, int, dict[str, list[bytes]]]] = []
    for si, sender in enumerate(senders):
        own_targets = {st: {k: v for k, v in tg.items()
                            if k.startswith(f"{sender}:") or ":" not in k}
                       for st, tg in state_targets.items()}
        for gi, group in enumerate(candidates):
            res = pair_states(group, own_targets, tol=tol)
            total, names = 0.0, 0
            for name, lst in res.items():
                perfect = [c for c in lst if c.hit_ratio == 1.0]
                if perfect:
                    total += min(c.mean_err for c in perfect)
                else:
                    total += NO_MATCH_PENALTY
                names += 1
            scored.append((total / max(1, names), si, group))
    scored.sort(key=lambda x: (x[0], x[1], id(x[2])))

    out: dict[str, dict[str, list[bytes]]] = {}
    claimed: set[int] = set()
    for score, si, group in scored:
        sender = senders[si]
        gi = candidates.index(group)
        if sender in out or gi in claimed or score >= NO_MATCH_PENALTY:
            continue
        out[sender] = group
        claimed.add(gi)
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    from capture_io import join_with_session, read_capture, read_session
    from classify import parse_uart8n1_runs

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", help="*.frames.csv (labelled blocks, MARK-stamped)")
    ap.add_argument("session", help="*.session.csv with the displayed readings")
    ap.add_argument("--bit-us", type=float, required=True)
    ap.add_argument("--sender-id-offset", type=int, default=None,
                    help="payload offset of the sender-ID byte (from framing); "
                         "required when a MARK block carries two or more senders")
    ap.add_argument("--tol", type=float, default=2.0,
                    help="pairing tolerance in display units (default 2 counts)")
    args = ap.parse_args(argv)

    cap = read_capture(args.capture)
    session = read_session(args.session)
    mapping = join_with_session(cap, session)

    state_frames: dict[str, list[bytes]] = {}
    state_targets: dict[str, dict[str, float]] = {}
    sender_rows: dict[str, None] = {}
    unparsed = 0
    for f in cap["frames"]:
        recs = mapping.get(f.seq)
        if not recs:
            continue
        p = parse_uart8n1_runs(f.durations, args.bit_us)
        if not p.ok:
            unparsed += 1
            continue
        state = recs[0].state
        state_frames.setdefault(state, []).append(bytes(p.payload_bytes))
        targets = state_targets.setdefault(state, {})
        for rec in recs:
            sender_rows.setdefault(rec.sender, None)
            for i, mv in enumerate(rec.display_mv):
                if mv is not None:
                    targets[f"{rec.sender}:mv_cell{i + 1}"] = mv
            if rec.display_ppo2 is not None:
                targets[f"{rec.sender}:ppo2"] = rec.display_ppo2
            for i, pp in enumerate(rec.display_ppo2_cell):
                if pp is not None:
                    targets[f"{rec.sender}:ppo2_cell{i + 1}"] = pp
            if rec.display_battery:
                import re

                m = re.search(r"[\d.]+", rec.display_battery)
                if m:
                    targets[f"{rec.sender}:battery"] = float(m.group())

    senders = sorted(sender_rows)
    print(f"states: {sorted(state_frames)}  senders: {senders}  "
          f"unparsed frames: {unparsed}")
    if args.sender_id_offset is not None:
        groups = group_frames_by_sender(state_frames, senders, state_targets,
                                        id_offsets=[args.sender_id_offset],
                                        tol=args.tol)
    elif len(senders) <= 1:
        groups = {senders[0] if senders else "": state_frames}
    else:
        groups = group_frames_by_sender(state_frames, senders, state_targets,
                                        tol=args.tol)
    unassigned = [s for s in senders if s not in groups]
    if unassigned:
        print(f"WARNING senders without a matching frame cluster: {unassigned} "
              "(identical values across all states, or sender IDs not found — "
              "run framing.find_sender_id and pass --sender-id-offset)")
    results_all: dict[str, list[PairCandidate]] = {}
    for sender, frames in groups.items():
        results_all.update(pair_states(frames, state_targets, tol=args.tol))
    for name, cands in results_all.items():
        print(f"target {name}:")
        if not cands:
            print("   no window matches every state — check scales/tolerance/units")
        for c in cands[:6]:
            print(f"   {c.window}  hits {c.hit_states}/{c.states}  "
                  f"mean_err {c.mean_err:.2f} max_err {c.max_err:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
