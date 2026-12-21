"""Regression: an all-zero /foreign-flow/ row on a traded name is a data gap, not a flip.

Fixture: tests/fixtures/sectors-cache-2026-12-18.json is the real Sectors day-cache for
the 18 Dec 2026 session, trimmed to the calls fetch_flows.py makes for nine names and to
the fields it reads (the Stage 3 cohort tables are emptied: not under test, and the repo
is public). That session /foreign-flow/ returned exactly 0 (net, buy and sell)
for BBCA, BBRI, BMRI, TLKM and DSSA, and the old code printed "Stage 1 pointed the wrong
way on BBCA, BBRI, BMRI, TLKM". CITA's flip that day (derived +28m, exact -4m) is real and
must still be reported.

Run from the repo root:  py -3.12 -m unittest discover -s tests -v
No network: requests.get is patched to fail, and every call must come from the fixture.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_radar  # noqa: E402
import fetch_flows  # noqa: E402
import sectors_client  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "sectors-cache-2026-12-18.json"
SESSION = "2026-12-18"
GAPS = ["BBCA", "BBRI", "BMRI", "TLKM", "DSSA"]
TICKERS = "BBCA,BBRI,BMRI,TLKM,DSSA,AMMN,NCKL,KLBF,CITA"


def _no_network(*_a, **_k):
    raise AssertionError("test tried to reach the network")


def run_fetch_flows(tmp: Path) -> tuple[int, str, dict]:
    cache = tmp / "cache"
    cache.mkdir()
    shutil.copy(FIXTURE, cache / f"{SESSION}.json")
    out_path = tmp / f"flows-{SESSION}.json"
    argv = ["fetch_flows.py", "--date", SESSION, "--tickers", TICKERS,
            "--out", str(out_path)]
    buf = io.StringIO()
    with mock.patch.object(sectors_client, "CACHE_DIR", cache), \
            mock.patch.object(sectors_client.requests, "get", side_effect=_no_network), \
            mock.patch.object(sectors_client.time, "sleep"), \
            mock.patch.dict(os.environ, {"SECTORS_API_KEY": "test-key-not-real"}), \
            mock.patch.object(sys, "argv", argv), \
            contextlib.redirect_stdout(buf), \
            contextlib.redirect_stderr(io.StringIO()):
        rc = fetch_flows.main()
    return rc, buf.getvalue(), json.loads(out_path.read_text(encoding="utf-8"))


class FixtureRun18Dec(unittest.TestCase):
    """fetch_flows.main() end to end on the real 18 Dec payloads."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="flows-gap-"))
        cls.rc, cls.stdout, cls.out = run_fetch_flows(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_ran_from_fixture_only(self):
        self.assertEqual(self.rc, 0)
        self.assertEqual(self.out["errors"], [])
        self.assertEqual(self.out["credits_used"], 0)
        self.assertEqual(self.out["date"], SESSION)

    def test_zero_rows_are_data_gaps(self):
        self.assertEqual(sorted(g["symbol"] for g in self.out["data_gaps"]), sorted(GAPS))
        for sym in GAPS:
            gap = self.out["tickers"][sym]["data_gap"]
            self.assertEqual(gap["date"], SESSION)
            self.assertGreaterEqual(gap["typical_turnover_idr"],
                                    fetch_flows.GAP_MIN_TURNOVER_IDR)
        # BBCA: Stage 1 alone saw foreign brokers net Rp345bn of it that session.
        self.assertGreater(self.out["tickers"]["BBCA"]["data_gap"]["derived_net_idr"], 3e11)
        # DSSA has no Stage 1 activity; its usual turnover is what marks the gap.
        self.assertIsNone(self.out["tickers"]["DSSA"]["data_gap"]["derived_net_idr"])

    def test_no_false_wrong_way_note(self):
        self.assertEqual([f["symbol"] for f in self.out["sign_flips"]], ["CITA"])
        wrong_way = [n for n in self.out["notes"] if "pointed the wrong way" in n]
        self.assertEqual(len(wrong_way), 1)
        for sym in GAPS:
            self.assertNotIn(sym, wrong_way[0])
        self.assertIn("CITA", wrong_way[0])

    def test_data_gap_note_printed(self):
        notes = [n for n in self.out["notes"] if n.startswith("Data gap:")]
        self.assertEqual(len(notes), 1)
        for sym in GAPS:
            self.assertIn(sym, notes[0])
        self.assertIn(SESSION, notes[0])
        self.assertIn("DATA GAP", self.stdout)
        for sym in GAPS:
            self.assertIn(sym, self.stdout)

    def test_gaps_left_off_the_board(self):
        m = self.out["market"]
        on_board = {r["symbol"] for r in m["top_inflow"] + m["top_outflow"]}
        self.assertFalse(on_board & set(GAPS))
        self.assertEqual({r["symbol"] for r in m["top_inflow"]}, {"AMMN", "KLBF"})
        self.assertEqual({r["symbol"] for r in m["top_outflow"]}, {"NCKL", "CITA"})
        self.assertIn("Board built from 4 exactly-measured tickers", " ".join(self.out["notes"]))

    def test_radar_warns_and_skips_gaps(self):
        build = self.tmp / "build"
        argv = ["build_radar.py", "--date", "2026-12-19",
                "--flows", str(self.tmp / f"flows-{SESSION}.json"),
                "--news", str(self.tmp / "no-news.json")]
        with mock.patch.object(build_radar, "BUILD", build), \
                mock.patch.object(build_radar, "SCREENER_HISTORY", self.tmp / "none.csv"), \
                mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(build_radar.main(), 0)
        radar = json.loads((build / f"radar-{SESSION}.json").read_text(encoding="utf-8"))
        gap_warn = [w for w in radar["warnings"] if w.startswith("Foreign-flow data gap")]
        self.assertEqual(len(gap_warn), 1)
        for sym in GAPS:
            self.assertIn(sym, gap_warn[0])
        self.assertEqual(sorted(g["symbol"] for g in radar["market"]["data_gaps"]),
                         sorted(GAPS))
        bucketed = {r["symbol"] for b in radar["buckets"] for r in b["rows"]}
        self.assertFalse(bucketed & set(GAPS))


def rows(*nets_buys_sells):
    """Synthetic window: one row per (net, buy, sell), dated 1..n Dec."""
    return [{"date": f"2026-12-{i + 1:02d}", "net_foreign_inflow": n,
             "foreign_buy_idr": b, "foreign_sell_idr": s}
            for i, (n, b, s) in enumerate(nets_buys_sells)]


class DetectDataGap(unittest.TestCase):
    """The rule on its own, with synthetic windows."""

    def test_thin_name_keeps_its_honest_zero(self):
        window = rows((1e6, 3e6, 2e6), (0, 0, 0), (-2e6, 1e6, 3e6), (0, 0, 0))
        self.assertIsNone(fetch_flows.detect_data_gap(window, None))
        self.assertIsNone(fetch_flows.detect_data_gap(window, 5e6))

    def test_usual_turnover_marks_a_gap(self):
        window = rows((5e9, 60e9, 55e9), (-3e9, 40e9, 43e9), (0, 0, 0))
        gap = fetch_flows.detect_data_gap(window, None)
        self.assertEqual(gap["date"], "2026-12-03")
        self.assertEqual(gap["typical_turnover_idr"], 99_000_000_000)

    def test_stage1_activity_alone_marks_a_gap(self):
        self.assertIsNotNone(fetch_flows.detect_data_gap(rows((0, 0, 0)), -2e9))

    def test_nonzero_or_balanced_reading_is_real(self):
        self.assertIsNone(fetch_flows.detect_data_gap(rows((5e9, 60e9, 55e9),
                                                           (1e9, 9e9, 8e9)), 3e9))
        # net exactly 0 with trades on both sides is a real flat reading
        self.assertIsNone(fetch_flows.detect_data_gap(rows((5e9, 60e9, 55e9),
                                                           (0, 7e9, 7e9)), 3e9))

    def test_flat_is_not_a_sign_flip(self):
        tickers = {"THIN": {"exact": True, "latest_net": 0},
                   "FLIP": {"exact": True, "latest_net": -4_005_000}}
        board, flips, gaps = fetch_flows.build_board(
            tickers, {"THIN": 5e8, "FLIP": 28_462_000})
        self.assertEqual([f["symbol"] for f in flips], ["FLIP"])
        self.assertEqual(gaps, [])
        self.assertEqual({r["symbol"] for r in board}, {"THIN", "FLIP"})


if __name__ == "__main__":
    unittest.main()
