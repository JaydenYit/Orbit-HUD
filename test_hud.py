"""Regression tests for the compact widget and monitor placement."""
import tempfile
import time
import unittest
from pathlib import Path

from hud import summary
from placement import WorkArea, load_position, save_position
from providers.model import Meter, Reading


class TestSummary(unittest.TestCase):
    def test_lowest_available_window_and_expiry(self):
        now = time.time()
        reading = Reading((
            Meter('5 hour', 90, now - 1, now - 120),
            Meter('7 day', 40, now + 3600, now - 120),
            Meter('Other', 55, now + 300, now - 120),
        ))
        self.assertEqual(summary(reading, now)[:2], (45, 'Other'))
        self.assertEqual(summary(reading, now + 300)[:2], (60, '7 day'))
        self.assertIsNone(summary(reading, now + 3600))
        self.assertIsNone(summary(Reading(), now))

    def test_pinned_window_does_not_switch_after_expiry(self):
        now = time.time()
        reading = Reading((Meter('5 hour', 20, now + 60, now),
                           Meter('7 day', 75, now + 500, now)))
        self.assertEqual(summary(reading, now)[0], 25)
        self.assertEqual(summary(reading, now, '5 hour')[0], 80)
        self.assertIsNone(summary(reading, now + 60, '5 hour'))
        self.assertIsNone(summary(reading, now, 'Weekly'))
        self.assertEqual(summary(reading, now + 60, '7 day')[0], 25)

    def test_zero_remaining_is_a_valid_reading(self):
        now = time.time()
        reading = Reading((Meter('Weekly', 100, now + 1000, now),))
        self.assertEqual(summary(reading, now)[0], 0)


class TestPlacement(unittest.TestCase):
    def test_left_display_and_inward_panel(self):
        area = WorkArea(-1920, 0, 0, 1020, 120)
        x, y = area.fit(-1914, 1000, 105, 282, snap=18)
        self.assertEqual((x, y), (-1920, 738))
        self.assertEqual(area.panel(x, y, 105, 282, 405, 556, 8), (-1807, 464))

    def test_right_display_and_disconnected_monitor(self):
        area = WorkArea(0, 0, 1920, 1032)
        self.assertEqual(area.fit(-1920, 290, 84, 226), (0, 290))
        self.assertEqual(area.fit(1824, 10, 84, 226, snap=18), (1836, 0))
        self.assertEqual(area.panel(1836, 0, 84, 226, 324, 445, 6), (1506, 0))
        self.assertEqual(area.fit(900, 450, 84, 226, snap=18), (900, 450))

    def test_top_panel_stays_below_strip_and_inside_both_displays(self):
        primary = WorkArea(0, 0, 1920, 1032)
        self.assertEqual(primary.panel(908, 0, 226, 84, 324, 445, 6, horizontal=True),
                         (859, 90))
        self.assertEqual(primary.panel(1694, 0, 226, 84, 324, 445, 6, horizontal=True),
                         (1596, 90))
        left = WorkArea(-1920, 0, 0, 1020, 120)
        self.assertEqual(left.panel(-1892, 0, 282, 105, 405, 556, 8, horizontal=True),
                         (-1920, 113))

    def test_position_round_trip_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'settings' / 'position.json'
            self.assertIsNone(load_position(path))
            save_position(path, -1920, 290)
            self.assertEqual(load_position(path), (-1920, 290))
            path.write_text('{"x":true,"y":0}')
            self.assertIsNone(load_position(path))
            path.write_text('{')
            self.assertIsNone(load_position(path))
