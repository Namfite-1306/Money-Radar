"""Research regressions: historical baseline, market alert evidence, calendar and retention."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from config import HISTORY_SESSIONS, KEEP_MARKET_SAMPLES_DAYS, KEEP_MARKET_WINDOWS_DAYS
from market_history import archive
import market_events as events
import market_monitor as monitor
from radar import VN, database
import retention
from trading_calendar import load, nth_after

PREFS = dict(symbols=["HPG"], min_net=1e9, min_ratio=.2, min_coverage=.6, enabled=False, revision=0)
START = datetime(2026, 11, 16, 9, 15, tzinfo=VN)


def samples(start, minutes=6, factor=1):
    return [((start+timedelta(minutes=i)).isoformat(), "HOSE", "HPG",
        (start+timedelta(minutes=i)).isoformat(), "s", 100+i, i*1_000_000_000*factor,
        i*800_000_000*factor, i*200_000_000*factor, 0) for i in range(minutes)]


class MarketPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.path = Path(self.tmp.name)/"market.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def store(self):
        return database(self.path)

    def history(self, db):
        current = START-timedelta(days=40); days = []
        while len(days) < 21:
            if current.weekday() < 5:
                days.append(current)
            current += timedelta(days=1)
        for day in days:
            monitor.save_samples(db, samples(day))
        return days

    def test_live_read_uses_twenty_prior_sessions_without_future_or_same_day(self):
        with self.store() as db:
            days = self.history(db)
            monitor.save_samples(db, samples(days[-1]+timedelta(days=5), factor=100))
            result = monitor.stored_windows(db, days[-1]+timedelta(minutes=6), days[-1].date().isoformat())
            self.assertEqual(result[-1]["history"], 20)
            self.assertEqual(result[-1]["relative_turnover"], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM market_windows").fetchone()[0], 0)

    def test_archived_baseline_survives_raw_deletion_and_restart(self):
        with self.store() as db:
            days = self.history(db)
            archive(db, days[-1]+timedelta(minutes=6))
            db.execute("DELETE FROM market_samples WHERE cutoff<?", (days[-1].date().isoformat(),))
        with self.store() as db:
            result = monitor.stored_windows(db, days[-1]+timedelta(minutes=6), days[-1].date().isoformat())
            self.assertEqual(result[-1]["history"], 20)
            self.assertEqual(result[-1]["relative_turnover"], 1)

    def test_one_board_archive_does_not_hide_another_boards_legacy_samples(self):
        previous = START-timedelta(days=3)
        with self.store() as db:
            for start in [previous, START]:
                monitor.save_samples(db, [tuple([item[0], "HNX"]+list(item[2:])) for item in samples(start)])
            row = monitor.windows(db.execute("SELECT * FROM market_samples WHERE cutoff<?", (START.date().isoformat(),)))[0]
            row["board"] = "HOSE"
            db.execute("INSERT INTO market_windows VALUES (?,?,?,?,?,?,?,?)",
                (row["day"], "HOSE", row["symbol"], row["slot"], monitor.VERSION, row["observed"], json.dumps(row), START.isoformat()))
            rows = monitor.stored_windows(db, START+timedelta(minutes=5))
            self.assertEqual(rows[-1]["history"], 1)

    def test_archive_is_incremental_but_can_rebuild(self):
        with self.store() as db:
            monitor.save_samples(db, samples(START))
            self.assertGreater(archive(db, START+timedelta(minutes=6)), 0)
            self.assertEqual(archive(db, START+timedelta(minutes=6)), 0)
            self.assertGreater(archive(db, START+timedelta(minutes=6), rebuild=True), 0)
            self.assertEqual(db.execute("SELECT count(*) FROM market_windows").fetchone()[0], 2)

    def test_disabled_telegram_does_not_disable_event_storage_and_evidence_is_frozen(self):
        now = START+timedelta(minutes=5, seconds=10)
        with self.store() as db:
            monitor.save_samples(db, samples(START)); archive(db, now)
            rows = monitor.stored_windows(db, now)
            self.assertEqual(events.persist(db, rows, PREFS, now), 1)
            identity, evidence = db.execute("SELECT id,evidence FROM market_events").fetchone()
            rows[0]["pressure"] *= 2
            self.assertEqual(events.persist(db, rows, PREFS, now), 0)
            self.assertEqual(db.execute("SELECT evidence FROM market_events WHERE id=?", (identity,)).fetchone()[0], evidence)
            self.assertEqual(db.execute("SELECT count(*) FROM market_notifications").fetchone()[0], 0)

    def test_future_prices_cannot_mature_an_outcome_early(self):
        with self.store() as db:
            monitor.save_samples(db, samples(START, minutes=21)); archive(db, START+timedelta(minutes=21))
            row = monitor.windows(db.execute("SELECT * FROM market_samples"))[0]
            early = events.outcome(db, row, "15m", START+timedelta(minutes=10), load(db))
            mature = events.outcome(db, row, "15m", START+timedelta(minutes=20), load(db))
            self.assertEqual(early["status"], "pending")
            self.assertEqual(mature["status"], "ready")
            self.assertAlmostEqual(mature["value"], 120/105-1)

    def test_outcome_survives_deleting_raw_samples(self):
        now = START+timedelta(minutes=21)
        with self.store() as db:
            monitor.save_samples(db, samples(START, minutes=21)); archive(db, now)
            row = monitor.stored_windows(db, now)[0]
            events.persist(db, [row], PREFS, now); events.evaluate(db, now)
            before = db.execute("SELECT raw_return FROM market_outcomes WHERE horizon='15m'").fetchone()[0]
            self.assertIsNotNone(before)
            db.execute("DELETE FROM market_samples"); db.execute("DELETE FROM market_windows")
            events.evaluate(db, now+timedelta(days=1))
            self.assertEqual(db.execute("SELECT raw_return FROM market_outcomes WHERE horizon='15m'").fetchone()[0], before)

    def test_missing_weekday_is_not_an_exchange_holiday(self):
        with self.store() as db:
            for day in ["2026-11-20", "2026-11-23", "2026-11-25", "2026-11-26"]:
                db.execute("INSERT INTO session_observations VALUES ('HOSE',?,'SSI')", (day,))
            self.assertEqual(nth_after(load(db), "HOSE", "2026-11-20"), (None, "2026-11-24"))
            db.execute("INSERT INTO trading_sessions VALUES ('HOSE','2026-11-24','closed','SSI confirmed fixture')")
            self.assertEqual(nth_after(load(db), "HOSE", "2026-11-20"), ("2026-11-26", None))
            db.execute("UPDATE trading_sessions SET status='open'")
            self.assertEqual(nth_after(load(db), "HOSE", "2026-11-20"), ("2026-11-25", None))

    def test_conflicting_calendar_evidence_is_unknown(self):
        with self.store() as db:
            db.execute("INSERT INTO session_observations VALUES ('HOSE','2026-11-24','SSI')")
            db.execute("INSERT INTO trading_sessions VALUES ('HOSE','2026-11-24','closed','fixture')")
            self.assertEqual(nth_after(load(db), "HOSE", "2026-11-23", 1), (None, "2026-11-24"))

    def test_retention_archives_before_deletion(self):
        now = START+timedelta(days=KEEP_MARKET_SAMPLES_DAYS+1)
        with self.store() as db:
            monitor.save_samples(db, samples(START))
        removed = retention.prune(now, self.store)
        self.assertEqual(removed["market_samples"], 6)
        with self.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM market_windows").fetchone()[0], 2)
        # Archived windows must cover the baseline: HISTORY_SESSIONS weekdays span ~7/5 calendar days each,
        # plus a margin for holidays. Raw samples only need to outlive an outage or rebuild.
        self.assertGreaterEqual(KEEP_MARKET_WINDOWS_DAYS, HISTORY_SESSIONS * 7 // 5 + 10)
        self.assertGreaterEqual(KEEP_MARKET_SAMPLES_DAYS, 7)
        self.assertLessEqual(KEEP_MARKET_SAMPLES_DAYS, KEEP_MARKET_WINDOWS_DAYS)

    def test_t3_unknown_calendar_has_no_made_up_return(self):
        with self.store() as db:
            row = dict(day="2026-11-20", board="HOSE", symbol="HPG", slot="09:20", price=100)
            result = events.outcome(db, row, "t3", datetime(2026,11,29,tzinfo=VN), {})
            self.assertEqual(result["status"], "calendar_unknown")
            self.assertIsNone(result["value"])

    def test_control_returns_are_from_non_alert_windows_known_before_detection(self):
        now = START+timedelta(minutes=20)
        with self.store() as db:
            previous = samples(START-timedelta(days=3), minutes=21)
            for i, item in enumerate(previous):
                item = list(item); item[7] = i*510_000_000; item[8] = i*490_000_000
                previous[i] = tuple(item)
            monitor.save_samples(db, previous)
            current = samples(START, minutes=21)
            current = [tuple(list(item[:5])+[300+i]+list(item[6:])) for i, item in enumerate(current)]
            monitor.save_samples(db, current); archive(db, now)
            row = next(r for r in monitor.stored_windows(db, now) if r["slot"] == "09:20")
            events.persist(db, [row], PREFS, now); events.evaluate(db, now)
            result = db.execute("SELECT * FROM market_outcomes WHERE horizon='15m'").fetchone()
            self.assertEqual(result["controls"], 1)
            self.assertAlmostEqual(result["control_return"], 120/105-1)
            self.assertAlmostEqual(result["raw_return"], 320/305-1)
            # The prior Friday's T+3 cannot yet be known on Monday morning.
            self.assertEqual(db.execute("SELECT controls FROM market_outcomes WHERE horizon='t3'").fetchone()[0], 0)
            self.assertAlmostEqual(events.summary(db)["horizons"]["15m"]["excess"]["mean"], 320/305-120/105)

    def test_sell_alert_uses_direction_aligned_return_and_marks_backfill(self):
        now = START+timedelta(minutes=21)
        with self.store() as db:
            monitor.save_samples(db, samples(START, minutes=21)); archive(db, now)
            row = monitor.stored_windows(db, now)[0]
            row.update(pressure=-3e9, pressure_ratio=-.6, buy_pressure=1e9, sell_pressure=4e9)
            events.persist(db, [row], PREFS, now); events.evaluate(db, now)
            event = db.execute("SELECT * FROM market_events").fetchone()
            self.assertEqual(event["retrospective"], 1)
            result = db.execute("SELECT * FROM market_outcomes WHERE horizon='15m'").fetchone()
            self.assertGreater(result["raw_return"], 0)
            self.assertLess(result["directed_return"], 0)
            self.assertEqual(json.loads(event["evidence"])["source"], "ssi")

    def test_no_new_tick_can_still_finalize_the_next_fresh_boundary(self):
        with self.store() as db:
            monitor.save_samples(db, samples(START))
            archive(db, START+timedelta(minutes=5))
            self.assertEqual(db.execute("SELECT count(*) FROM market_windows").fetchone()[0], 1)
            archive(db, START+timedelta(minutes=6))
            self.assertEqual(db.execute("SELECT count(*) FROM market_windows").fetchone()[0], 2)

    def test_t3_cannot_mature_before_close_even_with_future_daily_records(self):
        with self.store() as db:
            for day in ["2026-11-17", "2026-11-18", "2026-11-19"]:
                db.execute("INSERT INTO session_observations VALUES ('HOSE',?,'SSI')", (day,))
            db.execute("INSERT INTO daily_summaries VALUES ('2026-11-19','HOSE','HPG',0,0,1,?)", ('{"close":"120"}',))
            row = dict(day="2026-11-16", board="HOSE", symbol="HPG", slot="09:20", price=100)
            self.assertEqual(events.outcome(db, row, "t3", datetime(2026,11,19,14,0,tzinfo=VN), load(db))["status"], "pending")
            self.assertAlmostEqual(events.outcome(db, row, "t3", datetime(2026,11,19,15,0,tzinfo=VN), load(db))["value"], .2)

    def test_background_pipeline_persists_without_dashboard_or_telegram(self):
        with self.store() as db:
            monitor.save_samples(db, samples(START, minutes=21))
        now = START+timedelta(minutes=21)
        self.assertGreater(events.process(now, self.store)["new_events"], 0)
        self.assertEqual(events.process(now, self.store)["new_events"], 0)
        with self.store() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM workflow_runs WHERE name='market_events'").fetchone())
            self.assertGreater(events.summary(db)["events"], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM market_notifications").fetchone()[0], 0)

    def test_health_requires_both_detector_heartbeats(self):
        import health
        from events import init_store
        with self.store() as db:
            init_store(db)
            db.execute("INSERT INTO workflow_runs VALUES ('events',?,0,0)", (START.isoformat(),))
            self.assertIsNone(health.read(db)[2])
            earlier = (START-timedelta(minutes=10)).isoformat()
            db.execute("INSERT INTO workflow_runs VALUES ('market_events',?,0,0)", (earlier,))
            self.assertEqual(health.read(db)[2], earlier)


class MarketEvaluationHttpTests(unittest.TestCase):
    def test_read_only_endpoint_and_input_validation(self):
        from test_events import HttpSecurityTests
        helper = HttpSecurityTests(); helper.setUp()
        try:
            status, _, body = helper.request("/api/market-evaluation?board=HOSE&symbol=HPG&day=2026-11-16")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["events"], 0)
            for query in ["board=ALL", "day=2026-02-30", "symbol=%3Cscript%3E", "source=invalid", "day=x&day=y"]:
                self.assertEqual(helper.request("/api/market-evaluation?"+query)[0], 400)
        finally:
            helper.tearDown()
