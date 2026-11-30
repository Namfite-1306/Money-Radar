import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collect_ssi
import app
from analysis_tools import comparison, confluence_signal, divergence_signal, enrich, market_dip_absorption, room_status
from config import dynamic_whale_threshold
import telegram_alerts
from app import dashboard
from check_ssi import normalize
from market_store import save_catalog, save_indexes
from models import isolation_scores, score_sessions
from radar import Snapshot, VN, annotate, database, flow_windows, save_batch, stored_snapshots

START = datetime(2025, 9, 1, 9, 15, tzinfo=VN)
def frame(kind, at, **fields):
    return {"topic": f"{kind}.HPG", "data": {"s": "HPG", "t": at.strftime("%Y/%m/%d %H:%M:%S"), **fields}}


class RadarTests(unittest.TestCase):
    def test_ssi_joins_topics_and_discards_windows_with_missing_ticks(self):
        feed = collect_ssi.Feed({"HPG": "HOSE"})
        day = START.date()
        self.assertFalse(feed.ingest(frame("room", START, bv=None, sv=0), day))
        feed.ingest(frame("trade", START, p=25000, q=100, v=100), day)
        self.assertFalse(feed.pending)
        feed.ingest(frame("room", START, bv=1000, sv=500, cr=2000), day)
        end = START + timedelta(minutes=15)
        feed.ingest(frame("trade", end, p=25000, q=100, v=200), day)
        feed.ingest(frame("trade", end, p=25000, q=100, v=200), day)
        feed.ingest(frame("room", end, bv=1300, sv=600, cr=1990), day)
        later = end + timedelta(minutes=15)
        feed.ingest(frame("trade", later, p=25000, q=100, v=400), day)
        rows = flow_windows(feed.pending.values())
        self.assertEqual([(r["net"], r["value"], r["room"]) for r in rows], [(200, 2500000, 1990)])

    def test_board_cutoffs_and_lunch_baseline(self):
        morning = START.replace(hour=11, minute=29)
        end = START.replace(hour=13, minute=15)
        first = Snapshot("HPG", morning, 1000, 500, 15000, 25000)
        last = Snapshot("HPG", end, 1300, 600, 16000, 25500)
        self.assertEqual(flow_windows([first, last])[0]["net"], 200)
        self.assertEqual(collect_ssi.cutoffs(START.date(), "UPCOM")[-1].strftime("%H:%M"), "15:00")
        self.assertEqual(collect_ssi.cutoffs(START.date(), "HNX")[0].strftime("%H:%M"), "09:00")

    def test_deltas_and_no_unfinished_windows(self):
        snapshots = [
            Snapshot("HPG", START, 1000, 500, 15000, 25000),
            Snapshot("HPG", START + timedelta(minutes=15), 1300, 600, 16000, 25500),
            Snapshot("HPG", START + timedelta(minutes=30), 1600, 700, 17500, 26000),
        ]
        rows = flow_windows(snapshots)
        self.assertEqual((rows[0]["net"], rows[0]["ratio"]), (200, .2))
        self.assertEqual(rows[1]["streak"], 2)
        self.assertEqual(len(flow_windows(snapshots, as_of=START + timedelta(minutes=20))), 1)

    def test_stale_missing_and_reset_discard_window(self):
        first = Snapshot("HPG", START, 1000, 500, 15000, 25000)
        stale = Snapshot("HPG", START + timedelta(minutes=8), 1200, 600, 16000, 25000)
        reset = Snapshot("HPG", START + timedelta(minutes=9), 3, 0, 15, 25000)
        end = Snapshot("HPG", START + timedelta(minutes=15), 1500, 700, 18000, 25000)
        self.assertEqual(flow_windows([first, stale]), [])
        self.assertEqual(flow_windows([first, reset, end]), [])
        self.assertEqual(flow_windows([first, Snapshot("HPG", end.at, 4000, 500, 15500, 25000)]), [])

    def test_baseline_uses_prior_sessions_only(self):
        rows = [
            {"symbol": "HPG", "day": str(i), "slot": "09:30", "ratio": .1, "value": 100}
            for i in range(20)
        ]
        rows.extend([
            {"symbol": "HPG", "day": "20", "slot": "09:30", "ratio": .4, "value": 200},
            {"symbol": "HPG", "day": "20", "slot": "09:45", "ratio": .9, "value": 200},
        ])
        annotate(rows)
        self.assertEqual((rows[-2]["history"], rows[-2]["high"], rows[-2]["relative_value"]), (20, .1, 2))
        self.assertTrue(rows[-2]["rule"])
        self.assertIsNone(rows[-1]["rule"])

    def test_store_retries_are_idempotent(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            with database(path) as conn:
                sample = Snapshot("HPG", START, 1000, 500, 15000, 25000)
                save_batch(conn, [(START, sample), (START, sample)])
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 1)

    def test_forest_ranks_outlier_and_never_trains_on_current_day(self):
        normal = [(i / 500, 1 + i / 1000, 0.001, 2) for i in range(150)]
        scores = isolation_scores(normal, [normal[70], (1, 10, .1, 12)])
        self.assertLess(scores[0], scores[1])
        rows = [
            {"day": "{:02}".format(day), "relative_value": 1, "ratio": .1, "streak": 1,
             "price_return": .001, "ai": None}
            for day in range(11) for _ in range(15)
        ]
        score_sessions(rows)
        self.assertTrue(all(r["ai"] is None for r in rows[:150]))
        self.assertTrue(all(r["ai"] is not None for r in rows[150:]))

    def test_replay_demo_has_both_models(self):
        rows = app.demo()
        self.assertEqual(len({row["day"] for row in rows}), 36)
        latest = [row for row in rows if row["day"] == rows[-1]["day"]]
        self.assertEqual(len(latest), 180)
        self.assertTrue(any(row["rule"] for row in latest))
        self.assertTrue(all(row["ai"] is not None for row in latest))

    def test_event_returns_and_matched_control(self):
        def window(day, slot, price, rule):
            return dict(day=day, slot=slot, price=price, rule=rule, board="HOSE",
                        symbol="HPG", price_return=.001, net=300_000_000, value=2_000_000_000, ratio=.15)

        rows = [
            window("2026-11-09", "09:30", 100, False),
            window("2026-11-09", "09:45", 101, None),
            window("2026-11-10", "09:30", 100, True),
            window("2026-11-10", "09:45", 103, None),
            window("2026-11-11", "14:30", 104, None),
            window("2026-11-12", "14:30", 105, None),
            window("2026-11-13", "14:30", 106, None),
        ]
        enrich(None, rows, {"etf": [], "holdings": []}, simulated=True)
        self.assertAlmostEqual(rows[2]["returns"]["t3"], .06)
        study = comparison(rows, "2026-11-10", False)
        self.assertEqual(study["15m"]["n"], 1)
        self.assertAlmostEqual(study["15m"]["alert"], .03)
        self.assertAlmostEqual(study["15m"]["control"], .01)
        rows[2]["deal"] = 10_000_000_000
        self.assertEqual(comparison(rows, "2026-11-10", True)["15m"]["n"], 0)

    def test_telegram_sends_a_live_window_once(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            now = START + timedelta(minutes=16)
            end = START + timedelta(minutes=15)
            with database(path) as conn:
                save_batch(conn, [
                    (START, Snapshot("HPG", START, 0, 0, 0, 25000)),
                    (end, Snapshot("HPG", end, 1_200_000_000, 0, 2_000_000_000, 25000)),
                ])
            with patch.object(telegram_alerts, "database", lambda: database(path)), patch.object(
                telegram_alerts, "send"
            ) as sent:
                telegram_alerts.dispatch_foreign(("test-token", "123"), now)
                telegram_alerts.dispatch_foreign(("test-token", "123"), now)
                sent.assert_called_once()
                self.assertIn("HPG", sent.call_args[0][2])
                self.assertIn("giá đi ngang", sent.call_args[0][2])

    def test_ssi_mapping(self):
        self.assertEqual(normalize({"tradingDate": "2023/07/19", "symbol": "HPG",
                                    "totalForeignBuyValue": "100", "totalForeignSellValue": "90"}),
                         ("2023-07-19", "HPG", 100, 90, 10))
        self.assertEqual(normalize({"tradingDate": "2023/07/19", "symbol": "HPG",
                                    "totalForeignBuyValue": "0", "totalForeignSellValue": None}),
                         ("2023-07-19", "HPG", 0, None, None))
        self.assertEqual(normalize({"tradingDate": "2026/11/11", "symbol": "ABI",
                                    "totalForeignBuyValue": "1950", "totalForeignSellValue": "354.6"}, "UPCOM"),
                         ("2026-11-11", "ABI", 1950000, 354600, 1595400))

    def test_collector_subscribes_and_flushes_on_disconnect(self):
        start = datetime.now(VN).replace(hour=9, minute=15, second=0, microsecond=0)
        class Socket:
            def __init__(self):
                self.sent = []
                self.messages = iter([
                    {"method": "SUBSCRIBE", "status": "ok"},
                    {"method": "PING", "channel": "HEARTBEAT", "time": "fixture"},
                    frame("trade", start, p=25000, q=100, v=100),
                    frame("room", start, bv=1000, sv=500),
                ])

            async def send(self, payload):
                self.sent.append(json.loads(payload))

            async def recv(self):
                item = next(self.messages, None)
                if item is None:
                    raise OSError
                return json.dumps(item)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            socket = Socket()
            feed = collect_ssi.Feed({"HPG": "HOSE"})
            request = collect_ssi.subscription(feed.symbols, ["HPG"])
            with patch.object(collect_ssi, "database", lambda: database(path)), self.assertRaises(OSError):
                asyncio.run(collect_ssi.stream(socket, feed, request))
            self.assertEqual(socket.sent, [
                {"method": "SUBSCRIBE", "channel": "DATA", "topics": ["room.HPG@tick", "trade.HPG@tick", "put.HPG@tick"]},
                {"method": "PONG", "channel": "HEARTBEAT", "time": "fixture"},
            ])
            with database(path) as conn:
                self.assertEqual(stored_snapshots(conn)[0].buy, 1000)
                self.assertEqual(conn.execute("SELECT state FROM feed").fetchone()[0], "receiving")
                self.assertEqual([row[0] for row in conn.execute(
                    "SELECT kind FROM stream_events ORDER BY kind"
                )], ["room", "trade"])

    def test_dashboard_applies_scope_to_intraday_and_daily(self):
        day = START.date().isoformat()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            with database(path) as conn:
                save_catalog(conn, day, {
                    "HOSE": [{"stockType": "Stock", "symbol": "HPG"}],
                    "HNX": [{"stockType": "Stock", "symbol": "PVS"}],
                    "UPCOM": [{"stockType": "Stock", "symbol": "ACV"}],
                })
                save_indexes(conn, day, {"VN30": ("HOSE", "VN30")}, {"VN30": {("HOSE", "HPG")}})
                conn.executemany("INSERT INTO daily_summaries VALUES (?, ?, ?, ?, ?, ?, ?)", [
                    (day, "HOSE", "HPG", 100, 90, 200, '{"close":"25000"}'),
                    (day, "HNX", "PVS", None, 30, 200, '{"close":"25000"}'),
                    (day, "UPCOM", "ACV", 0, 30, 200, '{"close":"30000"}'),
                ])
            rows = [{"day": day, "board": board, "symbol": symbol, "price": 25000, "slot": "09:30",
                     "net": 10, "ratio": .05, "price_return": .001, "rule": None}
                    for board, symbol in [("HOSE", "HPG"), ("HNX", "PVS"), ("UPCOM", "ACV")]]
            with patch.object(app, "database", lambda: database(path)), patch.object(
                app, "ssi", return_value=(rows, "connected", None)
            ):
                vn30 = dashboard("ssi", day, "index:VN30")
                self.assertEqual([row["symbol"] for row in vn30["rows"]], ["HPG"])
                self.assertEqual((vn30["daily"]["net"], vn30["scope"]["tracked"]), (10, 1))
                self.assertIsNone(dashboard("ssi", day, "HNX")["daily"]["net"])
                self.assertEqual(dashboard("ssi", day, "UPCOM")["daily"]["net"], -30)
                self.assertEqual({row["symbol"] for row in dashboard("demo", None)["rows"]}, {"HPG", "ACV", "PVS", "SSI"})
                self.assertEqual({row["symbol"] for row in dashboard("demo", None, "index:VN30")["rows"]}, {"HPG", "SSI"})
                self.assertEqual({r["symbol"] for r in dashboard("demo", None, "HNX")["rows"]}, {"PVS"})

    def test_divergence_and_room_status(self):
        bullish_row = {"net": 500_000_000, "ratio": 0.25, "price_return": -0.005, "room": 350_000}
        bearish_row = {"net": -400_000_000, "ratio": -0.22, "price_return": 0.006, "room": 1_200_000}
        normal_row = {"net": 100_000_000, "ratio": 0.05, "price_return": 0.001, "room": 15_000_000}

        self.assertEqual(divergence_signal(bullish_row), "BULLISH_ABSORPTION")
        self.assertEqual(room_status(bullish_row), "CRITICAL")

        self.assertEqual(divergence_signal(bearish_row), "BEARISH_DISTRIBUTION")
        self.assertEqual(room_status(bearish_row), "LOW")

        self.assertIsNone(divergence_signal(normal_row))
        self.assertEqual(room_status(normal_row), "AMPLE")

    def test_cumulative_flow_in_flow_windows(self):
        snapshots = [
            Snapshot("HPG", START, 1000, 500, 15000, 25000),
            Snapshot("HPG", START + timedelta(minutes=15), 1300, 600, 16000, 25500),
            Snapshot("HPG", START + timedelta(minutes=30), 1800, 800, 18000, 26000),
        ]
        rows = flow_windows(snapshots)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["net"], 200)
        self.assertEqual(rows[0]["cum_net"], 200)
        self.assertEqual(rows[1]["net"], 300)
        self.assertEqual(rows[1]["cum_net"], 500)
        self.assertEqual(rows[1]["cum_buy"], 800)
        self.assertEqual(rows[1]["cum_sell"], 300)

    def test_order_flow_metrics_and_tick_rule(self):
        snapshots = [
            Snapshot("HPG", START, 1000, 500, 10000, 25000,
                     whale_val=0, buy_active=0, sell_active=0, obi=0.1),
            Snapshot("HPG", START + timedelta(minutes=15), 1300, 600, 15000, 25500,
                     whale_val=2000, buy_active=350, sell_active=150, obi=0.25),
            Snapshot("HPG", START + timedelta(minutes=30), 1800, 800, 22000, 26000,
                     whale_val=3500, buy_active=750, sell_active=250, obi=-0.05),
        ]
        rows = flow_windows(snapshots)
        self.assertEqual(len(rows), 2)
        # First window
        self.assertEqual(rows[0]["whale_val"], 2000)
        self.assertEqual(rows[0]["cum_whale"], 2000)
        self.assertEqual(rows[0]["buy_active"], 350)
        self.assertEqual(rows[0]["sell_active"], 150)
        self.assertEqual(rows[0]["delta"], 200) # 350 - 150
        self.assertEqual(rows[0]["cum_delta"], 200)
        self.assertEqual(rows[0]["obi"], 0.25)
        # Value is 15000 - 10000 = 5000
        # Buy+Sell is 300+100 = 400
        # FPR is 400 / 5000 = 0.08
        self.assertAlmostEqual(rows[0]["fpr"], 0.08)
        self.assertAlmostEqual(rows[0]["whale_ratio"], 2000 / 5000)

        # Second window
        self.assertEqual(rows[1]["whale_val"], 1500) # 3500 - 2000
        self.assertEqual(rows[1]["cum_whale"], 3500)
        self.assertEqual(rows[1]["buy_active"], 400) # 750 - 350
        self.assertEqual(rows[1]["sell_active"], 100) # 250 - 150
        self.assertEqual(rows[1]["delta"], 300) # 400 - 100
        self.assertEqual(rows[1]["cum_delta"], 500) # 200 + 300
        self.assertEqual(rows[1]["obi"], -0.05)

    def test_triple_confluence_and_dip_absorption(self):
        super_buy = {
            "symbol": "HPG", "price": 25000,
            "net": 800_000_000, "ratio": 0.25,
            "whale_ratio": 0.45, "delta": 150_000,
            "obi": 0.18, "price_return": 0.005
        }
        normal = {
            "symbol": "VND", "price": 18000,
            "net": 100_000_000, "ratio": 0.05,
            "whale_ratio": 0.10, "delta": -20_000,
            "obi": -0.05, "price_return": -0.002
        }
        self.assertEqual(confluence_signal(super_buy), "TRIPLE_CONFLUENCE")
        self.assertIsNone(confluence_signal(normal))

        # Market Dip Absorption
        # Market dips -0.5%
        resilient = market_dip_absorption([super_buy, normal], benchmark_change=-0.005)
        self.assertEqual([r["symbol"] for r in resilient], ["HPG"])

        # Market is green (+0.3%), no dip absorption
        green_mkt = market_dip_absorption([super_buy, normal], benchmark_change=0.003)
        self.assertEqual(green_mkt, [])

    def test_dynamic_whale_threshold(self):
        # 50B turnover -> 0.5% is 250M
        self.assertEqual(dynamic_whale_threshold(50_000_000_000), 250_000_000)
        # 10B turnover -> 0.5% is 50M, bounded to min 150M
        self.assertEqual(dynamic_whale_threshold(10_000_000_000), 150_000_000)
        # 500B turnover -> 0.5% is 2.5B, bounded to max 1B
        self.assertEqual(dynamic_whale_threshold(500_000_000_000), 1_000_000_000)
        # None -> default 500M
        self.assertEqual(dynamic_whale_threshold(None), 500_000_000)


if __name__ == "__main__":
    unittest.main()

