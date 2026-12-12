"""physics — differential acceptance tests (pipeline Stage E).

The four tests from docs/PLAN.md §8 Stage E, run on paired payload fields across the
three gas states that are actually available (air / one cell spiked with 100 % O2 /
all cells at 40 %). Differences cancel offset, gain, scaling and units, so these
tests validate the *decode model* without knowing any of those.

Anchors (exact, from the gas):
    Δ(air → 40 %)              = 0.191 ATA   (global, all cells)
    Δ(air → spiked cell)      = 0.791 ATA   (one cell)
    implied ratio Δ_spike/Δ_global = 0.791/0.191 = 4.1414
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

AIR_ATA = 0.209
P40_ATA = 0.400
SPIKE_ATA = 1.000

DELTA_GLOBAL = P40_ATA - AIR_ATA          # 0.191
DELTA_SPIKE = SPIKE_ATA - AIR_ATA         # 0.791
RATIO_SPIKE_GLOBAL = DELTA_SPIKE / DELTA_GLOBAL  # 4.1414


@dataclass
class CellState:
    air: float
    spike: float
    p40: float


@dataclass
class TestResult:
    name: str
    passed: bool
    detail: str


@dataclass
class PhysicsReport:
    results: list[TestResult] = field(default_factory=list)
    gains_spike: list[float] = field(default_factory=list)
    gains_global: list[float] = field(default_factory=list)
    offsets: list[float] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(r.passed for r in self.results)

    def summary(self) -> str:
        out = []
        for r in self.results:
            out.append(f"[{'PASS' if r.passed else 'FAIL'}] {r.name}: {r.detail}")
        return "\n".join(out)


def _med(vals: list[float]) -> float:
    return median(vals)


def run_tests(cells: list[CellState],
              spiked_index: int = 0,
              rel_gain_tol: float = 0.02,
              ratio_tol: float = 0.03,
              predict_tol: float = 3.0,
              zero_tol: float = 1.0,
              flat_tol: float = 3.0) -> PhysicsReport:
    """Run the acceptance tests.

    cells: one CellState per cell, values are the paired payload field medians
    (any consistent unit — payload counts or displayed mV).
    spiked_index: which cell was spiked in the 'spike' state (0-based).

    Spiked cell: T1–T4. Every other cell: T5 — it must have stayed FLAT while
    another cell was spiked. That is the experiment's own cleanliness criterion:
    if a non-spiked field moved, the control loop responded and the capture is
    contaminated.
    """
    rep = PhysicsReport()
    gains_spike: list[float | None] = []
    gains_global: list[float] = []
    offsets: list[float] = []

    for i, c in enumerate(cells):
        d_spike = c.spike - c.air
        d_global = c.p40 - c.air
        g_spike = d_spike / DELTA_SPIKE
        g_global = d_global / DELTA_GLOBAL
        gains_spike.append(g_spike if i == spiked_index else None)
        gains_global.append(g_global)

        if i != spiked_index:
            flat = abs(c.spike - c.air)
            rep.results.append(TestResult(
                f"cell{i + 1} T5 flat during foreign spike",
                flat <= flat_tol,
                f"air={c.air:.1f} spike-state={c.spike:.1f} |Δ|={flat:.2f} "
                f"(tol {flat_tol}) — nonzero means the control loop responded"))
            offsets.append(float("nan"))
            continue

        # Test 1: two unrelated experiments agree on the scale factor
        rel = abs(g_spike - g_global) / max(abs(g_global), 1e-9)
        rep.results.append(TestResult(
            f"cell{i + 1} T1 g_spike≈g_global",
            rel <= rel_gain_tol,
            f"g_spike={g_spike:.2f} g_global={g_global:.2f} rel_diff={rel * 100:.2f} % "
            f"(tol {rel_gain_tol * 100:.1f} %)"))

        # Test 2: ratio of differentials is exact physics, unit-free
        ratio = d_spike / d_global if d_global else float("nan")
        rel_r = abs(ratio - RATIO_SPIKE_GLOBAL) / RATIO_SPIKE_GLOBAL
        rep.results.append(TestResult(
            f"cell{i + 1} T2 Δspike/Δglobal≈4.141",
            rel_r <= ratio_tol,
            f"ratio={ratio:.4f} expected={RATIO_SPIKE_GLOBAL:.4f} "
            f"rel_diff={rel_r * 100:.2f} %"))

        # Test 3: predict the 40 % value from the spike differential
        pred = c.air + d_spike * (DELTA_GLOBAL / DELTA_SPIKE)
        err = abs(pred - c.p40)
        rep.results.append(TestResult(
            f"cell{i + 1} T3 predict v@40 from spike",
            err <= predict_tol,
            f"predicted={pred:.2f} measured={c.p40:.2f} err={err:.2f} "
            f"(tol {predict_tol})"))

        # Test 4: extrapolate to zero — galvanic cells have absolute zero
        v0 = c.air - g_spike * AIR_ATA
        rep.results.append(TestResult(
            f"cell{i + 1} T4 zero extrapolation",
            abs(v0) <= zero_tol,
            f"v0={v0:+.2f} counts (tol ±{zero_tol}) — a nonzero v0 means a real "
            "offset b in the payload, which is a finding, not a failure of physics "
            "only if T1–T3 also pass"))
        offsets.append(v0)

    rep.gains_spike = gains_spike
    rep.gains_global = gains_global
    rep.offsets = offsets
    return rep


def calibration_coefficients(cells: list[CellState]) -> list[float]:
    """k_i = 0.209 ATA / air field value → ppO2 = k_i × field (docs/PLAN.md §9)."""
    return [AIR_ATA / c.air for c in cells]


def validate_display_mv(mv_air: list[float], mv_p40: list[float],
                        mv_spike: list[float], per_cell: bool = True,
                        tol: float = 0.02) -> list[TestResult]:
    """Check the receiver's own 'mV' display against the Aii spec and physics.

    If these ratios fail, the displayed 'mV' is derived, not raw — that must be known
    before building the calibration model on it.
    """
    out: list[TestResult] = []
    for i in range(len(mv_air)):
        a, b, s = mv_air[i], mv_p40[i], mv_spike[i]
        r1 = b / a
        r2 = s / a
        out.append(TestResult(
            f"mv cell{i + 1} air level",
            9.0 <= a <= 14.0,
            f"air mV={a:.1f} (Aii PSR-11-39-JD spec: 9–14 mV in air)"))
        out.append(TestResult(
            f"mv cell{i + 1} ratio 40 %/air",
            abs(r1 - P40_ATA / AIR_ATA) / (P40_ATA / AIR_ATA) <= tol,
            f"ratio={r1:.3f} expected={P40_ATA / AIR_ATA:.3f}"))
        out.append(TestResult(
            f"mv cell{i + 1} ratio spike/air",
            abs(r2 - SPIKE_ATA / AIR_ATA) / (SPIKE_ATA / AIR_ATA) <= tol,
            f"ratio={r2:.3f} expected={SPIKE_ATA / AIR_ATA:.3f}"))
    return out


def predicted_after_miscalibration(p_cal: float) -> float:
    """Receiver-side model check: calibrate at PO2 p_cal, read in air.

    Pure multiplicative gain predicts 0.209² / p_cal  (docs/PLAN.md §9).
    """
    return AIR_ATA * AIR_ATA / p_cal


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--values", nargs=9, type=float,
                    metavar=("A1", "S1", "P1", "A2", "S2", "P2", "A3", "S3", "P3"),
                    help="9 numbers: per cell (air, spike, p40) field medians")
    ap.add_argument("--spike-cell", type=int, default=0,
                    help="which cell (1-based) was spiked in the spike state")
    ap.add_argument("--zero-tol", type=float, default=1.0)
    args = ap.parse_args(argv)

    if not args.values:
        print("example: --values 100 580 192 104 600 199 107 617 205 --spike-cell 1")
        print("  (three cells × (air, spike, p40) medians of the paired payload field)")
        return 1
    v = args.values
    cells = [CellState(air=v[i * 3], spike=v[i * 3 + 1], p40=v[i * 3 + 2])
             for i in range(3)]
    rep = run_tests(cells, spiked_index=args.spike_cell - 1, zero_tol=args.zero_tol)
    print(rep.summary())
    k = calibration_coefficients(cells)
    print("calibration coefficients (ppO2 ata per payload count): " +
          ", ".join(f"{ki:.6f}" for ki in k))
    print(f"miscalibration predictions: cal@0.40 -> air reads "
          f"{predicted_after_miscalibration(0.4):.2f}; "
          f"cal@1.00 -> air reads {predicted_after_miscalibration(1.0):.2f}")
    return 0 if rep.all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
