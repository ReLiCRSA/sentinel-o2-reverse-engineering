"""quantize — turn raw durations into a candidate bit time (pipeline Stage A).

Approach: for each candidate bit time T, every captured run duration should be an
integer multiple of T (a run is a *merged* chain of equal-level bits, so k > 1 is
normal). A real protocol shows a deep minimum in the mean distance-to-nearest-multiple.
A wrong T cannot align an entire capture at once, which is what makes this a cliff
rather than a fit.

Scoring runs over a duration histogram (value -> count) rather than per-sample:
same answer, two orders of magnitude faster on multi-thousand-frame captures.

Never compare raw durations directly: TSOP-class output jitters by ±1 carrier cycle
(≈26 µs at 38 kHz). Quantize first (docs/PLAN.md §12).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass


@dataclass
class BitTimeCandidate:
    bit_us: float
    mad_us: float          # weighted mean distance from each run to its nearest multiple of T
    mean_k: float          # typical multiple (informative)
    coverage: float        # weighted fraction of runs within 0.25·T of a multiple


def duration_histogram(frames) -> Counter:
    """Absolute durations of all runs in all frames, as a histogram."""
    return Counter(abs(d) for f in frames for d in f.durations)


def abs_durations(frames) -> list[int]:
    return list(duration_histogram(frames).elements())


def scan_histogram(hist: Counter, lo_us: float, hi_us: float,
                   step_us: float) -> list[BitTimeCandidate]:
    out: list[BitTimeCandidate] = []
    if not hist:
        return out
    items = list(hist.items())
    total = sum(hist.values())
    T = lo_us
    while T <= hi_us:
        resid = 0.0
        covered = 0
        k_total = 0
        for d, w in items:
            k = round(d / T)
            dist = abs(d - k * T)
            resid += dist * w
            if k and dist <= 0.25 * T:
                covered += w
            k_total += max(k, 0) * w
        out.append(BitTimeCandidate(
            bit_us=round(T, 3),
            mad_us=resid / total,
            mean_k=k_total / total,
            coverage=covered / total,
        ))
        T += step_us
    out.sort(key=lambda c: c.mad_us)
    return out


def _refine(hist: Counter, t_center: float, lo_us: float, hi_us: float):
    lo = max(lo_us, t_center * 0.98)
    hi = min(hi_us, t_center * 1.02)
    fine = scan_histogram(hist, lo, hi, 0.05)
    return min(fine, key=lambda c: c.mad_us) if fine else None


def estimate_bit_time(frames, lo_us: float = 100.0, hi_us: float = 2500.0) -> dict:
    """Coarse scan + refinement, scored by residual PER BIT TIME (mad / T).

    Raw mean residual always favours small candidates: a finer grid can represent
    every run with a larger k and absorbs more jitter. Divisor aliases (T/2, T/3)
    only ever score *better* on raw mad. Normalising by T removes that bias: the
    true bit time minimises mad/T, and 2T blows up because start-bit lengths no
    longer tile. Ties are broken toward the larger T.
    """
    hist = duration_histogram(frames)
    if not hist:
        return {"best": None, "candidates": [], "baud": 0.0, "n_durations": 0}

    def rel_score(c: BitTimeCandidate) -> float:
        return c.mad_us / c.bit_us

    coarse = scan_histogram(hist, lo_us, hi_us, 2.0)
    coarse.sort(key=rel_score)

    pool: dict[float, BitTimeCandidate] = {c.bit_us: c for c in coarse}
    seeds: list[BitTimeCandidate] = []
    for c in coarse[:60]:
        if not any(abs(c.bit_us - s.bit_us) < s.bit_us * 0.03 for s in seeds):
            seeds.append(c)
        if len(seeds) >= 4:
            break
    for s in seeds:
        r = _refine(hist, s.bit_us, lo_us, hi_us)
        if r is not None:
            pool[r.bit_us] = r

    ranked = sorted(pool.values(), key=lambda c: (rel_score(c), -c.bit_us))
    return {
        "best": ranked[0],
        "candidates": ranked[:10],
        "baud": 1e6 / ranked[0].bit_us if ranked[0].bit_us else 0.0,
        "n_durations": sum(hist.values()),
    }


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
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args(argv)

    cap = read_capture(args.capture)
    est = estimate_bit_time(cap["frames"], lo_us=args.lo_us, hi_us=args.hi_us)
    if not est["best"]:
        print("no durations found")
        return 1
    print(f"durations analysed: {est['n_durations']}")
    print(f"best bit time: {est['best'].bit_us:.2f} us  "
          f"(≈{est['baud']:.0f} baud)  residual {est['best'].mad_us:.1f} us  "
          f"coverage {est['best'].coverage:.3f}")
    print("top candidates:")
    for c in est["candidates"][:args.top]:
        print(f"  T={c.bit_us:8.2f} us  baud≈{1e6 / c.bit_us:7.1f}  "
              f"residual={c.mad_us:6.1f} us  coverage={c.coverage:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
