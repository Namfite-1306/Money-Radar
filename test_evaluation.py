"""Cumulative evaluation, market adjustment and label export."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evaluation import cluster_bootstrap, cumulative, market_medians, summarize
from events import build_events, init_store, persist_events, review_event
from export_labels import COLUMNS, rows, write
from radar import database
from test_events import row


def window(day, symbol, rule, net, move):
    item = row(day, rule)
    item.update(symbol=symbol, net=net, ratio=net / 2_000_000_000, ai=None, severity=1.0 if rule else None,
                returns={"15m": move, "close": None, "t3": None},
                return_as_of={"15m": day + "T09:45", "close": None, "t3": None})
    return item


def history(sell=False):
    rows_ = []
    for index in range(1, 9):
        day = "2026-11-%02d" % index
        event_day = index >= 4
        rows_.append(window(day, "S0", event_day, -300_000_000 if sell else 300_000_000,
                            (-.03 if sell else .03) if event_day else .005))
        rows_ += [window(day, "S%d" % n, False, 0, .01) for n in range(1, 6)]
    return rows_


class EvaluationTests(unittest.TestCase):
    def test_market_median_needs_enough_windows(self):
        self.assertEqual(market_medians(history())["2026-11-05", "09:30", "15m"], .01)
        self.assertFalse(market_medians(history()[:4]))

    def test_buy_alerts_are_credited_for_rises_over_control_and_market(self):
        result = cumulative(history(), "ssi", last=10)["horizons"]["15m"]["all"]
        self.assertEqual(result["raw"]["n"], 5)
        self.assertAlmostEqual(result["raw"]["mean"], .03)
        self.assertAlmostEqual(result["control"]["mean"], .025)
        self.assertAlmostEqual(result["market"]["mean"], .02)
        self.assertEqual(result["raw"]["hit_rate"], 1)
        self.assertIsNotNone(result["raw"]["ci"])

    def test_sell_alerts_are_direction_aligned(self):
        result = cumulative(history(sell=True), "ssi", last=10)["horizons"]["15m"]["all"]
        self.assertAlmostEqual(result["raw"]["mean"], .03)
        self.assertEqual(result["raw"]["hit_rate"], 1)

    def test_ci_withheld_until_enough_sessions(self):
        self.assertIsNone(cluster_bootstrap({"a": [.1], "b": [.2]}))
        interval = cluster_bootstrap({str(i): [i / 100] for i in range(10)})
        self.assertLessEqual(interval[0], interval[1])
        self.assertEqual(interval, cluster_bootstrap({str(i): [i / 100] for i in range(10)}))
        self.assertIsNone(summarize([]))

    def test_top_k_limits_the_ranked_population(self):
        result = cumulative(history(), "ssi", last=10, top_k=0)["horizons"]["15m"]
        self.assertIsNone(result["top"]["raw"])
        self.assertEqual(result["all"]["raw"]["n"], 5)


class LabelExportTests(unittest.TestCase):
    def test_only_concluded_reviews_become_labels_and_stale_ones_are_flagged(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "labels.sqlite3"
            first, second = row("2026-11-10"), row("2026-11-10")
            second["symbol"] = "FPT"
            events = build_events([first, second], "2026-11-10", "ssi")
            with database(path) as db:
                init_store(db)
                persist_events(db, events)
            a, b = events
            with database(path) as db:
                review_event(db, a["id"], "reviewing", "", 0, a["fingerprint"])
            with database(path) as db:
                review_event(db, a["id"], "verified", "khớp bản tin", 1, a["fingerprint"])
            with database(path) as db:
                review_event(db, b["id"], "reviewing", "đang xem", 0, b["fingerprint"])
            with database(path) as db:
                self.assertEqual([r["label"] for r in rows(db)], [1])
                self.assertEqual(len(list(rows(db, all_states=True))), 2)
                record = next(rows(db))
                self.assertEqual(record["stale"], 0)
                db.execute("UPDATE radar_events SET fingerprint = 'changed' WHERE id = ?", (a["id"],))
                self.assertEqual(next(rows(db))["stale"], 1)
                out = Path(directory) / "out.csv"
                self.assertEqual(write(out, rows(db)), 1)
            with out.open(encoding="utf-8-sig", newline="") as handle:
                loaded = list(csv.DictReader(handle))
            self.assertEqual(list(loaded[0]), COLUMNS)
            self.assertEqual(loaded[0]["label"], "1")


if __name__ == "__main__":
    unittest.main()
