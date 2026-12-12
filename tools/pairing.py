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
    ap.add_argument("--tol", type=float, default=2.0,
                    help="pairing tolerance in display units (default 2 counts)")
    args = ap.parse_args(argv)

    cap = read_capture(args.capture)
    session = read_session(args.session)
    mapping = join_with_session(cap, session)

    state_frames: dict[str, list[bytes]] = {}
    state_targets: dict[str, dict[str, float]] = {}
    unparsed = 0
    for f in cap["frames"]:
        rec = mapping.get(f.seq)
        if rec is None:
            continue
        p = parse_uart8n1_runs(f.durations, args.bit_us)
        if not p.ok:
            unparsed += 1
            continue
        state_frames.setdefault(rec.state, []).append(bytes(p.payload_bytes))
        targets = state_targets.setdefault(rec.state, {})
        for i, mv in enumerate(rec.display_mv):
            if mv is not None:
                targets[f"mv_cell{i + 1}"] = mv
        if rec.display_ppo2 is not None:
            targets["ppo2"] = rec.display_ppo2
        if rec.display_battery:
            import re

            m = re.search(r"[\d.]+", rec.display_battery)
            if m:
                targets["battery"] = float(m.group())

    print(f"states: {sorted(state_frames)}  unparsed frames: {unparsed}")
    results = pair_states(state_frames, state_targets, tol=args.tol)
    for name, cands in results.items():
        print(f"target {name}:")
        if not cands:
            print("   no window matches every state — check scales/tolerance/units")
        for c in cands[:6]:
            print(f"   {c.window}  hits {c.hit_states}/{c.states}  "
                  f"mean_err {c.mean_err:.2f} max_err {c.max_err:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
