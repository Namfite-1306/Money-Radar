"""Retention keeps recent data and the long-lived negotiated-deal frames."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import retention
from config import KEEP_MARKET_SAMPLES_DAYS
from radar import VN, database

NOW = datetime(2026, 11, 20, 18, 0, tzinfo=VN)   # Friday evening


def day(offset):
    return (NOW.date() - timedelta(days=offset)).isoformat()


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "retention.sqlite3"
        with database(self.path) as db:
            for offset in (0, 2, 4, 30):
                db.execute("INSERT INTO market_samples VALUES (?, 'HOSE', 'HPG', ?, 's', 1, 1, 0, 0, 0)",
                           (day(offset) + "T09:30:00+07:00", day(offset) + "T09:30:00+07:00"))
            for offset in (1, 20, 200):
                for kind in ("trade", "room", "put"):
                    db.execute("INSERT INTO stream_events VALUES (?, 'HOSE', 'HPG', ?, ?, ?)",
                               (day(offset), kind, day(offset) + "T09:30:00+07:00", "{}"))

    def tearDown(self):
        self.tmp.cleanup()

    def store(self):
        return database(self.path)

    def rows(self, sql):
        with database(self.path) as db:
            return [tuple(r) for r in db.execute(sql)]

    def test_old_rows_go_and_recent_ones_stay(self):
        removed = retention.prune(NOW, self.store, keep_samples=3)
        self.assertEqual(removed, {"market_samples": 2, "stream_events": 4, "stream_put": 1})
        self.assertEqual([r[0][:10] for r in self.rows("SELECT cutoff FROM market_samples ORDER BY cutoff")],
                         [day(2), day(0)])
        left = self.rows("SELECT day, kind FROM stream_events ORDER BY day DESC, kind")
        self.assertIn((day(1), "trade"), left)
        self.assertIn((day(20), "put"), left)          # negotiated deals are kept much longer
        self.assertNotIn((day(20), "trade"), left)
        self.assertNotIn((day(200), "put"), left)

    def test_second_run_is_a_no_op(self):
        retention.prune(NOW, self.store)
        self.assertEqual(sum(retention.prune(NOW, self.store).values()), 0)

    def test_batches_cover_more_rows_than_one_batch(self):
        original = retention.BATCH
        retention.BATCH = 1
        try:
            self.assertEqual(retention.prune(NOW, self.store, keep_samples=3)["market_samples"], 2)
        finally:
            retention.BATCH = original

    def test_only_runs_outside_market_hours(self):
        self.assertIsNone(retention.maintain_once(datetime(2026, 11, 20, 10, 0, tzinfo=VN), self.store))
        # 4 expired trade/room frames + 1 expired deal frame, plus the 30-day-old sample if the policy drops it.
        expected = 5 + (1 if 30 > KEEP_MARKET_SAMPLES_DAYS else 0)
        self.assertEqual(sum(retention.maintain_once(NOW, self.store).values()), expected)
        self.assertIsNotNone(retention.maintain_once(datetime(2026, 11, 21, 10, 0, tzinfo=VN), self.store))


if __name__ == "__main__":
    unittest.main()
