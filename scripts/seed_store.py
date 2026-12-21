#!/usr/bin/env python3
"""Put a brief that shipped outside the pipeline into data/headline-store.json.

The store is written only by `dedup_news.py --commit-store`, after a verified publish
on the box. A brief built anywhere else, such as a laptop rebuild during a VPS outage,
never reaches it, so the box's next run treats those stories as new and can repeat
them. This feeds such a brief through the SAME dedup_news.commit_store():

  1. links   every <a href> in the brief's HTML: the stories that actually ran
  2. match   each link to its cluster in that run's dedup-<date>.json, by canonical
             URL (the cluster's primary or any merged_from URL)
  3. select  the run's own store entry for that cluster from store-delta-<date>.json,
             keyed by fp_key(primary title) exactly as dedup_news.py computed it
  4. commit  dedup_news.commit_store(date, retain_days, delta_path=<selected delta>)

Only stories that ran in the brief are stored, not the run's whole input. A link with
no cluster (nav links, Bank Indonesia release pages, Trading Economics) is reported and
skipped: the outlet feed never carries it, so the store has nothing to match it with.

No network. The dedup and store-delta files must come from the run that built the
brief (its build/ folder), because the store key is the outlet's own headline, which
the brief's English rewrite does not carry.

Usage:
    py scripts/seed_store.py --date 2026-12-19 --html <brief.html> --build <run>/build
    py scripts/seed_store.py ... --dry-run      # report only, store untouched
"""
from __future__ import annotations

import argparse
import json
import sys
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dedup_news as dn  # noqa: E402

for _stream in (sys.stdout, sys.stderr):  # cp1252 consoles choke on Indonesian text
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("http://", "https://")):
                self.hrefs.append(href)


def brief_links(html: str) -> list[str]:
    p = _Links()
    p.feed(html)
    return p.hrefs


def cluster_index(dedup: dict) -> dict[str, dict]:
    """canonical URL -> cluster, over every URL a cluster carries."""
    idx: dict[str, dict] = {}
    for c in dedup.get("clusters") or []:
        urls = list(c.get("merged_from") or [])
        urls.append((c.get("primary") or {}).get("url") or "")
        urls.extend(m.get("url") or "" for m in c.get("members") or [])
        for u in urls:
            cu = dn.canon_url(u)
            if cu:
                idx.setdefault(cu, c)
    return idx


def select_delta(html: str, dedup: dict, delta: dict) -> tuple[dict, list[str], list[str]]:
    """Return (selected entries keyed like the store, unmatched links, missing keys)."""
    idx = cluster_index(dedup)
    entries = delta.get("entries") or {}
    selected: dict[str, dict] = {}
    unmatched: list[str] = []
    missing: list[str] = []
    for href in brief_links(html):
        c = idx.get(dn.canon_url(href))
        if c is None:
            if href not in unmatched:
                unmatched.append(href)
            continue
        k = dn.fp_key(c["primary"]["title"])
        if k in entries:
            selected[k] = entries[k]
        elif k not in missing:
            missing.append(k)
    return selected, unmatched, missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", required=True, help="the brief's run date YYYY-MM-DD")
    ap.add_argument("--html", required=True, type=Path, help="the brief as it shipped")
    ap.add_argument("--build", required=True, type=Path,
                    help="that run's build/ folder (dedup-<date>.json, store-delta-<date>.json)")
    ap.add_argument("--retain-days", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="report only; store untouched")
    a = ap.parse_args(argv)

    dedup = dn.load_json(a.build / f"dedup-{a.date}.json")
    delta = dn.load_json(a.build / f"store-delta-{a.date}.json")
    if not dedup.get("clusters") or not delta.get("entries"):
        print(f"[seed] dedup-{a.date}.json or store-delta-{a.date}.json missing/empty "
              f"in {a.build}", file=sys.stderr)
        return 2
    if delta.get("date") != a.date or dedup.get("date") != a.date:
        print(f"[seed] date mismatch: --date {a.date}, dedup {dedup.get('date')}, "
              f"delta {delta.get('date')}", file=sys.stderr)
        return 2

    html = a.html.read_text(encoding="utf-8")
    selected, unmatched, missing = select_delta(html, dedup, delta)
    before = dn.load_store()["entries"]
    new = [k for k in selected if k not in before]

    print(f"[seed] {a.date}: {len(brief_links(html))} links -> {len(selected)} stories "
          f"({len(new)} new to the store, {len(selected) - len(new)} merged into "
          f"existing entries)")
    for href in unmatched:
        print(f"[seed]   no cluster, skipped: {href}")
    if missing:
        print(f"[seed] {len(missing)} matched cluster(s) had no store-delta entry: "
              f"{missing}", file=sys.stderr)
        return 2
    if a.dry_run or not selected:
        print("[seed] dry run: store untouched" if a.dry_run else "[seed] nothing to add")
        return 0

    dn.BUILD.mkdir(parents=True, exist_ok=True)
    seed_path = dn.BUILD / f"seed-delta-{a.date}.json"
    seed_path.write_text(json.dumps({"date": a.date, "entries": selected}, indent=2,
                                    ensure_ascii=False), encoding="utf-8")
    return dn.commit_store(a.date, a.retain_days, delta_path=seed_path)


if __name__ == "__main__":
    raise SystemExit(main())
