"""Tests for watering and the shared config/state code. No hardware needed.
Run with:  python3 -m unittest discover tests"""

import csv
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from greenery.common.config import ConfigError, PlantConfig, parse_config, parse_duration  # noqa: E402
from greenery.common.history import log_watering  # noqa: E402
from greenery.watering.run import format_duration  # noqa: E402
from greenery.watering.schedule import is_due, next_due  # noqa: E402
from greenery.common.state import load_state, save_state  # noqa: E402


def plant(every="2d", at=None):
    return PlantConfig(name="chili", pump="p", amount_ml=100,
                       every=parse_duration(every), at=at)


class DurationTests(unittest.TestCase):
    def test_units(self):
        self.assertEqual(parse_duration("2d"), timedelta(days=2))
        self.assertEqual(parse_duration("6h"), timedelta(hours=6))
        self.assertEqual(parse_duration("1d12h"), timedelta(days=1, hours=12))

    def test_invalid(self):
        for bad in ["", "2", "2x", "d", "2d junk", "0h"]:
            with self.assertRaises(ConfigError, msg=bad):
                parse_duration(bad)


class FormatTests(unittest.TestCase):
    def test_format_duration(self):
        self.assertEqual(format_duration(timedelta(days=4, hours=19, minutes=31)), "4d 19h 31m")
        self.assertEqual(format_duration(timedelta(days=5)), "5d")
        self.assertEqual(format_duration(timedelta(seconds=30)), "0m")


class SchedulerTests(unittest.TestCase):
    now = datetime(2026, 12, 6, 10, 0)

    def test_never_watered_is_due(self):
        self.assertTrue(is_due(plant(), None, self.now))

    def test_never_watered_waits_for_at(self):
        self.assertFalse(is_due(plant(at=time(11, 0)), None, self.now))
        self.assertTrue(is_due(plant(at=time(7, 0)), None, self.now))

    def test_interval(self):
        last = self.now - timedelta(days=1)
        self.assertFalse(is_due(plant("2d"), last, self.now))
        self.assertTrue(is_due(plant("1d"), last, self.now))

    def test_at_snaps_late_catch_up_back_to_schedule(self):
        # Watered late at 23:00 (e.g. Pi was off); next one is still 07:00.
        last = datetime(2026, 12, 6, 23, 0)
        self.assertEqual(next_due(plant("2d", time(7, 0)), last, self.now),
                         datetime(2026, 12, 8, 7, 0))


class ConfigTests(unittest.TestCase):
    def base(self, **plant_overrides):
        p = {"name": "chili", "pump": "p1", "amount_ml": 100, "every": "2d"}
        p.update(plant_overrides)
        return {"pumps": [{"name": "p1", "pin": 27, "flow_ml_per_s": 12.5,
                           "max_runtime": 10}],
                "plants": [p]}

    def test_valid(self):
        cfg = parse_config(self.base(at="07:00"))
        self.assertAlmostEqual(cfg.seconds_for(cfg.plants[0]), 8.0)

    def test_unknown_pump(self):
        with self.assertRaises(ConfigError):
            parse_config(self.base(pump="nope"))

    def test_amount_exceeds_max_runtime(self):
        with self.assertRaises(ConfigError):
            parse_config(self.base(amount_ml=500))

    def test_at_requires_whole_days(self):
        with self.assertRaises(ConfigError):
            parse_config(self.base(every="6h", at="07:00"))


class StorageTests(unittest.TestCase):
    def test_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "state.json"
            self.assertEqual(load_state(path), {})
            state = {"chili": datetime(2026, 12, 6, 7, 0)}
            save_state(path, state)
            self.assertEqual(load_state(path), state)

    def test_csv_header_written_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "waterings.csv"
            for _ in range(2):
                log_watering(path, datetime(2026, 12, 6, 7, 0), "chili", "p1", 100, 8)
            with path.open() as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["plant"], "chili")


if __name__ == "__main__":
    unittest.main()
