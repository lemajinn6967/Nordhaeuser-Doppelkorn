"""Offline tests for hitch_report.py. Run from the checkout with unittest."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hitch_report

T = "[stderr] 2026-12-13T12:{m:02d}:{s:02d}.000000Z  {lvl} larp_gpu::{mod}: "


def frame(m, s, ms, draws, making=0):
    return T.format(m=m, s=s, lvl="INFO", mod="host") + (
        f"{1000 / ms:.1f} fps, {ms:.1f} ms/frame ({ms / 4:.1f} ms preparing: copies 0.0 ms 0.0 MB; "
        f"0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), {draws} draws/frame; dropped per frame: "
        f"0 without a host pipeline ({making} being made), 0 indirect executions"
    )


def hitch(m, s, dt, draws, **waits):
    fields = " ".join(f"{k}={waits.get(k, 0.0):.1f}" for k in hitch_report.WAITS)
    return T.format(m=m, s=s, lvl="WARN", mod="host") + (
        f"hitch: frame interval exceeded threshold dt_ms={dt:.1f} {fields} draws={draws} making=0"
    )


LOG = [
    "[launcher] Play • C:\\VODKA\\vodka.exe",
    T.format(m=0, s=0, lvl="INFO", mod="x") + 'vodka build build="VODKA-BUILD-ID:abc-1;"',
    "[stdout] settings       C:\\x\\settings.ini: 1 of 112 options set: frame_generation=2x",
    frame(0, 30, 16.7, 8),
    hitch(0, 33, 900.0, 15000, thin_wait_ms=700.0),
    T.format(m=0, s=1, lvl="INFO", mod="dlssfg") + "FSR frame generation: on, 1 generated to each frame of the title (2x) generated_each=1",
    frame(1, 0, 30.0, 5000),
    frame(1, 5, 32.0, 7000),
    hitch(1, 6, 90.0, 7000, dlssfg_ms=40.0),
    T.format(m=1, s=7, lvl="INFO", mod="dlssfg") + "frame generation: off; the title's frames are presented as they are",
    frame(1, 10, 34.0, 9000),
    frame(1, 15, 38.0, 11000),
    hitch(1, 16, 70.0, 9000, prep_ms=2.0),
    hitch(1, 17, 5000.0, 10, prep_ms=2.0),
    "[launcher] Game stopped",
    "[launcher] Play • C:\\VODKA\\vodka.exe",
    frame(2, 0, 16.7, 1),
]


class HitchReportTest(unittest.TestCase):
    def test_runs_and_frame_generation(self):
        runs = hitch_report.parse(LOG)
        self.assertEqual(len(runs), 2)
        run = runs[0]
        self.assertEqual(run.build, "VODKA-BUILD-ID:abc-1")
        self.assertEqual(run.ended, "Game stopped")
        self.assertEqual([f.fg for f in run.frames], [False, True, True, False, False])
        self.assertEqual(run.hitch_fg, [False, True, False, False])

    def test_largest_wait(self):
        runs = hitch_report.parse(LOG)
        names = [hitch_report.largest_wait(h) for h in runs[0].hitches]
        self.assertEqual(names, ["thin_wait_ms", "dlssfg_ms", "none named", "none named"])

    def test_fit(self):
        a, b, r = hitch_report.fit([(x, 20 + 2 * x) for x in (1, 2, 3, 4, 5)])
        self.assertAlmostEqual(a, 20)
        self.assertAlmostEqual(b, 2)
        self.assertAlmostEqual(r, 1)
        self.assertIsNone(hitch_report.fit([(1, 1), (2, 2)]))

    def test_report_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "launcher.log"
            path.write_text("\n".join(LOG) + "\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(hitch_report.main([str(path)]), 0)
        text = out.getvalue()
        self.assertIn("2 runs", text)
        self.assertIn("frame generation: on at 12:00:01, off at 12:01:07", text)
        self.assertIn("hitches in the world (>= 1500 draws): 2", text)
        self.assertIn("entering the world (within 5 s of a stretch with few draws: load screen, menu, cut scene): 1 hitches", text)
        self.assertIn("over 3 s (loads, stops): 1", text)
        self.assertIn("no gameplay in this run", text)


if __name__ == "__main__":
    unittest.main()
