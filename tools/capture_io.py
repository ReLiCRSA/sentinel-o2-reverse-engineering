"""capture_io — reader/validator for the IR capture CSV format.

The format is specified in docs/CAPTURE_FORMAT.md; the firmware (firmware/main/ir_capture.c)
and every tool in this directory agree on it. If either side changes, change the doc.

Frame line:   F,<seq>,<t0_us>,<t1_us>,<n>,<d0>,<d1>,...   (n signed durations)
Sign rule:    d > 0 = MARK (carrier present, line LOW);  d < 0 = SPACE (dark, line HIGH)
Comment line: anything starting with '#'. A comment frame line '# F,...' is also parsed
            as a frame (used by the selftest/ loopback log, where every selftest line
            is a comment so the log stays a legal capture file in both builds).

Logic lives in importable functions so tools/selftest.py can drive it (AGENTS.md rule 5).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Frame:
    seq: int
    t0_us: int
    t1_us: int
    durations: list[int]
    overflow: bool = False
    raw: str = ""

    @property
    def n(self) -> int:
        return len(self.durations)

    @property
    def wall_us(self) -> int:
        return self.t1_us - self.t0_us

    @property
    def sum_us(self) -> int:
        return sum(abs(d) for d in self.durations)


@dataclass
class Mark:
    index: int
    t_us: int
    source: str = "?"
    state: str = ""


@dataclass
class SessionRecord:
    mark: int
    sender: str = "unknown"
    state: str = ""
    po2_ata: list[float | None] = field(default_factory=lambda: [None, None, None])
    display_ppo2: float | None = None            # single/voted value, if the set shows one
    display_ppo2_cell: list[float | None] = field(default_factory=lambda: [None, None, None])
    display_mv: list[float | None] = field(default_factory=lambda: [None, None, None])
    display_battery: str = ""
    note: str = ""


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------

def parse_frame_line(line: str) -> Frame:
    parts = line.strip().split(",")
    if len(parts) < 5 or parts[0] != "F":
        raise ValueError(f"not a frame line: {line!r}")
    seq = int(parts[1])
    t0 = int(parts[2])
    t1 = int(parts[3])
    n = int(parts[4])
    durs = [int(x) for x in parts[5:]]
    frame = Frame(seq=seq, t0_us=t0, t1_us=t1, durations=durs, raw=line.strip())
    frame.overflow = n != len(durs)  # firmware truncated the frame
    return frame


def parse_mark_line(line: str) -> Mark:
    parts = [p.strip() for p in line.split(",")]
    idx = int(parts[1])
    t_us = int(parts[2])
    source = parts[3] if len(parts) > 3 else "?"
    state = parts[4] if len(parts) > 4 else ""
    return Mark(index=idx, t_us=t_us, source=source, state=state)


def read_capture(path: str) -> dict:
    """Read a *.frames.csv. Returns {'comments', 'frames', 'marks', 'frame_lines'}."""
    comments: list[str] = []
    frames: list[Frame] = []
    marks: list[Mark] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                comments.append(line)
                if line.startswith("# MARK,"):
                    marks.append(parse_mark_line(line))
                elif line.startswith("# F,"):
                    frames.append(parse_frame_line(line[2:]))
                elif line.startswith("# WARN,overflow"):
                    if frames:
                        frames[-1].overflow = True
            elif line.startswith("F,"):
                frames.append(parse_frame_line(line))
    return {"comments": comments, "frames": frames, "marks": marks,
            "frame_lines": len(frames)}


def write_capture(path: str, comments: list[str], frames: list[Frame]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for c in comments:
            fh.write(c + "\n")
        for f in frames:
            durs = ",".join(str(d) for d in f.durations)
            fh.write(f"F,{f.seq},{f.t0_us},{f.t1_us},{f.n},{durs}\n")


def read_session(path: str) -> list[SessionRecord]:
    import csv

    records: list[SessionRecord] = []
    with open(path, "r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            def fl(key: str) -> float | None:
                v = (row.get(key) or "").strip()
                return float(v) if v else None

            rec = SessionRecord(
                mark=int(row["mark"]),
                sender=(row.get("sender") or "unknown").strip(),
                state=(row.get("state") or "").strip(),
                po2_ata=[fl("po2_ata_c1"), fl("po2_ata_c2"), fl("po2_ata_c3")],
                display_ppo2=fl("display_ppo2"),
                # the Sentinel set displays ppO2 per cell (1 decimal); a voted
                # display_ppo2 column remains accepted for other receivers/older logs
                display_ppo2_cell=[fl("display_ppo2_c1"), fl("display_ppo2_c2"),
                                    fl("display_ppo2_c3")],
                display_mv=[fl("display_mv1"), fl("display_mv2"), fl("display_mv3")],
                display_battery=(row.get("display_battery") or "").strip(),
                note=(row.get("note") or "").strip(),
            )
            records.append(rec)
    return records


# ---------------------------------------------------------------------------
# integrity validation (docs/CAPTURE_FORMAT.md §"Mandatory integrity checks")
# ---------------------------------------------------------------------------

def validate(frames: list[Frame], t_tol_us: int = 30) -> list[str]:
    """Return a list of human-readable integrity problems. Empty list = clean."""
    problems: list[str] = []
    prev_seq: int | None = None
    for f in frames:
        tag = f"frame {f.seq}"
        if f.n == 0:
            problems.append(f"{tag}: zero durations")
            continue
        if f.durations[0] <= 0:
            problems.append(f"{tag}: first duration is not a MARK")
        for i in range(1, f.n):
            if (f.durations[i] > 0) == (f.durations[i - 1] > 0):
                problems.append(f"{tag}: sign does not alternate at index {i}")
                break
            if f.durations[i] == 0:
                problems.append(f"{tag}: zero-length duration at index {i}")
        if f.t1_us < f.t0_us:
            problems.append(f"{tag}: t1 < t0")
        drift = f.wall_us - f.sum_us
        if abs(drift) > t_tol_us:
            problems.append(
                f"{tag}: wall {f.wall_us} us vs summed {f.sum_us} us differ by "
                f"{drift:+d} us — receiver dropped time inside the frame (AGC dropout?)"
            )
        if f.overflow:
            problems.append(f"{tag}: frame truncated by buffer (overflow) — "
                            "not usable for framing analysis")
        if prev_seq is not None and f.seq <= prev_seq:
            problems.append(f"{tag}: seq not increasing (prev {prev_seq})")
        prev_seq = f.seq
    return problems


def frames_to_runs(frames: list[Frame]) -> list[int]:
    """All signed durations of all frames, concatenated."""
    return [d for f in frames for d in f.durations]


# ---------------------------------------------------------------------------
# joining captures with the operator session log
# ---------------------------------------------------------------------------

def group_contiguous(frames: list[Frame]) -> list[list[Frame]]:
    """Split a frame list into runs of contiguous seq numbers (a burst of frames)."""
    groups: list[list[Frame]] = []
    cur: list[Frame] = []
    for f in frames:
        if cur and f.seq != cur[-1].seq + 1:
            groups.append(cur)
            cur = []
        cur.append(f)
    if cur:
        groups.append(cur)
    return groups


def join_with_session(cap: dict, session: list[SessionRecord]) -> dict[int, list[SessionRecord]]:
    """Map frame seq -> session records, using MARK timestamps as block boundaries.

    A frame belongs to block k when its t0 lies in [mark_k.t_us, mark_{k+1}.t_us);
    it maps to *every* session row carrying that 'mark' value. The session log holds
    one row per MARK per sender (docs/CAPTURE_FORMAT.md: primary + backup share a
    MARK), so the result is a list, keyed effectively by (mark, sender) — a block with
    two senders yields both rows, in file order. Marks must be ordered by t_us.
    Sender attribution of individual frames is Stage C/D work (framing.find_sender_id,
    pairing.group_frames_by_sender), not something the join can invent.
    """
    marks = sorted(cap["marks"], key=lambda m: m.t_us)
    by_index: dict[int, list[SessionRecord]] = {}
    for r in session:
        by_index.setdefault(r.mark, []).append(r)
    mapping: dict[int, list[SessionRecord]] = {}
    for f in cap["frames"]:
        chosen: list[SessionRecord] | None = None
        for i, m in enumerate(marks):
            nxt = marks[i + 1].t_us if i + 1 < len(marks) else None
            if f.t0_us >= m.t_us and (nxt is None or f.t0_us < nxt):
                chosen = by_index.get(m.index)
                break
        if chosen:
            mapping[f.seq] = chosen
    return mapping


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", help="path to a *.frames.csv capture")
    ap.add_argument("--session", help="optional *.session.csv to join against")
    ap.add_argument("--tolerance-us", type=int, default=30,
                    help="wall-vs-summed tolerance for the AGC-dropout check (default 30)")
    args = ap.parse_args(argv)

    cap = read_capture(args.capture)
    problems = validate(cap["frames"], t_tol_us=args.tolerance_us)

    print(f"capture: {args.capture}")
    print(f"comments: {len(cap['comments'])}  frames: {len(cap['frames'])}  "
          f"marks: {len(cap['marks'])}")
    if cap["frames"]:
        counts = {}
        for f in cap["frames"]:
            counts[f.n] = counts.get(f.n, 0) + 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:8]
        print("symbol-count histogram (n: frames): " +
              ", ".join(f"{n}:{c}" for n, c in top))
    if problems:
        print(f"INTEGRITY PROBLEMS ({len(problems)}):")
        for p in problems[:50]:
            print(f"  - {p}")
        if len(problems) > 50:
            print(f"  ... {len(problems) - 50} more")
    else:
        print("integrity: clean")

    if args.session:
        session = read_session(args.session)
        mapping = join_with_session(cap, session)
        per_state: dict[str, int] = {}
        seen: set[tuple] = set()
        for recs in mapping.values():
            for rec in recs:
                key = (rec.mark, rec.sender)
                if key not in seen:
                    seen.add(key)
                    per_state[rec.state] = per_state.get(rec.state, 0) + 1
        print(f"frames joined to session: {len(mapping)}/{len(cap['frames'])}")
        print(f"session rows used: {len(seen)}")
        for state, cnt in sorted(per_state.items()):
            print(f"  state {state}: {cnt} sender rows")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
