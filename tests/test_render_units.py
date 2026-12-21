"""deploy/: the units carry no account, setup.sh renders them, the docs agree.

The units used to pin one account (first `screener`, then `andrebenas77`) and a unit
whose User= does not exist fails at start with a bare 217/USER. These tests keep the
committed units placeholder-only, render them for a made-up account, and check that
setup.sh and the two runbooks install them through the renderer, never by `cp`.
"""
from __future__ import annotations

import contextlib
import io
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
sys.path.insert(0, str(DEPLOY))

import render_units  # noqa: E402

VALUES = {"USER": "deskops", "GROUP": "deskops", "HOME": "/home/deskops"}
UNITS = {"idx-brief.service", "idx-brief.timer",
         "idx-brief-watchdog.service", "idx-brief-watchdog.timer"}
REPO = "/home/deskops/indonesia-morning-news-brief"


class CommittedUnits(unittest.TestCase):
    def test_no_account_or_home_in_committed_units(self):
        for f in render_units.unit_files(DEPLOY):
            text = f.read_text(encoding="utf-8")
            body = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
            self.assertNotIn("/home/", body, f.name)
            for line in body.splitlines():
                if line.startswith(("User=", "Group=")):
                    self.assertRegex(line, r"^(User=@USER@|Group=@GROUP@)$", f.name)

    def test_services_use_the_placeholders(self):
        for name in ("idx-brief.service", "idx-brief-watchdog.service"):
            text = (DEPLOY / name).read_text(encoding="utf-8")
            self.assertIn("User=@USER@", text)
            self.assertIn("Group=@GROUP@", text)
            self.assertIn("WorkingDirectory=@HOME@/indonesia-morning-news-brief", text)
            self.assertIn("PATH=@HOME@/.local/bin:", text)


class Render(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp(prefix="units-"))

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def test_render_all_for_an_account(self):
        written = render_units.render_all(VALUES, self.out, DEPLOY)
        self.assertEqual({p.name for p in written}, UNITS)
        brief = (self.out / "idx-brief.service").read_text(encoding="utf-8")
        self.assertIn("User=deskops\n", brief)
        self.assertIn("Group=deskops\n", brief)
        self.assertIn(f"WorkingDirectory={REPO}\n", brief)
        self.assertIn("Environment=PATH=/home/deskops/.local/bin:/usr/local/bin:/usr/bin:/bin",
                      brief)
        self.assertIn(f"ExecStart=/bin/bash {REPO}/scripts/run_brief.sh --trigger timer", brief)
        watchdog = (self.out / "idx-brief-watchdog.service").read_text(encoding="utf-8")
        self.assertIn(f"ExecStart=/usr/bin/python3 {REPO}/scripts/check_published.py --notify",
                      watchdog)
        for p in written:
            raw = p.read_bytes()
            self.assertNotIn(b"\r", raw, p.name)               # a CRLF unit fails to parse
            self.assertIsNone(re.search(rb"@[A-Z_]+@", raw), p.name)
        # timers have nothing to render and come out unchanged
        self.assertEqual((self.out / "idx-brief.timer").read_text(encoding="utf-8"),
                         (DEPLOY / "idx-brief.timer").read_text(encoding="utf-8"))

    def test_bad_values_refused(self):
        for bad in ({**VALUES, "USER": "Desk Ops"}, {**VALUES, "USER": "root;rm"},
                    {**VALUES, "HOME": "/home/desk ops"}, {**VALUES, "HOME": "home/deskops"},
                    {**VALUES, "HOME": "/"}, {**VALUES, "HOME": "/home/%u"}):
            with self.assertRaises(render_units.RenderError, msg=str(bad)):
                render_units.render_all(bad, self.out, DEPLOY)

    def test_unknown_placeholder_refused(self):
        with self.assertRaises(render_units.RenderError):
            render_units.render_text("User=@USER@\nX=@NOPE@\n", VALUES)

    def test_cli(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(render_units.main(
                ["--out", str(self.out), "--user", "deskops", "--group", "deskops",
                 "--home", "/home/deskops/"]), 0)
        self.assertIn(f"WorkingDirectory={REPO}\n",
                      (self.out / "idx-brief.service").read_text(encoding="utf-8"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(render_units.main(
                ["--out", str(self.out), "--user", "x y", "--group", "g", "--home", "/h"]), 2)


class SetupAndDocs(unittest.TestCase):
    def test_setup_installs_through_the_renderer(self):
        sh = (DEPLOY / "setup.sh").read_text(encoding="utf-8")
        self.assertIn('python3 "$DEST/deploy/render_units.py"', sh)
        self.assertIn('--user "$(id -un)" --group "$(id -gn)" --home "$HOME"', sh)
        self.assertIn("--units-only", sh)
        self.assertIn("--enable", sh)
        self.assertRegex(sh, r"EUID -eq 0 \]\]; then[\s\S]{0,400}?exit 1")
        self.assertNotRegex(sh, r"\bcp\b[^\n]*deploy/idx-brief")
        self.assertNotIn("/home/screener", sh)
        self.assertNotIn("/home/andrebenas77", sh)

    def test_setup_parses(self):
        # Pass the resolved path: on Windows a bare "bash" makes CreateProcess pick
        # System32\bash.exe, the WSL launcher, even when Git Bash is first on PATH.
        bash = shutil.which("bash")
        if not bash or subprocess.run([bash, "-c", "true"], capture_output=True).returncode:
            self.skipTest("no working bash")
        r = subprocess.run([bash, "-n", (DEPLOY / "setup.sh").as_posix()],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_runbooks_never_cp_units(self):
        for name in ("VPS-SETUP.md", "BIZNET-RECOVERY.md"):
            text = (DEPLOY / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"sudo cp [^\n]*\.(service|timer)", name)
            self.assertNotIn("/home/andrebenas77", text, name)
            self.assertIn("--units-only --enable", text, name)

    def test_cache_dir_agrees_across_env_files(self):
        rec = (DEPLOY / "BIZNET-RECOVERY.md").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'"\$HOME/\.cache/sectors"', rec)), 1)   # C2
        self.assertIn('SECTORS_CACHE_DIR=$HOME/.cache/sectors" | sudo tee -a', rec)  # B3
        self.assertNotIn(".sectors-cache", rec)
        vps = (DEPLOY / "VPS-SETUP.md").read_text(encoding="utf-8")
        self.assertEqual(vps.count("SECTORS_CACHE_DIR=/home/<user>/.cache/sectors"), 2)


if __name__ == "__main__":
    unittest.main()
