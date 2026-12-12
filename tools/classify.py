"""classify — encoding family verdict (pipeline Stage B).

Tests the docs/PLAN.md §4 hypothesis (38 kHz-class UART 8N1) directly against raw
durations, with no assumption baked in:

1. For a candidate bit time T, walk each frame's merged runs: a real protocol lets
   you tile the whole capture with bit cells whose *boundaries land on real edges*
   (boundary residual ≈ 0). Run durations longer than T are legitimate merges of
   equal-level bits and are tiled into k bits.
2. A genuine UART then shows a cliff: frame records begin at their first MARK
   (the start bit), so the tiled bit count is a multiple of 10, every group has
   a 0 start bit and a 1 stop bit, and only trailing idle 1-bits need trimming.
   A wrong T or a non-UART protocol cannot fake that across an entire capture.

Also reports NEC-style mark/space and biphase signatures as rival families so a
negative UART result is informative rather than just negative.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from quantize import duration_histogram, estimate_bit_time, scan_histogram


@dataclass
class UartParse:
    ok: bool
    bits: list[int]
    payload_bytes: list[int]
    penalty_us: float
    reason: str = ""


def parse_uart8n1_runs(runs: list[int], bit_us: float,
                       mark_is_zero: bool = True) -> UartParse:
    """Parse one frame record as UART 8N1 bytes.

    Byte-synchronous like a real UART receiver: every byte boundary is a real
    edge (the stop bit and the start bit have opposite levels), and the sampling
    phase RESETS at each start bit. A run therefore never straddles a byte
    boundary, and jitter can accumulate only across one byte (bounded well under
    half a bit).

    Polarity is NOT assumed: `mark_is_zero=True` reads carrier-on as the UART 0
    bits (standard UART through an active-low demodulator output, the harness
    convention); `mark_is_zero=False` reads carrier-on as the 1 bits, the
    convention stated literally by WO2014128231 (*"Logical 1 = infrared diode
    emits light"*). Both start the frame at the first MARK after idle; the
    start/stop structure check flips with the mapping, so the wrong polarity
    fails exactly like a wrong bit time does — that is the cliff too.

    Trailing idle stretched into the final idle-level run is capped to the stop
    bit and discarded. A wrong bit time overshoots the 10-bit grouping or breaks
    the start/stop structure.
    """
    T = bit_us
    payload: list[int] = []
    all_bits: list[int] = []
    penalty = 0.0
    i = 0
    n = len(runs)
    idle_bit = 1 if mark_is_zero else 0

    while i < n:
        if runs[i] < 0:
            break  # idle line: frame has ended (trailing idle or leading gap)
        bits: list[int] = []
        carry = 0.0          # phase error, re-zeroed every byte (resync)
        capped_idle = False
        ok = True
        while len(bits) < 10 and i < n:
            d = runs[i]
            if mark_is_zero:
                bit = 0 if d > 0 else 1
            else:
                bit = 1 if d > 0 else 0
            acc = abs(d) + carry
            k = max(1, int(round(acc / T)))
            if len(bits) + k > 10:
                if bit == idle_bit:
                    k = 10 - len(bits)   # stop bit + trailing idle
                    capped_idle = True
                else:
                    ok = False
                    break
            bits.extend([bit] * k)
            carry = acc - k * T
            penalty += abs(carry)
            i += 1
        if capped_idle:
            # remaining duration of that idle-level run is idle: consume idle runs
            while i < n and runs[i] < 0:
                i += 1
        if not ok or len(bits) != 10:
            return UartParse(False, all_bits + bits, payload, penalty,
                             "byte grouping overshoots 10 bits")
        start_exp, stop_exp = (0, 1) if mark_is_zero else (1, 0)
        if bits[0] != start_exp or bits[9] != stop_exp:
            return UartParse(False, all_bits + bits, payload, penalty,
                             f"start/stop violation (start={bits[0]}, stop={bits[9]})")
        byte = 0
        for b in range(8):
            byte |= bits[1 + b] << b
        payload.append(byte)
        all_bits += bits

    if not payload:
        return UartParse(False, all_bits, [], penalty, "no bytes")
    return UartParse(True, all_bits, payload, penalty, "")


def scan_uart(frames, lo_us: float = 100.0, hi_us: float = 2500.0,
              max_candidates: int = 12) -> list[dict]:
    """Parse every frame at candidate bit times; rank by 8N1 validity.

    Seeds come from estimate_bit_time (alias-resolved) plus the raw coarse top,
    so both the true bit time and its aliases are parse-tested — the aliases are
    exactly what fails the 8N1 structure check, which is the discrimination.
    """
    hist = duration_histogram(frames)
    if not hist:
        return []
    est = estimate_bit_time(frames, lo_us, hi_us)
    coarse = scan_histogram(hist, lo_us, hi_us, 2.0)

    seeds: list[float] = []
    for c in [est["best"]] + coarse:
        if c is None:
            continue
        if not any(abs(c.bit_us - s) < max(c.bit_us, lo_us) * 0.02 for s in seeds):
            seeds.append(c.bit_us)
        if len(seeds) >= max_candidates:
            break

    results: list[dict] = []
    for T in seeds:
        fine = scan_histogram(hist, T * 0.97, T * 1.03, 0.1)
        for fc in fine[:3]:
            for mark_zero in (True, False):
                parses = [parse_uart8n1_runs(f.durations, fc.bit_us, mark_zero)
                          for f in frames]
                ok = [p for p in parses if p.ok]
                results.append({
                    "bit_us": fc.bit_us,
                    "baud": 1e6 / fc.bit_us,
                    "mad_us": fc.mad_us,
                    "polarity": "carrier=0" if mark_zero else "carrier=1",
                    "valid_rate": len(ok) / len(parses),
                    "mean_penalty_us": (sum(p.penalty_us for p in parses)
                                        / len(parses)),
                    "mean_bytes": (sum(len(p.payload_bytes) for p in ok) / len(ok))
                                  if ok else 0,
                    "bytes_hist": _hist(len(p.payload_bytes) for p in ok),
                })
    results.sort(key=lambda r: (-r["valid_rate"], r["mad_us"]))
    return results


def _hist(values) -> dict[int, int]:
    h: dict[int, int] = {}
    for v in values:
        h[v] = h.get(v, 0) + 1
    return h


def family_scores(frames, bit_us: float) -> dict:
    """Rival-encoding signatures at a given bit time."""
    marks = [abs(d) for f in frames for d in f.durations if d > 0]
    spaces = [abs(d) for f in frames for d in f.durations if d < 0]
    if not marks or not spaces:
        return {"error": "missing marks or spaces"}

    def clusters(vals: list[int]) -> list[int]:
        return sorted({round(v / bit_us) for v in vals})

    def spread(vals: list[int]) -> float:
        ks = [round(v / bit_us) for v in vals]
        return statistics.pstdev(ks) if len(ks) > 1 else 0.0

    mk, sk = clusters(marks), clusters(spaces)
    nec_like = (len(mk) == 1 and spread(spaces) > 0.5)
    biphase_hint = (set(mk) | set(sk)) <= {1, 2} and len(set(mk) | set(sk)) == 2
    return {
        "mark_clusters_in_T": mk,
        "space_clusters_in_T": sk,
        "mark_spread": spread(marks),
        "space_spread": spread(spaces),
        "nec_like": nec_like,
        "biphase_hint": biphase_hint,
    }


def classify_capture(cap: dict) -> dict:
    """Full Stage-B verdict for a capture dict from capture_io.read_capture."""
    frames = cap["frames"]
    est = estimate_bit_time(frames)
    if not est["best"]:
        return {"verdict": "no data", "est": est, "uart": [], "families": {}}
    T = est["best"].bit_us
    uart = scan_uart(frames)
    fam = family_scores(frames, T)
    top = uart[0] if uart else None
    if top and top["valid_rate"] >= 0.9 and top["mad_us"] < 0.1 * T:
        verdict = (f"UART 8N1 hypothesis HOLDS: T={T:.1f} us "
                   f"(≈{top['baud']:.0f} baud), {top['valid_rate'] * 100:.0f} % of "
                   f"frames parse as 8N1, polarity {top['polarity']}")
    elif top and top["valid_rate"] >= 0.5:
        verdict = (f"UART 8N1 partial: T={T:.1f} us, only "
                   f"{top['valid_rate'] * 100:.0f} % parse — suspect truncation "
                   "or a non-standard frame (check integrity warnings first)")
    else:
        if fam.get("nec_like"):
            verdict = "mark/space pulse-distance (NEC-like) looks more plausible than UART"
        elif fam.get("biphase_hint"):
            verdict = "biphase (RC5/Manchester-like) hint; UART-8N1 not supported"
        else:
            verdict = "no encoding family fits cleanly — rule out AGC dropout (docs/PLAN.md §6) before inventing protocols"
    return {"verdict": verdict, "est": est, "uart": uart[:5], "families": fam}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    from capture_io import read_capture

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", help="path to a *.frames.csv capture")
    ap.add_argument("--lo-us", type=float, default=100.0)
    ap.add_argument("--hi-us", type=float, default=2500.0)
    ap.add_argument("--show-bytes", type=int, default=5,
                    help="print N sample decoded frames")
    args = ap.parse_args(argv)

    cap = read_capture(args.capture)
    res = classify_capture(cap)
    print("verdict:", res["verdict"])
    est = res["est"]
    if est.get("best"):
        b = est["best"]
        print(f"bit time: {b.bit_us:.2f} us (≈{est['baud']:.0f} baud), "
              f"residual {b.mad_us:.1f} us, coverage {b.coverage:.3f}")
    fam = res["families"]
    if fam:
        print(f"duration clusters (in T): marks {fam.get('mark_clusters_in_T')}, "
              f"spaces {fam.get('space_clusters_in_T')}")
        print(f"NEC-like: {fam.get('nec_like')}   biphase hint: {fam.get('biphase_hint')}")
    for r in res["uart"]:
        print(f"  T={r['bit_us']:8.2f} baud≈{r['baud']:7.1f} "
              f"valid={r['valid_rate'] * 100:5.1f}% mad={r['mad_us']:5.1f}us "
              f"bytes/frame={r['mean_bytes']:.1f} hist={r['bytes_hist']}")

    if args.show_bytes and res["uart"]:
        T = res["uart"][0]["bit_us"]
        shown = 0
        for f in cap["frames"]:
            p = parse_uart8n1_runs(f.durations, T)
            if p.ok:
                print("  frame", f.seq, ":",
                      " ".join(f"{b:02X}" for b in p.payload_bytes))
                shown += 1
                if shown >= args.show_bytes:
                    break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
