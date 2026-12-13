"""Tests for the server: pulling (real rsync, a local folder stands in for the Pi)
and the website. Run with:  python3 -m unittest discover tests"""

import logging
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from greenery.common.config import ConfigError  # noqa: E402
from greenery.server import archive, pull, web  # noqa: E402
from greenery.server.settings import ServerSettings, load_server_settings  # noqa: E402

logging.disable(logging.CRITICAL)
TODAY = date(2026, 12, 13)


def fake_pi(root: Path) -> Path:
    """A Pi repo with an outbox: photos, a half-written photo, CSVs of several days."""
    outbox = root / "pi-repo" / "data" / "outbox"
    img = outbox / "images"
    for day, name in [("2026-12-12", "cam1_timelapse_2026-12-12T17-00-00.jpg"),
                      ("2026-12-13", "cam1_timelapse_2026-12-13T08-00-00.jpg"),
                      ("2026-12-13", "cam1_before-watering_chili_2026-12-13T09-00-00.jpg")]:
        (img / day).mkdir(parents=True, exist_ok=True)
        (img / day / name).write_bytes(b"jpeg")
    (img / "2026-12-13" / "cam1_health_2026-12-13T09-30-00.jpg.tmp").write_bytes(b"half")
    tel = outbox / "telemetry" / "waterings"
    tel.mkdir(parents=True)
    for day in ("2026-12-10", "2026-12-12", "2026-12-13"):
        (tel / f"{day}.csv").write_text(
            f"timestamp,plant,pump,amount_ml,seconds\n{day}T07:00:00+01:00,chili,pump1,250,8.87\n")
    return root / "pi-repo"


def settings_for(root: Path, pi_repo: Path) -> ServerSettings:
    return ServerSettings(pi_host="", pi_user="", pi_repo=str(pi_repo),
                          archive_dir=root / "archive", web_host="127.0.0.1", web_port=0)


@unittest.skipUnless(shutil.which("rsync"), "rsync not installed")
class PullTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pi = fake_pi(self.root)
        self.s = settings_for(self.root, self.pi)
        self.outbox = self.pi / "data" / "outbox"
        self.arc = self.s.archive_dir

    def tearDown(self):
        self.tmp.cleanup()

    def test_moves_photos_and_old_csvs_copies_recent(self):
        result = pull.pull(self.s, TODAY)
        self.assertEqual(result["images"], 3)
        # photos: in the archive, gone from the Pi (except the half-written one)
        self.assertEqual(len(list((self.arc / "images").rglob("*.jpg"))), 3)
        self.assertEqual([p.name for p in (self.outbox / "images").rglob("*")],
                         ["2026-12-13", "cam1_health_2026-12-13T09-30-00.jpg.tmp"])
        self.assertFalse(list((self.arc / "images").rglob("*.tmp")))
        # empty day folder on the Pi cleaned up
        self.assertFalse((self.outbox / "images" / "2026-12-12").exists())
        # CSVs: all in the archive; only today's + yesterday's still on the Pi
        tel = "telemetry/waterings"
        self.assertEqual(sorted(p.name for p in (self.arc / tel).iterdir()),
                         ["2026-12-10.csv", "2026-12-12.csv", "2026-12-13.csv"])
        self.assertEqual(sorted(p.name for p in (self.outbox / tel).iterdir()),
                         ["2026-12-12.csv", "2026-12-13.csv"])

    def test_recent_csv_grows_and_is_moved_later(self):
        pull.pull(self.s, TODAY)
        today_csv = self.outbox / "telemetry" / "waterings" / "2026-12-13.csv"
        with today_csv.open("a") as f:
            f.write("2026-12-13T12:00:00+01:00,basil,pump2,150,5.3\n")
        pull.pull(self.s, TODAY)
        arc_csv = self.arc / "telemetry" / "waterings" / "2026-12-13.csv"
        self.assertIn("basil", arc_csv.read_text())          # update copied
        # two days later the file is finished: moved off the Pi, archive keeps it
        pull.pull(self.s, date(2026, 12, 15))
        self.assertFalse(today_csv.exists())
        self.assertIn("basil", arc_csv.read_text())

    def test_finished_photo_pulled_next_time(self):
        pull.pull(self.s, TODAY)
        tmp = self.outbox / "images" / "2026-12-13" / "cam1_health_2026-12-13T09-30-00.jpg.tmp"
        tmp.rename(tmp.with_name(tmp.name.removesuffix(".tmp")))
        self.assertEqual(pull.pull(self.s, TODAY)["images"], 1)

    def test_missing_outbox_is_a_clear_error(self):
        s = settings_for(self.root, self.root / "nowhere")
        with self.assertRaises(pull.PullError):
            pull.pull(s, TODAY)


class ArchiveAndWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.s = settings_for(self.root, self.root / "pi-repo")
        img = self.s.archive_dir / "images"
        for day, name in [("2026-12-12", "cam1_timelapse_2026-12-12T17-00-00.jpg"),
                          ("2026-12-13", "cam1_timelapse_2026-12-13T08-00-00.jpg"),
                          ("2026-12-13", "cam1_before-watering_the-other-plants_2026-12-13T09-00-00.jpg")]:
            (img / day).mkdir(parents=True, exist_ok=True)
            (img / day / name).write_bytes(name.encode())
        tel = self.s.archive_dir / "telemetry" / "waterings"
        tel.mkdir(parents=True)
        (tel / "2026-12-13.csv").write_text(
            "timestamp,plant,pump,amount_ml,seconds\n2026-12-13T09:00:00+01:00,The other plants,pump2,150,5.3\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_latest_photo(self):
        p = archive.latest_photo(self.s.archive_dir)
        self.assertEqual((p.kind, p.plant, p.taken), ("before-watering", "the-other-plants",
                                                      datetime(2026, 12, 13, 9, 0)))
        t = archive.latest_photo(self.s.archive_dir, kind="timelapse")
        self.assertEqual(t.taken, datetime(2026, 12, 13, 8, 0))
        self.assertIsNone(archive.latest_photo(self.root / "empty"))

    def test_website(self):
        server = web.make_server(self.s, self.root / "data", host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            page = urllib.request.urlopen(base + "/").read().decode()
            self.assertIn("Sunday 13 December 2026, 09:00", page)
            self.assertIn("The other plants", page)
            self.assertIn("No successful pull", page)
            latest = urllib.request.urlopen(base + "/latest.jpg").read()
            self.assertTrue(latest.startswith(b"cam1_before-watering"))
            old = urllib.request.urlopen(
                base + "/images/2026-12-12/cam1_timelapse_2026-12-12T17-00-00.jpg").read()
            self.assertTrue(old.startswith(b"cam1_timelapse"))
            for bad in ("/images/../../etc/passwd.jpg", "/images/%2e%2e/telemetry/x.jpg", "/nope"):
                with self.assertRaises(urllib.error.HTTPError, msg=bad) as cm:
                    urllib.request.urlopen(base + bad)
                self.assertEqual(cm.exception.code, 404)
                cm.exception.close()
        finally:
            server.shutdown()
            server.server_close()


class SettingsTests(unittest.TestCase):
    def test_repo_server_toml_is_valid(self):
        s = load_server_settings(Path(__file__).resolve().parent.parent / "config" / "server.toml",
                                 Path("/tmp/data"))
        self.assertEqual(s.ssh_target, "escraftpi@escraftpi")
        self.assertEqual(s.archive_dir, Path("/tmp/data/archive"))
        self.assertEqual(s.remote(s.pi_outbox), "escraftpi@escraftpi:/home/escraftpi/chucks-greenery/data/outbox")

    def test_bad_port(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "server.toml"
            p.write_text('[pi]\nhost="h"\nuser="u"\nrepo="/r"\n[web]\nport=99999\n')
            with self.assertRaises(ConfigError):
                load_server_settings(p, Path(d))


if __name__ == "__main__":
    unittest.main()
