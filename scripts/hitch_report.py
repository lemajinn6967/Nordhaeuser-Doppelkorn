"""Summarise frame times and hitches from a launcher.log or vodka log.

Usage:
    python scripts/hitch_report.py launcher.log [more.log ...] [--min-draws N]

Each "Play" in a launcher.log (or each "vodka build" line in a plain runtime
log) starts a run. For every run the report gives:

* the build, the settings line and whether frame generation was on, taken
  from the "frame generation: on/off" lines (the F10 menu writes them too);
* the 5-second frame lines grouped by draws per frame, split by frame
  generation, with a linear fit of ms/frame against thousands of draws;
* the "times between presents" lines: how many 5-second windows had a
  frame longer than 50 and 100 ms;
* the hitch lines (LARP_HITCH_MS, 65 ms by default) in the game world,
  per minute, with the wait that was largest in each. Hitches in the
  5 seconds after a load screen or menu are reported apart: the first
  frame of the world is often one of about a second.

The waits in a hitch line overlap across threads and cannot be summed; the
largest one is a pointer to where to look, not a cause. A hitch whose
largest wait is under 5 ms is counted as "none named": the time went
somewhere the hitch line does not measure.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import re
from statistics import median
import sys

TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z")
FRAME = re.compile(
    r"([\d.]+) fps, ([\d.]+) ms/frame \(([\d.]+) ms preparing.*?\), (\d+) draws/frame"
    r"(?:; dropped per frame: ([\d.]+) without a host pipeline \((\d+) being made\))?"
)
INTERVALS = re.compile(
    r"times between presents over (\d+) frames: shortest [\d.]+ ms, median ([\d.]+), "
    r"95th percentile ([\d.]+), 99th ([\d.]+), longest ([\d.]+)"
)
HITCH = re.compile(r"hitch: frame interval exceeded threshold (.*)")
FIELD = re.compile(r"(\w+)=([\d.]+)")
FG_ON = re.compile(r"frame generation: on, (\d+) generated")
FG_OFF = re.compile(r"frame generation: off;")
BUILD = re.compile(r"vodka build build=\"?([^\";]+)")
SETTINGS = re.compile(r"settings\.ini: (.*)")
PLAY = re.compile(r"^\[launcher\] Play\b")
ENDED = re.compile(r"^\[launcher\] (Game stopped|Play finished|GPU failure.*)")

BINS = ((1500, 4000), (4000, 6000), (6000, 8000), (8000, 10000), (10000, 10**9))
# Waits named in a hitch line, in the order they are reported.
WAITS = (
    "present_ms", "dlssfg_ms", "prep_ms", "pre_prep_ms", "gpu_wait_ms", "thin_wait_ms",
    "reflex_ms", "frame_wait_ms", "heapfeed_ms", "pso_wait_ms", "copies_ms", "copyback_ms",
)
NAMED_MS = 5.0
# A frame line above this many ms/frame is a load or a menu stall, not play.
MAX_FRAME_MS = 80.0
# A hitch longer than this is a load screen or a stop, kept apart.
MAX_HITCH_MS = 3000.0


@dataclass
class Frame:
    at: datetime | None
    fps: float
    ms: float
    prep: float
    draws: int
    fg: bool
    making: int


@dataclass
class Run:
    index: int
    build: str = "?"
    settings: str = ""
    start: datetime | None = None
    end: datetime | None = None
    ended: str = ""
    fg: bool = False
    fg_changes: list[tuple[datetime | None, bool]] = field(default_factory=list)
    frames: list[Frame] = field(default_factory=list)
    windows: list[tuple[int, float, float, float]] = field(default_factory=list)
    hitches: list[dict[str, float]] = field(default_factory=list)
    hitch_fg: list[bool] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.frames or self.hitches or self.windows)


def stamp(line: str) -> datetime | None:
    m = TIME.search(line)
    if not m:
        return None
    text = m[1]
    if "." in text:
        head, frac = text.split(".")
        text = f"{head}.{frac[:6]}"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def parse(lines) -> list[Run]:
    runs: list[Run] = []
    run: Run | None = None

    def start() -> Run:
        nonlocal run
        if run is not None and not run.empty():
            runs.append(run)
        run = Run(index=len(runs) + 1)
        return run

    for line in lines:
        line = line.rstrip("\n")
        if PLAY.search(line):
            start()
            continue
        if run is None:
            start()
        at = stamp(line)
        if at is not None:
            if run.start is None:
                run.start = at
            run.end = at
        if m := ENDED.search(line):
            run.ended = m[1]
            continue
        if m := BUILD.search(line):
            # A plain runtime log has no Play line; a second build line
            # within one launcher run does not happen.
            if run.build != "?" and not run.empty():
                start()
                run.start = run.end = at
            run.build = m[1]
            continue
        if m := SETTINGS.search(line):
            run.settings = m[1].strip()
            continue
        if FG_OFF.search(line):
            run.fg = False
            run.fg_changes.append((at, False))
            continue
        if m := FG_ON.search(line):
            run.fg = int(m[1]) > 0
            run.fg_changes.append((at, run.fg))
            continue
        if m := FRAME.search(line):
            run.frames.append(Frame(
                at=at, fps=float(m[1]), ms=float(m[2]), prep=float(m[3]), draws=int(m[4]),
                fg=run.fg, making=int(m[6]) if m[6] else 0,
            ))
            continue
        if m := INTERVALS.search(line):
            run.windows.append((int(m[1]), float(m[3]), float(m[4]), float(m[5])))
            continue
        if m := HITCH.search(line):
            hitch = {k: float(v) for k, v in FIELD.findall(m[1])}
            # Draws of the 5-second line before it: few means it came out
            # of a load screen or menu (the first frame of the world).
            hitch["_draws_before"] = float(run.frames[-1].draws if run.frames else 0)
            run.hitches.append(hitch)
            run.hitch_fg.append(run.fg)
            continue
    if run is not None and not run.empty():
        runs.append(run)
    return runs


def fit(points: list[tuple[float, float]]) -> tuple[float, float, float] | None:
    """Least squares y = a + b x; returns (a, b, r) or None."""
    n = len(points)
    if n < 4:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    syy = sum((y - my) ** 2 for _, y in points)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - mx) * (y - my) for x, y in points)
    b = sxy / sxx
    return my - b * mx, b, sxy / (sxx * syy) ** 0.5


def largest_wait(hitch: dict[str, float]) -> str:
    name, ms = max(((k, hitch.get(k, 0.0)) for k in WAITS), key=lambda kv: kv[1])
    return name if ms >= NAMED_MS else "none named"


def playing(frames: list[Frame], min_draws: int) -> list[Frame]:
    return [f for f in frames if f.draws >= min_draws and f.ms <= MAX_FRAME_MS]


def bin_table(frames: list[Frame]) -> list[str]:
    out = []
    for low, high in BINS:
        rows = [f for f in frames if low <= f.draws < high]
        label = f"{low / 1000:g}-{high // 1000}k" if high < 10**9 else f">{low // 1000}k"
        if rows:
            out.append(
                f"    {label:>8} draws: {len(rows):3d} x 5 s, {median(f.ms for f in rows):5.1f} ms/frame median, "
                f"{median(f.fps for f in rows):5.1f} fps, prep {median(f.prep for f in rows):4.1f} ms"
            )
        else:
            out.append(f"    {label:>8} draws:   -")
    return out


def report(run: Run, min_draws: int) -> str:
    out: list[str] = []
    span = ""
    if run.start and run.end:
        minutes = (run.end - run.start).total_seconds() / 60
        span = f", {run.start:%H:%M:%S}-{run.end:%H:%M:%S} ({minutes:.0f} min)"
    out.append(f"Run {run.index}{span}")
    out.append(f"  build: {run.build}")
    if run.settings:
        out.append(f"  settings: {run.settings}")
    if run.ended:
        out.append(f"  ended: {run.ended}")
    if run.fg_changes:
        changes = ", ".join(
            f"{'on' if on else 'off'}{f' at {at:%H:%M:%S}' if at else ''}" for at, on in run.fg_changes
        )
        out.append(f"  frame generation: {changes}")
    else:
        out.append("  frame generation: no on/off line (off)")

    game = playing(run.frames, min_draws)
    compiling = [f for f in run.frames if f.making > 0]
    if compiling:
        out.append(f"  pipelines still being made in {len(compiling)} of {len(run.frames)} frame lines "
                   f"(at most {max(f.making for f in compiling)}); those frames may stutter for that reason")
    if not game:
        out.append(f"  no frame lines with at least {min_draws} draws: no gameplay in this run")
    for fg in (False, True):
        rows = [f for f in game if f.fg == fg]
        if not rows:
            continue
        out.append(f"  frame lines with frame generation {'on' if fg else 'off'} "
                   f"({len(rows)} x 5 s):")
        out.extend(bin_table(rows))
        line = fit([(f.draws / 1000, f.ms) for f in rows])
        prep = fit([(f.draws / 1000, f.prep) for f in rows])
        if line and prep:
            out.append(f"    fit: ms/frame = {line[0]:.1f} + {line[1]:.2f} per 1000 draws (r = {line[2]:.2f}); "
                       f"prep = {prep[0]:.1f} + {prep[1]:.2f} per 1000 draws")

    if run.windows:
        played = [w for w in run.windows if w[0] >= 20]
        if played:
            over50 = sum(1 for w in played if w[3] > 50)
            over100 = sum(1 for w in played if w[3] > 100)
            out.append(
                f"  times between presents: {len(played)} windows; median 99th percentile "
                f"{median(w[2] for w in played):.1f} ms; windows with a frame over 50 ms: {over50}, "
                f"over 100 ms: {over100}"
            )

    in_world = [(h, fg) for h, fg in zip(run.hitches, run.hitch_fg)
                if h.get("draws", 0) >= min_draws and h.get("dt_ms", 0) < MAX_HITCH_MS]
    entries = [h for h, _ in in_world if h["_draws_before"] < min_draws]
    world = [(h, fg) for h, fg in in_world if h["_draws_before"] >= min_draws]
    loads = [h for h in run.hitches if h.get("dt_ms", 0) >= MAX_HITCH_MS]
    if run.hitches:
        minutes = len(game) * 5 / 60
        rate = f", {len(world) / minutes:.1f} per minute of play" if minutes >= 1 else ""
        out.append(f"  hitches in the world (>= {min_draws} draws): {len(world)}{rate}; "
                   f"over {MAX_HITCH_MS / 1000:g} s (loads, stops): {len(loads)}")
        if entries:
            out.append(f"  entering the world (within 5 s of a stretch with few draws: load screen, menu, cut scene): {len(entries)} hitches, "
                       f"longest {max(h['dt_ms'] for h in entries):.0f} ms, not counted above")
        for fg in (False, True):
            rows = [h for h, on in world if on == fg]
            if not rows:
                continue
            counts: dict[str, int] = {}
            for h in rows:
                name = largest_wait(h)
                counts[name] = counts.get(name, 0) + 1
            causes = ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
            longest = max(rows, key=lambda h: h["dt_ms"])
            out.append(f"    frame generation {'on' if fg else 'off'}: {len(rows)} hitches, "
                       f"median {median(h['dt_ms'] for h in rows):.0f} ms, longest {longest['dt_ms']:.0f} ms "
                       f"({largest_wait(longest)}); largest wait: {causes}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--min-draws", type=int, default=1500,
                        help="frame and hitch lines with fewer draws count as menus or loads (default 1500)")
    args = parser.parse_args(argv)
    for path in args.logs:
        with path.open(encoding="utf-8", errors="replace") as f:
            runs = parse(f)
        print(f"== {path} ({len(runs)} runs)")
        for run in runs:
            print(report(run, args.min_draws))
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
