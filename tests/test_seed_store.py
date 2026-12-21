"""seed_store.py: a brief built off the box reaches the store through commit_store().

Builds a small rebuild in a temp folder (brief HTML, the run's dedup and store-delta
files, an existing store), then checks that:
  - only clusters the brief actually linked are stored, keyed as the pipeline keys them;
  - an existing entry is merged (seen_dates/outlets union, first_seen kept) and entries
    past the retain window are pruned, exactly as commit_store() does on the box;
  - links with no cluster are reported and skipped; --dry-run writes nothing;
  - commit_store() with no delta_path still reads build/store-delta-<date>.json;
  - a later dedup run (lexical, no network) flags a seeded headline as a repeat.
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dedup_news as dn  # noqa: E402
import seed_store  # noqa: E402

DATE = "2026-12-19"
WALL = ("Wall Street Menguat Tiga Hari Beruntun, Nasdaq Melonjak 1,92%",
        "https://investasi.kontan.co.id/news/wall-street-menguat-tiga-hari-beruntun-nasdaq-melonjak-192")
IHSG = ("IHSG Rebound 2,57% di Akhir Pekan, Ini Sentimen dan Rekomendasi Saham",
        "https://www.emitennews.com/news/ihsg-rebound-257-di-akhir-pekan")
IHSG_ALT = "https://www.cnbcindonesia.com/market/20261219-ihsg-rebound-akhir-pekan"
GOLD = ("Harga Emas Turun 1% di Tengah Dolar AS yang Perkasa",
        "https://www.cnbcindonesia.com/research/20261219-harga-emas-turun")
BI = "https://www.bi.go.id/id/publikasi/ruang-media/news-release/Pages/sp_2827326.aspx"
NAV = "https://andrebenas77.github.io/indonesia-morning-news-brief/"

BRIEF = f"""<!DOCTYPE html><html><body>
<nav><a href="{NAV}">Today</a> <a href="#top">top</a></nav>
<h2>Top News</h2>
<article class="story"><div class="hl"><a href="{WALL[1]}">Wall Street rises for a third day</a></div></article>
<article class="story"><div class="hl"><a href="{IHSG_ALT}?utm_source=brief">IHSG jumps 2.57%</a></div></article>
<h2>Global Markets</h2>
<article class="story"><div class="hl"><a href="{WALL[1]}/">Wall Street again</a></div></article>
<h2>Bank Indonesia Watch</h2><ul><li><a href="{BI}">BI release</a></li></ul>
</body></html>"""


def cluster(title, url, extra=()):
    return {"primary": {"title": title, "url": url},
            "members": [{"title": title, "url": url}],
            "merged_from": sorted([url, *extra])}


def delta_entry(title, url, outlets, first_seen=DATE, seen=(DATE,)):
    return {"first_seen": first_seen, "last_seen": DATE, "seen_dates": list(seen),
            "title": title, "url": url, "outlets": outlets, "tickers": []}


class SeedStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="seed-store-"))
        self.run_build = self.tmp / "rebuild" / "build"      # the rebuild's scratch build/
        self.run_build.mkdir(parents=True)
        self.repo_build = self.tmp / "repo-build"            # this repo's build/
        self.store = self.tmp / "data" / "headline-store.json"
        self.store.parent.mkdir()
        self.html = self.tmp / "30_idx_news_brief.html"
        self.html.write_text(BRIEF, encoding="utf-8")

        self.k_wall, self.k_ihsg, self.k_gold = (dn.fp_key(t) for t, _ in (WALL, IHSG, GOLD))
        dedup = {"date": DATE, "clusters": [cluster(*WALL), cluster(*IHSG, extra=[IHSG_ALT]),
                                            cluster(*GOLD)]}
        delta = {"date": DATE, "entries": {
            self.k_wall: delta_entry(*WALL, ["Bloomberg Technoz", "Kontan"],
                                     first_seen="2026-12-17", seen=("2026-12-17", DATE)),
            self.k_ihsg: delta_entry(*IHSG, ["CNBC Indonesia", "Emitennews"]),
            self.k_gold: delta_entry(*GOLD, ["CNBC Indonesia"]),
        }}
        (self.run_build / f"dedup-{DATE}.json").write_text(json.dumps(dedup), encoding="utf-8")
        (self.run_build / f"store-delta-{DATE}.json").write_text(json.dumps(delta),
                                                                 encoding="utf-8")
        self.existing = {"version": 1, "entries": {
            self.k_wall: {"first_seen": "2026-12-17", "last_seen": "2026-12-17",
                          "seen_dates": ["2026-12-17"], "title": WALL[0], "url": WALL[1],
                          "outlets": ["Kontan"], "tickers": []},
            "old|story": {"first_seen": "2026-12-01", "last_seen": "2026-12-01",
                          "seen_dates": ["2026-12-01"], "title": "old", "url": "",
                          "outlets": ["Kontan"], "tickers": []},
            "recent|story": {"first_seen": "2026-12-14", "last_seen": "2026-12-14",
                             "seen_dates": ["2026-12-14"], "title": "recent", "url": "",
                             "outlets": ["Kontan"], "tickers": []},
        }}
        self.store.write_text(json.dumps(self.existing, indent=2), encoding="utf-8")
        self.patches = [mock.patch.object(dn, "STORE", self.store),
                        mock.patch.object(dn, "DATA", self.store.parent),
                        mock.patch.object(dn, "BUILD", self.repo_build)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def seed(self, *extra) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = seed_store.main(["--date", DATE, "--html", str(self.html),
                                  "--build", str(self.run_build), *extra])
        return rc, buf.getvalue()

    def stored(self) -> dict:
        return json.loads(self.store.read_text(encoding="utf-8"))["entries"]

    def test_only_stories_that_ran_are_stored(self):
        rc, out = self.seed()
        self.assertEqual(rc, 0)
        ents = self.stored()
        self.assertIn(self.k_wall, ents)
        self.assertIn(self.k_ihsg, ents)          # matched through merged_from, query dropped
        self.assertNotIn(self.k_gold, ents)       # in the run's input, not in the brief
        self.assertIn("2 stories (1 new to the store, 1 merged", out)
        self.assertIn(f"no cluster, skipped: {BI}", out)
        self.assertIn(f"no cluster, skipped: {NAV}", out)

    def test_entries_match_commit_store_semantics(self):
        self.seed()
        ents = self.stored()
        wall = ents[self.k_wall]
        self.assertEqual(wall["first_seen"], "2026-12-17")
        self.assertEqual(wall["last_seen"], DATE)
        self.assertEqual(wall["seen_dates"], ["2026-12-17", DATE])
        self.assertEqual(wall["outlets"], ["Bloomberg Technoz", "Kontan"])
        ihsg = ents[self.k_ihsg]
        self.assertEqual(ihsg, delta_entry(*IHSG, ["CNBC Indonesia", "Emitennews"]))
        self.assertEqual(set(ihsg), {"first_seen", "last_seen", "seen_dates", "title",
                                     "url", "outlets", "tickers"})
        self.assertNotIn("old|story", ents)       # pruned: last_seen before the 7-day cutoff
        self.assertIn("recent|story", ents)

    def test_dry_run_writes_nothing(self):
        before = self.store.read_text(encoding="utf-8")
        rc, out = self.seed("--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("dry run", out)
        self.assertEqual(self.store.read_text(encoding="utf-8"), before)

    def test_date_mismatch_refused(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = seed_store.main(["--date", "2026-12-18", "--html", str(self.html),
                                  "--build", str(self.run_build)])
        self.assertEqual(rc, 2)
        self.assertEqual(self.stored(), self.existing["entries"])

    def test_commit_store_default_path_unchanged(self):
        self.repo_build.mkdir()
        shutil.copy(self.run_build / f"store-delta-{DATE}.json", self.repo_build)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(dn.commit_store(DATE, 7), 0)
        ents = self.stored()
        self.assertTrue({self.k_wall, self.k_ihsg, self.k_gold} <= set(ents))

    def test_next_run_flags_seeded_story_as_repeat(self):
        self.seed()
        nxt = "2026-12-22"
        self.repo_build.mkdir(exist_ok=True)
        (self.repo_build / f"outlets-{nxt}.json").write_text(json.dumps({"items": [
            {"outlet": "Kontan", "title": IHSG[0], "url": "https://www.kontan.co.id/x-ihsg"},
            {"outlet": "Kontan", "title": "Saham Baru Hari Ini Melesat Tinggi Sekali",
             "url": "https://www.kontan.co.id/y-new"},
        ]}), encoding="utf-8")
        argv = ["dedup_news.py", "--date", nxt, "--no-llm"]
        with mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dn.main(), 0)
        clusters = json.loads((self.repo_build / f"dedup-{nxt}.json")
                              .read_text(encoding="utf-8"))["clusters"]
        by_title = {c["primary"]["title"]: c for c in clusters}
        self.assertTrue(by_title[IHSG[0]]["is_repeat"])
        self.assertEqual(by_title[IHSG[0]]["first_seen"], DATE)
        self.assertFalse(by_title["Saham Baru Hari Ini Melesat Tinggi Sekali"]["is_repeat"])


if __name__ == "__main__":
    unittest.main()
