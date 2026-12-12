"""selftest — run the whole analysis pipeline against synthetic ground truth.

AGENTS.md rule 5: this must pass before committing any change to tools/.

It proves the TOOLS work (Stage A→E recover known answers, and integrity checks
catch injected corruption). It proves nothing about the real Sentinel — the synthetic
protocol is a harness, and the UART-8N1 shape it embeds is the hypothesis under test,
not an established fact.
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from capture_io import Frame, join_with_session, read_capture, validate
from classify import classify_capture, parse_uart8n1_runs
from framing import (checksum_search, classify_fields, crc8, crc16,
                     find_sender_id, frame_length_report)
from pairing import pair_states, window_value
from physics import CellState, run_tests, validate_display_mv, predicted_after_miscalibration
from quantize import estimate_bit_time
import synth

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def stage1_integrity(plan) -> dict:
    print("stage 1: capture integrity")
    cap, session = synth.generate(plan, seed=1234)
    problems = validate(cap["frames"])
    check("clean synthetic capture validates", not problems,
          problems[0] if problems else "")
    check("frame count", len(cap["frames"]) == 3 * plan.ground.frames_per_state,
          f"{len(cap['frames'])} frames")

    # injected corruption must be caught: wall time ≠ summed durations (AGC dropout)
    corrupted = [Frame(seq=f.seq, t0_us=f.t0_us, t1_us=f.t1_us + 500,
                       durations=list(f.durations)) for f in cap["frames"]]
    problems2 = validate(corrupted)
    check("dropped-time corruption detected",
          any("dropped time" in p for p in problems2),
          problems2[0] if problems2 else "not detected!")

    # sign-alteration corruption must be caught
    broken = [Frame(seq=f.seq, t0_us=f.t0_us, t1_us=f.t1_us,
                    durations=list(f.durations)) for f in cap["frames"]]
    idx = next(i for i, d in enumerate(broken[0].durations) if d < 0)
    broken[0].durations[idx] = abs(broken[0].durations[idx])  # two MARKs in a row
    problems3 = validate(broken)
    check("sign-alternation violation detected",
          any("sign does not alternate" in p for p in problems3))
    return cap, session


def stage2_quantize(cap, expected_t: float):
    print("stage 2: quantization (Stage A)")
    est = estimate_bit_time(cap["frames"])
    t = est["best"].bit_us
    check("bit time recovered within 2 %", abs(t - expected_t) <= 0.02 * expected_t,
          f"recovered {t:.1f} us, truth {expected_t:.1f} us "
          f"(≈{est['baud']:.0f} baud)")
    return t


def stage3_classify(cap, expected_t: float) -> float:
    print("stage 3: encoding family (Stage B)")
    res = classify_capture(cap)
    check("UART-8N1 hypothesis detected", "HOLDS" in res["verdict"], res["verdict"])
    top = res["uart"][0]
    check("parse validity ≥ 99 %", top["valid_rate"] >= 0.99,
          f"valid {top['valid_rate'] * 100:.1f} % at T={top['bit_us']:.1f}")
    check("polarity reported", top["polarity"] == "carrier=0", top["polarity"])

    # Polarity is NOT decodable from structure alone: light/dark complementation
    # maps a UART waveform to another structurally valid UART (start/stop swap
    # consistently), only the payload semantics change. WO2014128231 states
    # "Logical 1 = diode emits light" — opposite to the harness convention — so
    # the pipeline must carry both candidates and let CRC/pairing (M3/M4) decide.
    T = round(expected_t)
    orig_payloads = [parse_uart8n1_runs(f.durations, expected_t).payload_bytes
                     for f in cap["frames"]]
    inv_frames = []
    for f, pl in zip(cap["frames"], orig_payloads):
        bits: list[int] = []
        for byte in pl:                      # same payload, inverted signalling
            bits.append(1)                   # start = light
            bits.extend((byte >> b) & 1 for b in range(8))
            bits.append(0)                   # stop = dark
        runs: list[int] = []
        for b in bits:
            d = T if b else -T
            if runs and runs[-1] * d > 0:
                runs[-1] += d
            else:
                runs.append(d)
        inv_frames.append(Frame(seq=f.seq, t0_us=f.t0_us,
                                t1_us=f.t0_us + sum(abs(r) for r in runs),
                                durations=runs))
    ok1 = [parse_uart8n1_runs(f.durations, expected_t, False) for f in inv_frames]
    check("complement-polarity capture recovers payloads as carrier=1",
          all(p.ok for p in ok1) and [p.payload_bytes for p in ok1] == orig_payloads,
          f"{sum(1 for p in ok1 if p.ok)}/{len(ok1)} parse")
    ok0 = [parse_uart8n1_runs(f.durations, expected_t, True) for f in inv_frames]
    check("polarity ambiguity confirmed (structure fits both, bytes differ)",
          all(p.ok for p in ok0) and [p.payload_bytes for p in ok0] != orig_payloads,
          "decided by CRC/pairing, not by classify")
    return top["bit_us"]


def stage4_framing(cap, bit_us: float, plan):
    print("stage 4: framing + checksum (Stage C)")
    byte_lists: list[bytes] = []
    for f in cap["frames"]:
        p = parse_uart8n1_runs(f.durations, bit_us)
        if p.ok:
            byte_lists.append(bytes(p.payload_bytes))
    rep = frame_length_report(byte_lists)
    check("fixed frame length 11", rep["fixed"] and rep["length"] == 11,
          f"hist {rep['hist']}")

    # static block: air frames only — frozen-state rule must flag the seq counter
    air_n = plan.ground.frames_per_state
    air_frames = byte_lists[:air_n]
    fields = classify_fields(air_frames)
    counter_offsets = [c["offset"] for c in fields
                       if c["kind"] in ("counter", "counter_increment")]
    check("sequence counter found at offset 9", counter_offsets == [9],
          f"counters at {counter_offsets}")
    check("cell fields seen as varying (ADC noise)",
          sum(1 for c in fields if c["kind"] == "varying") >= 3,
          str([c["offset"] for c in fields if c["kind"] == "varying"]))

    ms = checksum_search(byte_lists)
    good = [m for m in ms if m.kind == "crc8" and m.poly == 0x07 and m.payload_end == 10
            and m.perfect]
    check("CRC-8 0x07 found, matches every frame", bool(good),
          f"{len(ms)} matches: {[(m.kind, hex(m.poly), m.payload_end) for m in ms]}")

    # primitives
    check("crc8 primitive", crc8(b"123456789", 0x07, 0x00) == 0xF4,
          hex(crc8(b"123456789", 0x07, 0x00)))
    check("crc16 0x8005/init0 primitive", crc16(b"123456789", 0x8005, 0x0000) == 0xFEE8,
          f"{crc16(b'123456789', 0x8005, 0x0000):#06x} (CRC-16/UMZ check value)")

    # sender-ID discovery on a two-group toy
    ids = find_sender_id({"primary": [bytes([0xA5, 1, 2]), bytes([0xA5, 3, 4])],
                          "backup": [bytes([0x5A, 1, 2]), bytes([0x5A, 3, 4])]})
    check("sender id field found at offset 0", ids == [0], str(ids))


def stage5_pairing(cap, session, bit_us: float, plan):
    print("stage 5: pairing against displayed values (Stage D)")
    mapping = join_with_session(cap, session)
    state_frames: dict[str, list[bytes]] = {}
    state_targets: dict[str, dict[str, float]] = {}
    for f in cap["frames"]:
        rec = mapping.get(f.seq)
        if rec is None:
            continue
        p = parse_uart8n1_runs(f.durations, bit_us)
        if not p.ok:
            continue
        state_frames.setdefault(rec.state, []).append(bytes(p.payload_bytes))
        targets = state_targets.setdefault(rec.state, {})
        for i, mv in enumerate(rec.display_mv):
            if mv is not None:
                targets[f"mv_cell{i + 1}"] = mv
        if rec.display_battery:
            import re

            m = re.search(r"[\d.]+", rec.display_battery)
            if m:
                targets["battery"] = float(m.group())
        for i, pp in enumerate(rec.display_ppo2_cell):
            if pp is not None:
                targets[f"ppo2_cell{i + 1}"] = pp

    check("all three states have frames",
          sorted(state_frames) == sorted(plan.ground.states),
          str(sorted(state_frames)))

    results = pair_states(state_frames, state_targets, tol=0.5)
    expected = {"mv_cell1": (1, 16, "big", 0.1),
                "mv_cell2": (3, 16, "big", 0.1),
                "mv_cell3": (5, 16, "big", 0.1)}
    batt_hits = [c for c in results.get("battery", [])
                 if c.window.offset == 7 and c.window.width == 8 and c.window.scale == 0.1
                 and c.hit_ratio == 1.0]
    check("battery field paired (@7 8b ×0.1)", bool(batt_hits),
          f"top: {[str(c.window) for c in results.get('battery', [])[:3]]}")

    # per-cell ppO2 display (1 decimal) — a weaker target than mV, but the same
    # window must be found; tol covers the 0.05 rounding of the display
    pp_targets = {s: {k: v for k, v in tg.items() if k.startswith("ppo2_")}
                  for s, tg in state_targets.items()}
    pp_results = pair_states(state_frames, pp_targets, tol=0.06)
    for i, exp_off in enumerate((1, 3, 5)):
        hits = [c for c in pp_results.get(f"ppo2_cell{i + 1}", [])
                if c.window.offset == exp_off and c.window.width == 16
                and c.window.endian == "big" and c.hit_ratio == 1.0]
        check(f"ppo2_cell{i + 1} pairs through the same 16-bit window @{exp_off}",
              bool(hits),
              f"top: {[str(c.window) for c in pp_results.get(f'ppo2_cell{i + 1}', [])[:3]]}")

    medians: dict[str, dict[str, float]] = {}
    for name, exp in expected.items():
        cands = results.get(name, [])
        hit = any(c.window.offset == exp[0] and c.window.width == exp[1]
                  and c.window.endian == exp[2] and c.window.scale == exp[3]
                  and c.hit_ratio == 1.0 for c in cands)
        check(f"{name} paired to @{exp[0]} 16b big (mV×10 encoding, scale ×0.1)", hit,
              f"top: {[str(c.window) for c in cands[:3]]}")
        for c in cands:
            if (c.window.offset, c.window.width, c.window.endian, c.window.scale) == exp:
                medians[name] = c.state_values
    return medians


def stage6_physics(medians, plan):
    print("stage 6: differential physics (Stage E)")
    order = ["air", "air_spike_c1", "p40"]
    cells = []
    for i in range(1, 4):
        m = medians.get(f"mv_cell{i}", {})
        cells.append(CellState(air=m.get("air", 0), spike=m.get("air_spike_c1", 0),
                               p40=m.get("p40", 0)))
    rep = run_tests(cells, spiked_index=plan.spike_socket,
                    rel_gain_tol=0.02, ratio_tol=0.03,
                    predict_tol=3.0, zero_tol=1.0)
    check("all physics tests pass on all cells (T1-T4 spiked, T5 flat)",
          rep.all_passed,
          "" if rep.all_passed else "\n".join(r.detail for r in rep.results if not r.passed))
    truth = plan.ground.cell_gains[plan.spike_socket]
    recovered = rep.gains_spike[plan.spike_socket]
    err = abs(recovered - truth) / truth
    check("spiked-cell gain recovered within 1 % of ground truth", err <= 0.01,
          f"recovered {recovered:.2f}, truth {truth:.2f}, error {err * 100:.2f} %")

    # display-mV validation against the Aii spec
    plan_mv = plan.ground.cell_gains
    mv_air = [g * synth.AIR_ATA / 10 for g in plan_mv]
    mv_p40 = [g * synth.P40_ATA / 10 for g in plan_mv]
    mv_spike = [g * synth.SPIKE_ATA / 10 for g in plan_mv]
    dres = validate_display_mv(mv_air, mv_p40, mv_spike)
    check("displayed-mV physics ratios pass", all(r.passed for r in dres),
          "" if all(r.passed for r in dres) else next(r.detail for r in dres if not r.passed))

    check("miscalibration prediction math", abs(predicted_after_miscalibration(0.4) - 0.109) < 0.001
          and abs(predicted_after_miscalibration(1.0) - 0.0437) < 0.001)


def stage7_truncation(plan):
    print("stage 7: truncation is visible, not silently accepted")
    plan2 = synth.default_plan(frames_per_state=20)
    plan2.ground.bit_us = 417.0
    cap, _ = synth.generate(plan2, seed=99)
    # emulate an AGC dropout: a mark vanished mid-frame, its edges never happened,
    # so the recorded wall time exceeds the summed runs.
    victim = cap["frames"][5]
    idx = next(i for i, d in enumerate(victim.durations) if d > 0 and i > 0)
    victim.durations.pop(idx)
    problems = validate(cap["frames"])
    check("dropped mark surfaces as wall/sum mismatch",
          any("dropped time" in p for p in problems),
          next((p for p in problems if "dropped time" in p), "not detected"))


def main() -> int:
    print("tools/selftest.py — synthetic ground-truth harness")
    print("(proves the pipeline works; says nothing about the real sender yet)")
    plan = synth.default_plan(frames_per_state=60)

    cap, session = stage1_integrity(plan)
    t_est = stage2_quantize(cap, plan.ground.bit_us)
    bit_us = stage3_classify(cap, plan.ground.bit_us)
    stage4_framing(cap, bit_us, plan)
    medians = stage5_pairing(cap, session, bit_us, plan)
    stage6_physics(medians, plan)
    stage7_truncation(plan)

    # a different baud must be recoverable too (tools are not tuned to 2400)
    print("stage 8: a different bit time (1200 baud)")
    plan2 = synth.default_plan(frames_per_state=40)
    plan2.ground.bit_us = 833.0
    cap2, _ = synth.generate(plan2, seed=7)
    est2 = estimate_bit_time(cap2["frames"])
    check("1200-baud bit time recovered", abs(est2["best"].bit_us - 833.0) <= 17,
          f"recovered {est2['best'].bit_us:.1f} us")

    print()
    if FAILURES:
        print(f"SELFTEST FAILED: {len(FAILURES)} check(s): {', '.join(FAILURES)}")
        return 1
    print("SELFTEST PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
