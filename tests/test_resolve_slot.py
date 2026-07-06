import datetime
from typing import Tuple, List

import os
import sys

# Add scripts directory to path to import process_log
scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".agents", "skills", "medication_tracker", "scripts"))
sys.path.insert(0, scripts_dir)
from process_log import resolve_slot

import unittest

class TestResolveSlot(unittest.TestCase):
    def test_backward_cross(self):
        # schedule 20:00, submit 00:30 -> resolves 20:00 previous day
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 5, 0, 30, tzinfo=tz)
        slot, date = resolve_slot(dt, ["20:00"])
        self.assertEqual(slot, "20:00")
        self.assertEqual(date, "2026-07-04")

    def test_forward_cross_non_retrospective(self):
        # non-retrospective (default): schedule 02:00/14:00, submit 23:45 -> resolves 02:00 next day
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 23, 45, tzinfo=tz)
        slot, date = resolve_slot(dt, ["02:00", "14:00"])
        self.assertEqual(slot, "02:00")
        self.assertEqual(date, "2026-07-05")

    def test_retrospective_no_forward_cross(self):
        # retrospective: schedule 08:00, submit 22:00 -> resolves 08:00 TODAY, NOT tomorrow
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 22, 0, tzinfo=tz)
        slot, date = resolve_slot(dt, ["08:00"], is_retrospective=True)
        self.assertEqual(slot, "08:00")
        self.assertEqual(date, "2026-07-04")

    def test_exact_equidistant(self):
        # schedule 08:00/20:00, submit 14:00 -> exactly 6 hours from both!
        # With the simplified logic, it just returns whichever it found first (min_diff strictly less).
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 14, 0, tzinfo=tz)
        slot, date = resolve_slot(dt, ["08:00", "20:00"])
        self.assertEqual(slot, "08:00")

    def test_single_schedule(self):
        # single schedule near time
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 12, 0, tzinfo=tz)
        slot, date = resolve_slot(dt, ["08:00"])
        self.assertEqual(slot, "08:00")
        self.assertEqual(date, "2026-07-04")

    def test_empty_schedule(self):
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 12, 0, tzinfo=tz)
        with self.assertRaises(ValueError):
            resolve_slot(dt, [])

if __name__ == '__main__':
    unittest.main()
