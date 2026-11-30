"""stock-report must be cheap: one symbol, no dashboard rebuild, no writes."""
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app
import collect_ssi
import market_monitor as monitor
from events import init_store
from market_store import save_catalog
from radar import database
from test_monitor import START, trade


def blocked(*args, **kwargs):
    raise AssertionError("the heavy dashboard/flow pipeline must not run for a stock report")


class StockReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "report.sqlite3"
        with database(self.path) as db:
            save_catalog(db, START.date().isoformat(), {"HOSE": [{"symbol": "HPG", "stockType": "Stock"},
                                                                   {"symbol": "FPT", "stockType": "Stock"}]})
        with database(self.path) as db:
            init_store(db)
        feed = collect_ssi.Feed({"HPG": "HOSE", "FPT": "HOSE"})
        for i in range(9):
            for symbol, step in (("HPG", 100), ("FPT", 50)):
                frame = trade(START + timedelta(minutes=i), 25000 if i == 0 else 25100, (i + 1) * step)
                frame["topic"], frame["data"]["s"], frame["data"]["q"] = "trade." + symbol, symbol, step
                feed.ingest(frame, START.date())
        with patch.object(collect_ssi, "database", lambda: database(self.path)):
            feed.flush("receiving")
        self.patches = [patch.object(app, "database", lambda: database(self.path)),
                        patch.object(app, "dashboard", blocked), patch.object(app, "ssi", blocked)]
        for p in self.patches:
            p.start()
        app.seed_cache.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def tables(self):
        with database(self.path) as db:
            return {name: db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
                    for name in ("radar_events", "event_audit", "market_notifications", "monitor_preferences")}

    def test_report_uses_only_the_requested_symbol_and_never_the_dashboard(self):
        result = app.stock_monitor("ssi", None, "HPG")
        self.assertEqual(result["day"], START.date().isoformat())
        self.assertEqual([r["symbol"] for r in result["stocks"]], ["HPG"])
        self.assertEqual(result["stocks"][0]["slot"], "09:24")        # newest window, not the first
        self.assertEqual(app.stock_monitor("ssi", None, "NOPE")["stocks"], [])

    def test_symbol_filter_gives_the_same_window_as_the_full_scan(self):
        with database(self.path) as db:
            everyone = monitor.stored_windows(db, None, START.date().isoformat())
            alone = monitor.stored_windows(db, None, START.date().isoformat(), "HPG")
        self.assertEqual(alone, [r for r in everyone if r["symbol"] == "HPG"])
        self.assertEqual({r["symbol"] for r in alone}, {"HPG"})

    def test_requested_day_falls_back_to_the_newest_session(self):
        self.assertEqual(app.stock_monitor("ssi", "2020-01-01", "HPG")["day"], START.date().isoformat())
        self.assertEqual(app.stock_monitor("ssi", START.date().isoformat(), "HPG")["day"], START.date().isoformat())
        with database(self.path) as db:
            self.assertEqual(app.known_day(db, "2026-11-16"), "2026-11-16")
            self.assertEqual(app.known_day(db, "2026-11-17"), "2026-11-16")

    def test_an_empty_store_gives_an_empty_report_instead_of_an_error(self):
        with database(self.path) as db:
            db.execute("DELETE FROM market_samples")
        result = app.stock_monitor("ssi", None, "HPG")
        self.assertEqual(result["stocks"], [])
        with database(self.path) as db:
            report = monitor.stock_report(db, "HPG", result, True)
        self.assertIsNone(report["current"])
        self.assertNotIn("explanation", report)

    def test_building_a_report_writes_nothing(self):
        before = self.tables()
        with database(self.path) as db:
            monitor.stock_report(db, "HPG", app.stock_monitor("ssi", None, "HPG"), True)
        self.assertEqual(self.tables(), before)
        self.assertEqual(before["radar_events"], 0)

    def test_demo_report_filters_the_simulation_to_the_symbol(self):
        from offline_lab import DEMO_DAY, demo_store, demo_windows
        result = app.stock_monitor("demo", None, "HPG")
        with demo_store() as db:
            expected = max(demo_windows(db, DEMO_DAY, "HPG"), key=lambda r:r["slot"])
        self.assertEqual(result["day"], DEMO_DAY)
        self.assertEqual(result["stocks"], [expected])
        self.assertEqual(app.stock_monitor("demo", None, "NOPE")["stocks"], [])

    def test_query_plans_use_the_indexes(self):
        with database(self.path) as db:
            plan = " ".join(r[3] for r in db.execute(
                "EXPLAIN QUERY PLAN SELECT day,payload FROM daily_summaries WHERE symbol=? AND day<=? "
                "ORDER BY day DESC LIMIT 1", ("HPG", "9999")))
            self.assertIn("daily_summaries_symbol", plan)
            for table, column in app.SESSION_TABLES:
                plan = " ".join(r[3] for r in db.execute(
                    "EXPLAIN QUERY PLAN SELECT 1 FROM {0} WHERE {1} >= ? AND {1} < ? LIMIT 1".format(table, column),
                    ("a", "b")))
                self.assertIn("SEARCH", plan, table)


class FreshCloneTests(unittest.TestCase):
    def test_demo_dashboard_works_with_an_empty_database(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fresh.sqlite3"
            with patch.object(app, "database", lambda: database(path)), patch.object(app, "DB", path):
                app.seed_cache.clear()
                payload = app.dashboard("demo", None, "ALL")
                app.seed_cache.clear()
        self.assertEqual(payload["state"], "demo")
        self.assertTrue(payload["rows"])
        self.assertTrue(payload["monitor"]["stocks"])
        self.assertEqual(len(payload["monitor"]["catalog"]),4)
        self.assertTrue(payload["events"])


class OpenOnTheNewestSessionTests(unittest.TestCase):
    """Opening the page picks the newest session that has intraday data, not a newer end-of-day-only date."""

    def test_default_day_prefers_intraday_over_a_newer_end_of_day_only_date(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "open.sqlite3"
            with database(path) as db:
                save_catalog(db, "2026-11-16", {"HOSE": [{"symbol": "HPG", "stockType": "Stock"}]})
                for i in range(9):
                    at = (START + timedelta(minutes=i)).isoformat()
                    db.execute("INSERT INTO market_samples VALUES (?,?,?,?,?,?,?,?,?,?)",
                               (at, "HOSE", "HPG", at, "s", 25000.0 + i, (i + 1) * 1_000_000_000,
                                (i + 1) * 600_000_000, (i + 1) * 200_000_000, 0))
                db.execute("INSERT INTO daily_summaries VALUES ('2026-11-20','HOSE','HPG',1,1,1,'{}')")
            with patch.object(app, "database", lambda: database(path)), patch.object(app, "DB", path),                     patch.object(app, "ssi", lambda: ([], "waiting", None)):
                payload = app.dashboard("ssi", None)
                explicit = app.dashboard("ssi", "2026-11-20")
                with database(path) as db:
                    self.assertEqual(app.known_day(db, None), "2026-11-16")
        self.assertEqual(payload["day"], "2026-11-16")
        self.assertTrue(payload["monitor"]["stocks"])
        self.assertIn("2026-11-20", payload["days"])               # still selectable
        self.assertEqual(explicit["day"], "2026-11-20")            # an explicit choice is respected


class StockReportHttpTests(unittest.TestCase):
    def test_endpoint_validates_input_and_skips_the_dashboard(self):
        from test_events import HttpSecurityTests
        helper = HttpSecurityTests()
        helper.setUp()
        try:
            with database(helper.path) as db:
                save_catalog(db, "2026-11-16", {"HOSE": [{"symbol": "HPG", "stockType": "Stock"}]})
            with patch.object(app, "dashboard", blocked):
                status, _, body = helper.request("/api/stock-report?symbol=HPG&source=ssi")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["symbol"], "HPG")
                for query in ("symbol=%3Cscript%3E", "symbol=HPG&source=evil", "symbol=HPG&day=20261116",
                              "symbol=HPG&day=2026-13-40", "symbol=HPG&x=1"):
                    self.assertEqual(helper.request("/api/stock-report?" + query)[0], 400, query)
        finally:
            helper.tearDown()


if __name__ == "__main__":
    unittest.main()
