"""ingest — join a capture with its session log and split into state blocks.

Frames between MARK n and MARK n+1 belong to session record n (docs/CAPTURE_FORMAT.md).
The split files are what classify/framing/pairing consume, so each block is analysed
with its physical state attached rather than mixed into one soup.
"""
from __future__ import annotations

import os

from capture_io import join_with_session, read_capture, read_session, write_capture


def split_capture(capture_path: str, session_path: str, out_dir: str) -> dict[str, int]:
    cap = read_capture(capture_path)
    session = read_session(session_path)
    mapping = join_with_session(cap, session)

    groups: dict[str, list] = {}
    orphan = 0
    for f in cap["frames"]:
        rec = mapping.get(f.seq)
        if rec is None:
            orphan += 1
            continue
        groups.setdefault(rec.state, []).append(f)

    os.makedirs(out_dir, exist_ok=True)
    counts: dict[str, int] = {}
    for state, frames in groups.items():
        safe = state.replace("/", "_").replace(" ", "_") or "unnamed"
        out = os.path.join(out_dir, f"{safe}.frames.csv")
        write_capture(out, cap["comments"], frames)
        counts[state] = len(frames)
    counts["<unlabelled>"] = orphan
    return counts


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture", help="*.frames.csv with # MARK lines")
    ap.add_argument("session", help="matching *.session.csv")
    ap.add_argument("--out-dir", required=True,
                    help="directory for per-state *.frames.csv blocks")
    args = ap.parse_args(argv)

    counts = split_capture(args.capture, args.session, args.out_dir)
    for state, n in sorted(counts.items()):
        print(f"  {state:24s} {n} frames")
    if counts.get("<unlabelled>"):
        print("warning: some frames fell outside any MARK block — check mark/session ids")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
