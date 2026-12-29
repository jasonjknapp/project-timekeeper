"""Integration checks run in an isolated home with no real permissions or windows."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from timekeeper import config, poller

ROOT = Path(__file__).resolve().parent


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "data"
        self.run_tt("init")
        self.run_tt(
            "configure",
            "project",
            "art",
            "--display",
            "Art & Design",
            "--short",
            "AD",
            "--path",
            str(ROOT),
        )

    def run_tt(self, *args):
        return subprocess.check_output(
            [sys.executable, str(ROOT / "tt"), *args],
            cwd=ROOT,
            env=dict(os.environ, PROJECT_TIMEKEEPER_HOME=str(self.home)),
            text=True,
        )

    def test_switch(self):
        self.run_tt("init")
        self.run_tt("configure", "project", "music", "--display", "Music")
        self.run_tt("here")
        self.assertEqual(
            json.loads(self.run_tt("status", "--json"))["running"]["client"], "art"
        )
        self.run_tt("start", "music")
        self.assertEqual(
            json.loads(self.run_tt("status", "--json"))["running"]["client"], "music"
        )
        self.run_tt("stop")
        self.assertIsNone(json.loads(self.run_tt("status", "--json"))["running"])

    def test_goal_and_backfill(self):
        self.run_tt(
            "configure",
            "target",
            "art",
            "--from",
            "2024-01-01",
            "--hours",
            "2.5",
            "--kind",
            "commitment",
        )
        self.run_tt("add", "art", "10:00-11:30", "--date", "2024-01-02", "-m", "Sketch")
        self.run_tt("add", "art", "10:30-11:00", "--date", "2024-01-02")
        art = json.loads(self.run_tt("week", "--date", "2024-01-02", "--json"))[
            "clients"
        ]["art"]
        self.assertEqual((art["billable_hours"], art["target_hours"]), (1.5, 2.5))
        self.assertIn("Sketch", self.run_tt("log", "--date", "2024-01-02"))

    def test_boundary(self):
        self.run_tt("add", "art", "23:30-00:45", "--date", "2023-12-31")
        for date, hours in [("2023-12-31", 0.5), ("2024-01-01", 0.75)]:
            self.assertEqual(
                json.loads(self.run_tt("week", "--date", date, "--json"))["clients"][
                    "art"
                ]["billable_hours"],
                hours,
            )

    def test_timer_across_week(self):
        for day, kind, clock in [
            ("2024-03-31", "start", "23:25"),
            ("2024-04-01", "stop", "00:20"),
        ]:
            with (self.home / f"events-{day[:7]}.jsonl").open("a") as f:
                import datetime

                t = datetime.datetime.fromisoformat(day + "T" + clock).astimezone()
                print(
                    json.dumps(
                        dict(t=t.isoformat(), kind=kind, src="manual", client="art")
                    ),
                    file=f,
                )
        self.assertAlmostEqual(
            json.loads(self.run_tt("week", "--date", "2024-04-01", "--json"))[
                "clients"
            ]["art"]["billable_hours"],
            0.333,
            places=3,
        )

    def test_plugin_and_dashboard(self):
        folder = self.home / "Plugin Folder"
        folder.mkdir()
        for _ in range(2):
            plugin = Path(self.run_tt("plugin", str(folder)).strip())
        output = subprocess.check_output([str(plugin)], text=True)
        self.assertIn("Art & Design: 0.00", output)
        self.assertIn("param1=start param2=art", output)
        self.assertFalse(list(self.home.glob("events-*")))
        self.assertIn(
            "Art &amp; Design",
            Path(self.run_tt("dashboard", "--no-open").strip()).read_text(),
        )

    def test_capture(self):
        cfg = config.Config(
            {"clients": {"art": {"web": {"title_keywords": ["canvas"]}}}}, {}
        )
        with (
            patch.object(poller, "hid_idle_seconds", return_value=10),
            patch.object(
                poller, "_osa", side_effect=[("Editor", None), ("Canvas secret", None)]
            ),
            patch("timekeeper.events.append") as record,
        ):
            poller.capture(cfg)
            record.assert_called_once_with(
                dict(src="poller", kind="front", matched=True, client="art")
            )
        with (
            patch.object(poller, "hid_idle_seconds", return_value=500),
            patch.object(poller, "_osa") as osa,
        ):
            poller.capture(cfg)
            osa.assert_not_called()
