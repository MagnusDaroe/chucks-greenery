"""Tests for the camera side: config, slots, capture runs, watering photos, outbox.
No camera needed: FakeCamera stands in. Run with:  python3 -m unittest discover tests"""

import csv
import logging
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from greenery.common import outbox  # noqa: E402
from greenery.camera import framing, photos  # noqa: E402
from greenery.common.config import ConfigError, parse_config  # noqa: E402
from greenery.camera.fake_camera import FakeCamera  # noqa: E402
from greenery.common.history import WATERING_FIELDS, append_row  # noqa: E402
from greenery.camera.schedule import (latest_slot, latest_time_of_day, next_slot,  # noqa: E402
                                      next_time_of_day, window_containing)
from greenery.pi_status import build_status, status_path, write_status  # noqa: E402

logging.disable(logging.CRITICAL)  # keep test output clean


def config_dict(**overrides):
    data = {
        "pumps": [{"name": "p1", "pin": 27, "flow_ml_per_s": 28.2}],
        "plants": [{"name": "chili", "pump": "p1", "amount_ml": 100, "every": "2d", "at": "07:00"},
                   {"name": "basil", "pump": "p1", "amount_ml": 100, "every": "2d", "at": "08:00"}],
        "lamp": {"on": "06:00", "off": "18:00"},
        "cameras": [{"name": "cam1", "plants": ["chili"]}],
        "timelapse": {"every": "1h"},
        "health": {"at": ["08:00", "12:00", "16:00"]},
        "watering_photos": {"before": True, "after": "30m"},
    }
    data.update(overrides)
    return data


def D(hh, mm=0, day=13):
    return datetime(2026, 12, day, hh, mm)


class SlotTests(unittest.TestCase):
    def test_window_same_day(self):
        self.assertIsNone(window_containing(D(5, 59), time(6), time(18)))
        self.assertEqual(window_containing(D(6), time(6), time(18)), (D(6), D(18)))
        self.assertIsNone(window_containing(D(18), time(6), time(18)))

    def test_window_across_midnight(self):
        self.assertEqual(window_containing(D(23), time(22), time(6)), (D(22), D(6, day=14)))
        self.assertEqual(window_containing(D(2), time(22), time(6)), (D(22, day=12), D(6)))
        self.assertIsNone(window_containing(D(12), time(22), time(6)))

    def test_latest_slot(self):
        hour = timedelta(hours=1)
        self.assertEqual(latest_slot(D(8, 59), time(6), time(18), hour), D(8))
        self.assertEqual(latest_slot(D(6), time(6), time(18), hour), D(6))
        self.assertIsNone(latest_slot(D(19), time(6), time(18), hour))
        self.assertEqual(latest_slot(D(6, 25), time(6), time(18), timedelta(minutes=10)), D(6, 20))

    def test_latest_time_of_day_respects_lateness(self):
        times = (time(8), time(12))
        self.assertEqual(latest_time_of_day(D(8, 30), times, timedelta(hours=1)), D(8))
        self.assertIsNone(latest_time_of_day(D(9, 30), times, timedelta(hours=1)))
        self.assertIsNone(latest_time_of_day(D(7), times, timedelta(hours=1)))


class CameraConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = parse_config(config_dict())
        self.assertEqual(cfg.timelapse.photo.camera, "cam1")      # only camera is the default
        self.assertEqual(cfg.timelapse.photo.width, 4608)         # inherited from the camera
        self.assertIsNone(cfg.timelapse.window)                   # follows the lamp
        self.assertEqual(cfg.watering_photos.after, timedelta(minutes=30))
        self.assertEqual(cfg.warnings, ())

    def test_override_size(self):
        cfg = parse_config(config_dict(timelapse={"every": "1h", "width": 1920, "height": 1080}))
        self.assertEqual((cfg.timelapse.photo.width, cfg.timelapse.photo.height), (1920, 1080))
        self.assertEqual(cfg.health.photo.width, 4608)

    def test_errors(self):
        bad = [
            config_dict(cameras=[{"name": "cam1", "plants": ["nope"]}]),
            config_dict(timelapse={"camera": "cam9"}),
            config_dict(timelapse={"outside_lamp": "maybe"}),
            config_dict(lamp={"on": "06:00", "off": "06:00"}),
            config_dict(health={"at": []}),
            config_dict(cameras=[{"name": "cam1", "quality": 101}]),
        ]
        no_lamp = config_dict()
        del no_lamp["lamp"]
        bad.append(no_lamp)  # "skip" needs a lamp
        for data in bad:
            with self.assertRaises(ConfigError):
                parse_config(data)

    def test_warns_about_photos_in_the_dark(self):
        cfg = parse_config(config_dict(
            plants=[{"name": "chili", "pump": "p1", "amount_ml": 100, "every": "2d", "at": "05:00"}],
            health={"at": ["20:00"]}))
        self.assertEqual(len(cfg.warnings), 3)   # health 20:00, before 05:00, after 05:30
        self.assertTrue(any("health" in w for w in cfg.warnings))

    def test_lamp_is_on(self):
        lamp = parse_config(config_dict()).lamp
        self.assertTrue(lamp.is_on(D(6)))
        self.assertFalse(lamp.is_on(D(18)))
        night = parse_config(config_dict(lamp={"on": "20:00", "off": "08:00"})).lamp
        self.assertTrue(night.is_on(D(2)))
        self.assertFalse(night.is_on(D(12)))


try:
    import PIL  # noqa: F401  (installed with picamera2 on the Pi)
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


class FramingTests(unittest.TestCase):
    def test_output_size(self):
        self.assertEqual(framing.output_size(4608, 2592, None, 0), (4608, 2592))
        self.assertEqual(framing.output_size(4608, 2592, (0.4, 0, 0.47, 1), 0), (2166, 2592))
        self.assertEqual(framing.output_size(4608, 2592, (0.4, 0, 0.47, 1), 90), (2592, 2166))
        self.assertEqual(framing.output_size(4608, 2592, None, 270), (2592, 4608))

    def test_crop_box_stays_in_frame(self):
        self.assertEqual(framing.crop_box(100, 50, (0.5, 0.5, 0.5, 0.5)), (50, 25, 100, 50))

    def test_config(self):
        cfg = parse_config(config_dict(cameras=[{"name": "cam1", "crop": [0.4, 0, 0.47, 1], "rotate": 90}]))
        self.assertEqual(cfg.cameras["cam1"].crop, (0.4, 0.0, 0.47, 1.0))
        self.assertEqual(cfg.cameras["cam1"].rotate, 90)
        for bad in ([0.6, 0, 0.5, 1], [0, 0, 0, 1], [0, 0, 1], "middle"):
            with self.assertRaises(ConfigError, msg=bad):
                parse_config(config_dict(cameras=[{"name": "cam1", "crop": bad}]))
        with self.assertRaises(ConfigError):
            parse_config(config_dict(cameras=[{"name": "cam1", "rotate": 45}]))

    @unittest.skipUnless(HAVE_PIL, "Pillow not installed")
    def test_apply(self):
        from PIL import Image
        img = Image.new("RGB", (400, 200))
        img.putpixel((399, 0), (255, 0, 0))          # top-right corner marker
        out = framing.apply(img, (0.5, 0, 0.5, 1), 90)
        self.assertEqual(out.size, (200, 200))
        # cropped right half, rotated 90 clockwise: top-right moves to bottom-right
        self.assertEqual(out.getpixel((199, 199)), (255, 0, 0))


class CaptureRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.cfg = parse_config(config_dict())

    def tearDown(self):
        self.tmp.cleanup()

    def run_at(self, now, **camera_kwargs):
        def make(cam_cfg):
            return FakeCamera(cam_cfg, write_file=True, **camera_kwargs)
        return photos.run_captures(self.cfg, self.data, now, make)

    def rows(self, day=13):
        path = outbox.captures_csv(self.data, D(0, day=day))
        if not path.exists():
            return []
        with path.open() as f:
            return list(csv.DictReader(f))

    def test_timelapse_and_health_once_per_slot(self):
        self.assertEqual(self.run_at(D(8)), 2)          # timelapse 08:00 + health 08:00
        self.assertEqual(self.run_at(D(8, 1)), 0)       # already taken
        self.assertEqual(self.run_at(D(9)), 1)          # next timelapse slot only
        kinds = [r["kind"] for r in self.rows()]
        self.assertEqual(kinds, ["timelapse", "health", "timelapse"])
        self.assertEqual(len(list((outbox.outbox_dir(self.data) / "images").rglob("*.jpg"))), 3)

    def test_nothing_outside_lamp(self):
        self.assertEqual(self.run_at(D(19)), 0)
        self.assertEqual(self.rows(), [])

    def test_failed_photo_is_retried(self):
        self.assertEqual(self.run_at(D(9), fail=True), 0)
        self.assertEqual(self.run_at(D(9, 1)), 1)

    def test_dark_photo_is_flagged(self):
        self.run_at(D(9), brightness=2.0)
        self.assertEqual(self.rows()[0]["dark"], "1")

    def test_csv_records_settings(self):
        self.run_at(D(9))
        row = self.rows()[0]
        self.assertEqual(row["plants_in_view"], "chili")
        self.assertEqual(row["width"], "4608")
        self.assertTrue(row["file"].startswith("images/2026-12-13/cam1_timelapse_"))

    def test_csv_records_cropped_size(self):
        self.cfg = parse_config(config_dict(cameras=[{"name": "cam1", "crop": [0.4, 0, 0.47, 1]}]))
        self.run_at(D(9))
        row = self.rows()[0]
        self.assertEqual((row["width"], row["height"]), ("2166", "2592"))

    def test_dry_run_saves_nothing(self):
        photos.run_captures(self.cfg, self.data, D(9), lambda c: FakeCamera(c), dry_run=True)
        self.assertEqual(self.rows(), [])
        self.assertFalse((self.data / photos.STATE_FILE).exists())


class WateringPhotoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.cfg = parse_config(config_dict())
        self.chili, self.basil = self.cfg.plants
        self.ph = photos.WateringPhotographer(
            self.cfg, self.data, lambda c: FakeCamera(c, write_file=True))

    def tearDown(self):
        self.tmp.cleanup()

    def kinds(self):
        path = outbox.captures_csv(self.data, D(0))
        if not path.exists():
            return []
        with path.open() as f:
            return [(r["kind"], r["plant"]) for r in csv.DictReader(f)]

    def test_before_and_after(self):
        self.ph.before(self.chili, D(7))
        self.ph.schedule_after(self.chili, D(7))
        self.assertEqual(self.kinds(), [("before_watering", "chili")])
        state = photos.load_camera_state(self.data)
        self.assertEqual([(p.plant, p.due) for p in state.pending], [("chili", D(7, 30))])

        # capture.py picks the after photo up when it is due (plus the 07:00 timelapse)
        make = lambda c: FakeCamera(c, write_file=True)   # noqa: E731
        photos.run_captures(self.cfg, self.data, D(7, 29), make)
        self.assertNotIn(("after_watering", "chili"), self.kinds())
        photos.run_captures(self.cfg, self.data, D(7, 30), make)
        self.assertIn(("after_watering", "chili"), self.kinds())
        self.assertEqual(photos.load_camera_state(self.data).pending, [])

    def test_plant_not_in_view_gets_no_photos(self):
        self.ph.before(self.basil, D(8))
        self.ph.schedule_after(self.basil, D(8))
        self.assertEqual(self.kinds(), [])
        self.assertEqual(photos.load_camera_state(self.data).pending, [])

    def test_lamp_off_skips_before(self):
        self.ph.before(self.chili, D(5))
        self.assertEqual(self.kinds(), [])

    def test_stale_after_photo_is_dropped(self):
        self.ph.schedule_after(self.chili, D(7))
        photos.run_captures(self.cfg, self.data, D(9),
                            lambda c: FakeCamera(c, write_file=True))
        self.assertNotIn(("after_watering", "chili"), self.kinds())
        self.assertEqual(photos.load_camera_state(self.data).pending, [])

    def test_broken_camera_never_raises(self):
        ph = photos.WateringPhotographer(self.cfg, self.data, lambda c: FakeCamera(c, fail=True))
        ph.before(self.chili, D(7))   # must not raise


class OutboxTests(unittest.TestCase):
    def test_image_paths_are_unique_and_readable(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            p1 = outbox.image_path(data, D(8), "cam1", "before_watering", "The other plants")
            self.assertEqual(p1.name, "cam1_before-watering_the-other-plants_2026-12-13T08-00-00.jpg")
            p1.parent.mkdir(parents=True)
            p1.write_bytes(b"x")
            p2 = outbox.image_path(data, D(8), "cam1", "before_watering", "The other plants")
            self.assertNotEqual(p1, p2)

    def test_migrate_legacy_waterings(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            legacy = data / "waterings.csv"
            for ts in ["2026-12-08T18:00:00+01:00", "2026-12-13T11:30:00+01:00"]:
                append_row(legacy, WATERING_FIELDS, {"timestamp": ts, "plant": "chili",
                                                     "pump": "p1", "amount_ml": 100, "seconds": 3.5})
            self.assertEqual(outbox.migrate_legacy_waterings(data), 2)
            self.assertFalse(legacy.exists())
            self.assertTrue((data / "waterings.csv.migrated").exists())
            daily = sorted(p.name for p in (outbox.outbox_dir(data) / "telemetry" / "waterings").iterdir())
            self.assertEqual(daily, ["2026-12-08.csv", "2026-12-13.csv"])
            self.assertEqual(outbox.migrate_legacy_waterings(data), 0)   # idempotent


if __name__ == "__main__":
    unittest.main()


class NextPhotoTests(unittest.TestCase):
    def test_next_slot(self):
        six, eighteen, hour = time(6), time(18), timedelta(hours=1)
        self.assertEqual(next_slot(D(10, 20), six, eighteen, hour), D(11))
        self.assertEqual(next_slot(D(11), six, eighteen, hour), D(12))      # strictly after
        self.assertEqual(next_slot(D(17, 30), six, eighteen, hour), D(6, day=14))
        self.assertEqual(next_slot(D(3), six, eighteen, hour), D(6))
        self.assertEqual(next_slot(D(20), six, eighteen, hour), D(6, day=14))

    def test_next_time_of_day(self):
        at = (time(16), time(8), time(12))
        self.assertEqual(next_time_of_day(D(9), at), D(12))
        self.assertEqual(next_time_of_day(D(12), at), D(16))
        self.assertEqual(next_time_of_day(D(17), at), D(8, day=14))


class PiStatusTests(unittest.TestCase):
    def test_build_and_write(self):
        config = parse_config(config_dict())
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "state.json").write_text('{"last_watered": {"chili": "2026-12-12T07:00:00"}}')
            img = outbox.outbox_dir(data) / "images" / "2026-12-13"
            img.mkdir(parents=True)
            (img / "cam1_timelapse_2026-12-13T09-00-00.jpg").write_bytes(b"12345")
            s = build_status(config, data, D(10, 20))
            plants = {p["name"]: p for p in s["plants"]}
            self.assertTrue(plants["chili"]["next_due"].startswith("2026-12-14T07:00:00"))
            self.assertIsNone(plants["basil"]["last_watered"])
            self.assertEqual(plants["basil"]["every_hours"], 48)
            self.assertTrue(s["photos"]["next"]["timelapse"].startswith("2026-12-13T11:00:00"))
            self.assertTrue(s["photos"]["next"]["health"].startswith("2026-12-13T12:00:00"))
            self.assertEqual(s["outbox"], {"photos_waiting": 1, "bytes_waiting": 5})
            self.assertTrue(s["lamp"]["is_on"])
            self.assertIn("hostname", s["system"])

            write_status(config, data, D(10, 20))
            self.assertIn('"generated"', status_path(data).read_text())
            write_status(None, data, D(10, 20))      # broken input: logs, never raises
