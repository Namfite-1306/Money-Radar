"""Collector health assessment."""
from datetime import datetime, timedelta
import unittest

from health import assess, market_open
from radar import VN

MON_1000 = datetime(2026, 11, 9, 10, 0, tzinfo=VN)


def stamp(now, seconds):
    return (now - timedelta(seconds=seconds)).isoformat()


class HealthTests(unittest.TestCase):
    def test_outside_market_hours_everything_is_fine(self):
        for now in (datetime(2026, 11, 8, 10, 0, tzinfo=VN), datetime(2026, 11, 9, 8, 0, tzinfo=VN),
                    datetime(2026, 11, 9, 16, 0, tzinfo=VN)):
            self.assertFalse(market_open(now))
            self.assertEqual(assess(now, None, None, None), (True, []))

    def test_healthy_collector(self):
        ok, problems = assess(MON_1000, ("receiving", stamp(MON_1000, 10)), stamp(MON_1000, 30), stamp(MON_1000, 20))
        self.assertTrue(ok, problems)

    def test_missing_state_and_stale_feed_are_reported(self):
        self.assertFalse(assess(MON_1000, None, None, None)[0])
        ok, problems = assess(MON_1000, ("receiving", stamp(MON_1000, 400)), stamp(MON_1000, 30), stamp(MON_1000, 20))
        self.assertFalse(ok)
        self.assertIn("400", problems[0])

    def test_error_states_and_silent_data_and_detector(self):
        ok, problems = assess(MON_1000, ("auth_error", stamp(MON_1000, 5)), stamp(MON_1000, 1200), stamp(MON_1000, 900))
        self.assertFalse(ok)
        self.assertEqual(len(problems), 3)

    def test_no_data_complaint_in_the_first_half_hour(self):
        early = datetime(2026, 11, 9, 9, 10, tzinfo=VN)
        self.assertTrue(assess(early, ("connected", stamp(early, 5)), None, None)[0])


if __name__ == "__main__":
    unittest.main()
