"""Tests for the server: pulling (real rsync, a local folder stands in for the Pi)
and the website. Run with:  python3 -m unittest discover tests"""

import dataclasses
import json
import logging
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from greenery.common.config import ConfigError  # noqa: E402
from greenery.common import system  # noqa: E402
from greenery.server import archive, health, pull, web  # noqa: E402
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
            self.assertIn("Sun 13 Dec, 09:00", page)
            self.assertIn("The other plants", page)
            self.assertIn("Nothing pulled from the Pi yet", page)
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


NOW = datetime(2026, 12, 13, 10, 0)


def pi_status_json(generated: datetime) -> dict:
    return {
        "generated": generated.isoformat(),
        "version": {"commit": "abc1234", "date": "2026-12-13T09:00:00+01:00", "subject": "config"},
        "plants": [{"name": "chili", "pump": "pump1", "amount_ml": 250, "every_hours": 120,
                    "at": "07:00", "last_watered": None, "next_due": "2026-12-13T09:30:00"},
                   {"name": "The other plants", "pump": "pump2", "amount_ml": 150,
                    "every_hours": 96, "at": "08:00", "last_watered": "2026-12-13T09:00:00",
                    "next_due": "2026-12-17T08:00:00"}],
        "lamp": {"on": "06:00", "off": "18:00", "is_on": True},
        "photos": {"last": {}, "next": {"timelapse": "2026-12-13T11:00:00",
                                        "health": "2026-12-13T12:00:00"},
                   "pending_after_watering": [{"plant": "The other plants",
                                               "due": "2026-12-13T09:30:00"}]},
        "outbox": {"photos_waiting": 3, "bytes_waiting": 3 * 600_000},
        "warnings": [],
        "system": {"hostname": "escraftpi", "uptime_s": 7200, "cpu_percent": 12.0, "cores": 4,
                   "load": [0.1, 0.2, 0.3], "mem_total": 4 << 30, "mem_used": 1 << 30,
                   "swap_total": 0, "swap_used": 0, "disk_path": "/", "disk_total": 32 << 30,
                   "disk_used": 8 << 30,
                   "temperatures": [{"chip": "cpu_thermal", "label": "temp1", "celsius": 48.5}]},
    }


class PiStatusAndWateringsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.s = settings_for(self.root, self.root / "pi-repo")
        a = self.s.archive_dir
        img = a / "images" / "2026-12-13"
        img.mkdir(parents=True)
        for name in ["cam1_before-watering_the-other-plants_2026-12-13T08-59-58.jpg",
                     "cam1_after-watering_the-other-plants_2026-12-13T09-30-00.jpg",
                     "cam1_before-watering_chili_2026-12-13T07-00-00.jpg",   # other plant
                     "cam1_after-watering_the-other-plants_2026-12-13T13-30-00.jpg"]:  # too late
            (img / name).write_bytes(b"x")
        tel = a / "telemetry" / "waterings"
        tel.mkdir(parents=True)
        (tel / "2026-12-04.csv").write_text(
            "timestamp,plant,pump,amount_ml,seconds\n2026-12-04T08:00:01+01:00,The other plants,pump2,150,5.3\n")
        (tel / "2026-12-13.csv").write_text(
            "timestamp,plant,pump,amount_ml,seconds\n"
            "2026-12-13T09:00:00+01:00,The other plants,pump2,150,5.3\n"
            "garbage,row\n")
        (a / "status").mkdir()
        (a / "status" / "pi.json").write_text(json.dumps(pi_status_json(NOW - timedelta(minutes=5))))

    def tearDown(self):
        self.tmp.cleanup()

    def test_waterings_and_photo_matching(self):
        history = archive.waterings(self.s.archive_dir)
        self.assertEqual([(w.when, w.amount_ml) for w in history],
                         [(datetime(2026, 12, 4, 8, 0, 1), 150.0), (datetime(2026, 12, 13, 9, 0), 150.0)])
        before, after = archive.watering_photos(self.s.archive_dir, history[-1])
        self.assertEqual(before.taken, datetime(2026, 12, 13, 8, 59, 58))
        self.assertEqual(after.taken, datetime(2026, 12, 13, 9, 30))
        self.assertEqual(archive.watering_photos(self.s.archive_dir, history[0]), (None, None))

    def test_waterings_page(self):
        page = web.render_waterings(self.s, NOW)
        self.assertIn("<td>The other plants</td><td>150 ml</td><td>300 ml</td><td>9.0 days</td>", page)
        self.assertIn("cam1_after-watering_the-other-plants_2026-12-13T09-30-00.jpg", page)
        self.assertNotIn("T13-30-00", page)
        self.assertIn("<td>Fri 04 Dec 08:00</td><td>The other plants</td><td>150 ml</td>", page)  # no photos: a line
        self.assertEqual(page.count('class="pair open"'), 1)
        self.assertIn("week of 07 Dec: 150 ml (1 watering)", page)
        self.assertIn("week of 30 Nov: 150 ml (1 watering)", page)
        self.assertIn("week of 23 Nov: 0 ml (0 waterings)", page)
        empty = settings_for(self.root / "other", Path("/x"))
        self.assertIn("No waterings pulled", web.render_waterings(empty, NOW))

    def test_latest_shows_next_watering(self):
        page = web.render_page(self.s, self.root / "data", NOW)
        self.assertIn("<strong>due now</strong>", page)              # chili, 09:30 < 10:00
        self.assertIn("Thu 17 Dec 08:00 (in 3 days)", page)
        self.assertIn("150 ml every 4 days at 08:00", page)
        self.assertNotIn("The Pi last reported", page)               # fresh: nothing to say
        stale = web.render_page(self.s, self.root / "data", NOW + timedelta(hours=2))
        self.assertIn("The Pi last reported", stale)

    def test_system_page_with_pi(self):
        pi = archive.pi_status(self.s.archive_dir)
        info = system.gather(self.root, cpu_interval=0)
        page = web.render_system(self.s, info, pi, NOW)
        for text in ("escraftpi", "48 °C", '<div class="big">3</div>', "abc1234", "06:00–", "SD card",
                     "after watering (The other plants)", "timelapse: Sun 11:00"):
            self.assertIn(text, page)
        self.assertNotIn("No report from the Pi", page)
        stale = web.render_system(self.s, info, pi, NOW + timedelta(hours=2))
        self.assertIn("No report from the Pi", stale)
        self.assertEqual(archive.pi_status(self.root / "nothing"), {})


COUNTS_CSV = """photo,taken,camera,kind,leaves,fruit,leaf_area_pct,model,counted
2026-12-05/a.jpg,2026-12-05T08:00:00,cam1,timelapse,70,0,15.00,r002-aaaa1111,x
2026-12-05/b.jpg,2026-12-05T09:00:00,cam1,timelapse,74,1,15.50,r002-aaaa1111,x
2026-12-12/c.jpg,2026-12-12T06:00:00,cam1,timelapse,,,,r002-aaaa1111,x
2026-12-12/d.jpg,2026-12-12T08:00:00,cam1,timelapse,80,1,17.00,r002-aaaa1111,x
2026-12-12/e.jpg,2026-12-12T09:00:00,cam1,health,90,2,18.00,r002-aaaa1111,x
2026-12-12/f.jpg,2026-12-12T10:00:00,cam1,timelapse,82,1,17.20,r002-aaaa1111,x
"""


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.csv = self.root / "counts.csv"
        self.csv.write_text(COUNTS_CSV)
        base = settings_for(self.root, self.root / "pi-repo")
        self.s = dataclasses.replace(base, vision_counts=self.csv)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _chart_data(page: str) -> list[dict]:
        import html
        import re
        return json.loads(html.unescape(re.search(r'data-days="([^"]*)"', page).group(1)))

    def test_daily_median_skips_dark_photos(self):
        days = health.daily(health.load_counts(self.csv))
        self.assertEqual([d.day.day for d in days], [5, 12])
        last = days[-1]
        self.assertEqual((last.leaves, last.low, last.high, last.fruit, last.photos), (82, 80, 90, 1, 3))
        self.assertEqual(days[0].leaves, 72)

    def test_card_on_main_page(self):
        page = web.render_page(self.s, self.root / "data", datetime(2026, 12, 12, 11, 0))
        self.assertIn("Plant health", page)
        self.assertIn('<div class="n">82</div>', page)                 # the newest photo, 10:00
        self.assertIn('<div class="n">+10</div><div class="l">leaves in 7 days', page)   # 82 vs 72
        self.assertIn('<span class="muted">round 002', page)
        days = self._chart_data(page)                                  # what the hover box shows
        self.assertEqual({k: days[-1][k] for k in ("day", "n", "lo", "hi", "photos", "fruit", "area")},
                         {"day": "Sat 12 Dec", "n": 82, "lo": 80, "hi": 90, "photos": 3, "fruit": 1, "area": 17.2})
        self.assertNotIn("leaves estimated", page)                     # no calibration file yet
        self.assertIn("Chuck-vision", page)                            # the switch (off until clicked)

    def test_estimate_from_test_set(self):
        cal = {"model": "r002-aaaa1111", "photos": 7,
               "leaves": {"factor": 1.5, "low": 1.25, "high": 1.75, "reliable": True}}
        (self.root / "calibration.json").write_text(json.dumps(cal))
        page = web.render_page(self.s, self.root / "data", datetime(2026, 12, 12, 11, 0))
        self.assertIn('title="102-144"><div class="n">≈ 123</div><div class="l">leaves estimated', page)  # 82 × 1.5
        self.assertIn("the model finds 67 % of the leaves", page)        # on hover
        self.assertIn("estimate × 1.50", page)
        self.assertEqual({k: self._chart_data(page)[-1][k] for k in ("e", "elo", "ehi")},
                         {"e": 123, "elo": 102, "ehi": 144})
        self.assertIn('class="estline"', page)
        cal["model"] = "r001-old"                                      # made for another model: not used
        (self.root / "calibration.json").write_text(json.dumps(cal))
        self.assertNotIn("leaves estimated", web.render_page(self.s, self.root / "data", datetime(2026, 12, 12, 11, 0)))

    def test_outlines(self):
        out = self.root / "outlines" / "2026-12-12"
        out.mkdir(parents=True)
        (self.root / "outlines" / "classes.json").write_text('["fruit", "leaf"]')
        (out / "d.txt").write_text("1 0.1 0.1 0.3 0.1 0.3 0.3\n0 0.5 0.5 0.6 0.5 0.6 0.6\nbad line\n")
        got = health.outlines(self.csv, "2026-12-12/d.jpg")
        self.assertEqual(got, {"leaf": ["0.1000,0.1000 0.3000,0.1000 0.3000,0.3000"],
                               "fruit": ["0.5000,0.5000 0.6000,0.5000 0.6000,0.6000"]})
        self.assertIsNone(health.outlines(self.csv, "2026-12-12/missing.jpg"))
        self.assertIsNone(health.outlines(self.csv, "../counts.jpg"))         # no escaping the folder

    def test_recount_in_progress_and_missing_file(self):
        self.csv.write_text(COUNTS_CSV + "2026-12-12/g.jpg,2026-12-12T11:00:00,cam1,timelapse,95,1,18,r003-bbbb2222,y\n")
        page = web.render_page(self.s, self.root / "data", datetime(2026, 12, 12, 12, 0))
        self.assertIn("Recounting with a newly promoted model", page)
        self.csv.unlink()
        self.assertIn("No leaf counts yet", web.render_page(self.s, self.root / "data", NOW))
        off = settings_for(self.root, self.root / "pi-repo")           # [vision] not configured
        self.assertNotIn("Plant health", web.render_page(off, self.root / "data", NOW))

    def test_model_label(self):
        self.assertEqual(health.model_label("r003-1a2b3c4d"), "round 003")
        self.assertEqual(health.model_label("medium_opensource-4e19fc5d"), "medium_opensource")


class GrowthTests(unittest.TestCase):
    SQUARE = [(0.1, 0.1), (0.3, 0.1), (0.3, 0.3), (0.1, 0.3)]          # 4 % of the photo

    def test_area_histogram_and_median(self):
        self.assertAlmostEqual(health.polygon_area(self.SQUARE), 4.0)
        tiny = [(0.5, 0.5), (0.52, 0.5), (0.52, 0.52), (0.5, 0.52)]       # 0.04 %
        hist = health.size_histogram([[self.SQUARE, tiny], [tiny]])        # 2 photos
        self.assertEqual(hist[1], 1.0)                                     # 0.0354-0.05 %: 2 leaves / 2 photos
        self.assertEqual(hist[-1], 0.5)                                    # 4 % → the last bin
        self.assertAlmostEqual(health.median_size([[self.SQUARE, tiny], [tiny]]), 0.04)

    def test_coverage_centre_and_changes(self):
        cover = health.coverage([[self.SQUARE], []], w=10, h=10)           # 1 of 2 photos
        self.assertEqual(cover[1][1], 0.5)
        self.assertEqual(cover[5][5], 0.0)
        self.assertEqual(sum(v > 0 for row in cover for v in row), 4)      # cells 1-2 × 1-2
        cx, cy = health.centre(cover)
        self.assertAlmostEqual(cx, 0.2); self.assertAlmostEqual(cy, 0.2)
        right = [(0.6, 0.1), (0.9, 0.1), (0.9, 0.4), (0.6, 0.4)]
        new, gone = health.changes(health.coverage([[right]], 20, 20), health.coverage([[self.SQUARE]], 20, 20))
        self.assertTrue(new[5][15]); self.assertFalse(new[4][4])
        self.assertTrue(gone[4][4])
        speck = [[False] * 5 for _ in range(5)]; speck[2][2] = True
        self.assertFalse(any(map(any, health.drop_specks(speck))))

    def test_growth_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "outlines").mkdir()
            (root / "outlines" / "classes.json").write_text('["fruit", "leaf"]')
            rows = []
            for day, x in (("2026-12-05", 0.1), ("2026-12-12", 0.5)):
                (root / "outlines" / day).mkdir()
                for hour in (10, 12):
                    name = f"cam1_timelapse_{day}T{hour}-00-00"
                    pts = [(x, .1), (x + .3, .1), (x + .3, .4), (x, .4)]
                    (root / "outlines" / day / f"{name}.txt").write_text(
                        "1 " + " ".join(f"{a} {b}" for a, b in pts) + "\n")
                    rows.append(f"{day}/{name}.jpg,{day}T{hour}:00:00,cam1,timelapse,1,0,9,m-1,x")
            (root / "counts.csv").write_text("photo,taken,camera,kind,leaves,fruit,leaf_area_pct,model,counted\n"
                                             + "\n".join(rows) + "\n")
            s = dataclasses.replace(settings_for(root, root / "pi"), vision_counts=root / "counts.csv")
            page = web.render_growth(s, None)
            self.assertIn("Sat 12 Dec", page)
            self.assertIn('<option value="2026-12-05" selected>', page)    # a week earlier
            self.assertIn("right", page)                                   # the square moved right
            self.assertIn('class="new" d="M', page)
            self.assertIn("/images/2026-12-12/cam1_timelapse_2026-12-12T12-00-00.jpg", page)   # noon backdrop
            self.assertIsNone(web.render_growth(s, "2026-12-12"))          # can't compare a day with itself
            self.assertIsNone(web.render_growth(s, "garbage"))
            off = settings_for(root, root / "pi")
            self.assertIn("Turn on leaf counting", web.render_growth(off, None))


class TimelapsePageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.s = settings_for(self.root, self.root / "pi-repo")
        img = self.s.archive_dir / "images"
        for day, hours in [("2026-12-11", [8, 9]), ("2026-12-12", [6, 7, 8]), ("2026-12-13", [6])]:
            (img / day).mkdir(parents=True)
            for h in hours:
                (img / day / f"cam1_timelapse_{day}T{h:02d}-00-00.jpg").write_bytes(b"x")
        (img / "2026-12-13" / "cam1_health_2026-12-13T08-00-00.jpg").write_bytes(b"x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_days_and_frames(self):
        self.assertEqual(archive.days_with_photos(self.s.archive_dir, "timelapse"),
                         ["2026-12-11", "2026-12-12", "2026-12-13"])
        frames = archive.photos_on(self.s.archive_dir, "2026-12-12", "timelapse")
        self.assertEqual([f.taken.hour for f in frames], [6, 7, 8])
        self.assertEqual(archive.photos_on(self.s.archive_dir, "../etc"), [])

    def test_default_is_newest_day(self):
        page = web.render_timelapse(self.s, None)
        self.assertIn("Sunday 13 December 2026", page)
        self.assertIn('"time": "06:00"', page)
        self.assertNotIn("health", page)          # only timelapse frames

    def test_day_navigation(self):
        page = web.render_timelapse(self.s, "2026-12-12")
        self.assertIn('href="/timelapse?day=2026-12-11"', page)
        self.assertIn('href="/timelapse?day=2026-12-13"', page)
        self.assertEqual(page.count('"src"'), 3)

    def test_bad_and_empty_days(self):
        self.assertIsNone(web.render_timelapse(self.s, "not-a-day"))
        self.assertIsNone(web.render_timelapse(self.s, "2026-13-45"))
        self.assertIn("No timelapse photos on this day", web.render_timelapse(self.s, "2026-01-01"))
        empty = settings_for(self.root / "nothing", self.root)
        self.assertIn("No timelapse photos pulled yet", web.render_timelapse(empty, None))


class SystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.proc, self.sys = root / "proc", root / "sys"
        self.proc.mkdir()
        (self.proc / "stat").write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3\n")
        (self.proc / "meminfo").write_text(
            "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 400 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
        (self.proc / "loadavg").write_text("0.50 0.40 0.30 1/100 123\n")
        (self.proc / "uptime").write_text("3700.5 1000.0\n")
        hw = self.sys / "class" / "hwmon"
        for name, temps in [("hwmon0", {"name": "coretemp", "temp1_input": "45000",
                                        "temp1_label": "Package id 0", "temp2_input": "0"}),
                            ("hwmon1", {"name": "nvme", "temp1_input": "33850"})]:
            (hw / name).mkdir(parents=True)
            for f, v in temps.items():
                (hw / name / f).write_text(v + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_gather(self):
        info = system.gather(Path(self.tmp.name), proc=self.proc, sys_dir=self.sys, cpu_interval=0)
        self.assertEqual(info.load, (0.5, 0.4, 0.3))
        self.assertEqual((info.mem_total, info.mem_used), (1000 * 1024, 600 * 1024))
        self.assertEqual(info.uptime_s, 3700.5)
        self.assertIsNone(info.cpu_percent)       # same sample twice: no change measurable
        self.assertEqual([(t.chip, t.label, t.celsius) for t in info.temperatures],
                         [("coretemp", "Package id 0", 45.0), ("nvme", "temp1", 33.9)])
        self.assertIsNotNone(info.disk_total)
        page = web.render_system(settings_for(Path(self.tmp.name), Path("/x")), info, {},
                                 datetime.now())
        self.assertIn("Package id 0", page)
        self.assertIn("1 h 1 min", page)
        self.assertIn("No status from the Pi yet", page)
        self.assertEqual(system.from_dict(json.loads(json.dumps(dataclasses.asdict(info)))), info)

    def test_thermal_zone_fallback(self):
        zone = self.sys / "class" / "thermal" / "thermal_zone0"
        zone.mkdir(parents=True)
        (zone / "type").write_text("cpu-thermal\n")
        (zone / "temp").write_text("51234\n")
        shutil.rmtree(self.sys / "class" / "hwmon")
        self.assertEqual([(t.chip, t.celsius) for t in system.temperatures(self.sys)],
                         [("cpu-thermal", 51.2)])

    def test_real_machine(self):
        info = system.gather(Path("/"), cpu_interval=0.05)   # whatever this Linux box has
        self.assertTrue(info.hostname)


class SettingsTests(unittest.TestCase):
    def test_repo_server_toml_is_valid(self):
        # Only that it loads: its values are yours to change without breaking tests.
        load_server_settings(Path(__file__).resolve().parent.parent / "config" / "server.toml",
                             Path("/tmp/data"))

    def test_remote_paths(self):
        s = ServerSettings(pi_host="pi.example", pi_user="me", pi_repo="/home/me/repo/",
                           archive_dir=Path("/x"), web_host="0.0.0.0", web_port=8080)
        self.assertEqual(s.remote(s.pi_outbox), "me@pi.example:/home/me/repo/data/outbox")

    def test_bad_port(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "server.toml"
            p.write_text('[pi]\nhost="h"\nuser="u"\nrepo="/r"\n[web]\nport=99999\n')
            with self.assertRaises(ConfigError):
                load_server_settings(p, Path(d))


if __name__ == "__main__":
    unittest.main()
