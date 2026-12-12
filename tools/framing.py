"""framing — frame structure, counters, sender IDs, checksums (pipeline Stage C).

Operates on byte lists produced by classify.parse_uart8n1_runs. The frozen-state
rule (docs/PLAN.md §8 Stage C) drives counter detection: because the link is simplex
and the sender's output depends only on its own physical state, a field that changes
during a *static* capture is either a counter, a toggle, or a decode error.

M3 is done when a checksum matches every captured frame with zero misses.
"""
from __future__ import annotations

from dataclasses import dataclass


# ---------------------------------------------------------------------------
# CRC primitives (importable for tests)
# ---------------------------------------------------------------------------

def crc8(data: bytes, poly: int = 0x07, init: int = 0x00) -> int:
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def crc16(data: bytes, poly: int = 0x8005, init: int = 0x0000) -> int:
    crc = init
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ poly) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def crc16_reflected(data: bytes, poly: int = 0xA001, init: int = 0xFFFF) -> int:
    crc = init
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc >> 1) ^ poly) & 0xFFFF if crc & 1 else (crc >> 1) & 0xFFFF
    return crc


# ---------------------------------------------------------------------------
# frame length structure
# ---------------------------------------------------------------------------

def frame_length_report(byte_lists: list[bytes]) -> dict:
    hist: dict[int, int] = {}
    for bs in byte_lists:
        hist[len(bs)] = hist.get(len(bs), 0) + 1
    if not hist:
        return {"hist": {}, "fixed": False, "length": 0}
    length, count = max(hist.items(), key=lambda kv: kv[1])
    return {"hist": hist, "fixed": count == len(byte_lists), "length": length}


# ---------------------------------------------------------------------------
# frozen-state field classification
# ---------------------------------------------------------------------------

def classify_fields(byte_lists: list[bytes]) -> list[dict]:
    """Per byte offset: constant / counter / toggle / varying (frozen-state rule).

    Feed it frames captured while the sender's physical state was static.
    """
    if not byte_lists:
        return []
    length = max(len(b) for b in byte_lists)
    out: list[dict] = []
    for off in range(length):
        vals = [b[off] for b in byte_lists if len(b) > off]
        if len(vals) < 2:
            out.append({"offset": off, "kind": "too_few_frames"})
            continue
        distinct = sorted(set(vals))
        pairs = list(zip(vals, vals[1:]))
        frac_inc = sum(1 for v1, v2 in pairs if (v2 - v1) % 256 == 1) / len(pairs)
        if len(distinct) == 1:
            kind = "constant"
        elif frac_inc == 1.0:
            kind = "counter_increment"
        elif frac_inc >= 0.9:
            kind = "counter"          # occasional wrap/gap is tolerated
        elif len(distinct) == 2:
            kind = "toggle"
        else:
            kind = "varying"          # noise, data, or checksum — not a counter
        out.append({"offset": off, "kind": kind, "distinct": len(distinct),
                    "examples": distinct[:4]})
    return out


def find_sender_id(groups: dict[str, list[bytes]]) -> list[int]:
    """Byte offsets whose value sets are disjoint across every pair of groups.

    Capture the two senders in separate labelled blocks, group their frames, and a
    field that differs *stably* between groups is a device-ID candidate.
    """
    if len(groups) < 2:
        return []
    names = list(groups)
    length = max((len(b) for bs in groups.values() for b in bs), default=0)
    hits: list[int] = []
    for off in range(length):
        sets = []
        ok = True
        for name in names:
            vals = {b[off] for b in groups[name] if len(b) > off}
            if not vals:
                ok = False
                break
            sets.append(vals)
        if not ok:
            continue
        disjoint = True
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                if sets[i] & sets[j]:
                    disjoint = False
        if disjoint:
            hits.append(off)
    return hits


# ---------------------------------------------------------------------------
# checksum sweep
# ---------------------------------------------------------------------------

@dataclass
class ChecksumMatch:
    kind: str          # 'crc8', 'crc16', 'xor', 'sum'
    poly: int
    init: int
    payload_end: int   # payload = frame[:payload_end], checksum = frame[payload_end:]
    hits: int
    total: int

    @property
    def perfect(self) -> bool:
        return self.hits == self.total


def _checksum_variants():
    yield "crc8", 0x07, 0x00, 1, lambda p: bytes([crc8(p, 0x07, 0x00)])
    yield "crc8", 0x31, 0x00, 1, lambda p: bytes([crc8(p, 0x31, 0x00)])
    yield "crc8", 0x1D, 0x00, 1, lambda p: bytes([crc8(p, 0x1D, 0x00)])
    yield "crc8", 0x8D, 0x00, 1, lambda p: bytes([crc8(p, 0x8D, 0x00)])  # reflected 0x07
    yield "xor", 0, 0, 1, lambda p: bytes([_fold(p, lambda a, b: a ^ b)])
    yield "sum", 0, 0, 1, lambda p: bytes([_fold(p, lambda a, b: (a + b) & 0xFF)])
    yield "crc16", 0x8005, 0x0000, 2, lambda p: _be16(crc16(p, 0x8005, 0x0000))
    yield "crc16", 0x1021, 0xFFFF, 2, lambda p: _be16(crc16(p, 0x1021, 0xFFFF))
    yield "crc16", 0x1021, 0x0000, 2, lambda p: _be16(crc16(p, 0x1021, 0x0000))
    yield "crc16", 0xA001, 0xFFFF, 2, lambda p: _le16(crc16_reflected(p))


def _fold(p, op) -> int:
    acc = 0
    for b in p:
        acc = op(acc, b)
    return acc


def _be16(v: int) -> bytes:
    return bytes([(v >> 8) & 0xFF, v & 0xFF])


def _le16(v: int) -> bytes:
    return bytes([v & 0xFF, (v >> 8) & 0xFF])


def checksum_search(byte_lists: list[bytes], min_frames: int = 10,
                    hit_ratio: float = 1.0) -> list[ChecksumMatch]:
    """Try every (span end × algorithm) combination; return matches.

    hit_ratio=1.0 demands every frame validates — that is the M3 acceptance bar.
    Lower it deliberately when probing captures known to contain corrupted frames.
    """
    frames = [b for b in byte_lists if len(b) >= 3]
    total = len(frames)
    if total < min_frames:
        return []
    matches: list[ChecksumMatch] = []
    for kind, poly, init, cw, fn in _checksum_variants():
        for end in range(1, max(len(b) for b in frames)):
            hits = 0
            for b in frames:
                if len(b) < end + cw:
                    continue
                if fn(b[:end]) == bytes(b[end:end + cw]):
                    hits += 1
            if hits >= min_frames and hits / total >= hit_ratio:
                matches.append(ChecksumMatch(kind, poly, init, end, hits, total))
    matches.sort(key=lambda m: (-m.hits, m.payload_end))
    return matches


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    from capture_io import read_capture
    from classify import parse_uart8n1_runs

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", help="path to a *.frames.csv capture")
    ap.add_argument("--bit-us", type=float, required=True,
                    help="bit time from tools/quantize.py")
    ap.add_argument("--static", action="store_true",
                    help="capture was physically static: enable frozen-state field analysis")
    args = ap.parse_args(argv)

    cap = read_capture(args.capture)
    byte_lists: list[bytes] = []
    bad = 0
    for f in cap["frames"]:
        p = parse_uart8n1_runs(f.durations, args.bit_us)
        if p.ok:
            byte_lists.append(bytes(p.payload_bytes))
        else:
            bad += 1
    print(f"frames: {len(cap['frames'])}  parsed: {len(byte_lists)}  rejected: {bad}")

    rep = frame_length_report(byte_lists)
    print(f"frame length: {rep['length']} bytes, fixed: {rep['fixed']}, hist: {rep['hist']}")

    if args.static:
        print("field behaviour (frozen-state rule):")
        for c in classify_fields(byte_lists):
            print(f"  offset {c['offset']:2d}: {c['kind']:20s} distinct={c.get('distinct', '?')}")

    print("checksum sweep (perfect matches):")
    ms = checksum_search(byte_lists)
    if not ms:
        print("  none — widen the probe (corrupted frames?) or revisit framing")
    for m in ms:
        print(f"  {m.kind} poly=0x{m.poly:04X} init=0x{m.init:04X} "
              f"payload=[0:{m.payload_end}) hits={m.hits}/{m.total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
