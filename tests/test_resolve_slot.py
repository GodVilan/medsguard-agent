import datetime
from typing import Tuple, List

def resolve_slot(submission_dt: datetime.datetime, schedule_times: List[str]) -> Tuple[str, str, bool]:
    """
    Resolves the nearest schedule slot based on absolute time delta.
    Returns (scheduled_slot, slot_date_iso, is_equidistant)
    """
    if not schedule_times:
        raise ValueError("Schedule times cannot be empty")

    best_slot = None
    best_date = None
    min_diff = None
    is_equidistant = False

    # Normalize submission_dt to remove seconds/microseconds for exact minute matching if needed, 
    # but timedelta handles it fine. Actually we only care about absolute timedelta.
    
    submission_date = submission_dt.date()
    
    for slot_str in schedule_times:
        slot_time = datetime.datetime.strptime(slot_str, "%H:%M").time()
        
        # Construct candidates for yesterday, today, and tomorrow
        candidates = [
            datetime.datetime.combine(submission_date - datetime.timedelta(days=1), slot_time, tzinfo=submission_dt.tzinfo),
            datetime.datetime.combine(submission_date, slot_time, tzinfo=submission_dt.tzinfo),
            datetime.datetime.combine(submission_date + datetime.timedelta(days=1), slot_time, tzinfo=submission_dt.tzinfo),
        ]
        
        for candidate in candidates:
            diff = abs((candidate - submission_dt).total_seconds())
            if min_diff is None or diff < min_diff:
                min_diff = diff
                best_slot = slot_str
                best_date = candidate.date()
                is_equidistant = False
            elif diff == min_diff:
                if best_slot != slot_str:
                    is_equidistant = True

    return best_slot, best_date.isoformat(), is_equidistant

import unittest

class TestResolveSlot(unittest.TestCase):
    def test_backward_cross(self):
        # schedule 20:00, submit 00:30 -> resolves 20:00 previous day
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 5, 0, 30, tzinfo=tz)
        slot, date, equi = resolve_slot(dt, ["20:00"])
        self.assertEqual(slot, "20:00")
        self.assertEqual(date, "2026-07-04")
        self.assertFalse(equi)

    def test_forward_cross(self):
        # schedule 02:00/14:00, submit 23:45 -> resolves 02:00 next day
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 23, 45, tzinfo=tz)
        slot, date, equi = resolve_slot(dt, ["02:00", "14:00"])
        self.assertEqual(slot, "02:00")
        self.assertEqual(date, "2026-07-05")
        self.assertFalse(equi)

    def test_exact_equidistant(self):
        # schedule 08:00/20:00, submit 14:00 -> exactly 6 hours from both!
        # Wait! 14:00 is 6 hours from 08:00 and 6 hours from 20:00.
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 14, 0, tzinfo=tz)
        slot, date, equi = resolve_slot(dt, ["08:00", "20:00"])
        self.assertTrue(equi)

    def test_single_schedule(self):
        # single schedule near time
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 12, 0, tzinfo=tz)
        slot, date, equi = resolve_slot(dt, ["08:00"])
        self.assertEqual(slot, "08:00")
        self.assertEqual(date, "2026-07-04")
        self.assertFalse(equi)

    def test_empty_schedule(self):
        tz = datetime.timezone.utc
        dt = datetime.datetime(2026, 7, 4, 12, 0, tzinfo=tz)
        with self.assertRaises(ValueError):
            resolve_slot(dt, [])

if __name__ == '__main__':
    unittest.main()
