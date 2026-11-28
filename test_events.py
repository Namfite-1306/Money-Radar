"""Event provenance, temporal controls, review conflicts and HTTP security boundaries."""
from copy import deepcopy
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import app
from collect_ssi import Ticker
from events import (audit_for, build_events, init_store, persist_events, review_event, ReviewConflict, process_ssi_events)
from radar import database, VN, Snapshot, save_batch
from market_store import daily_view, save_catalog, simulation_seeds
from datetime import datetime, timedelta


def row(day="2026-11-10", rule=True):
    return dict(day=day, board="HOSE", symbol="HPG", slot="09:30", rule=rule, strong=False,
        history=25, net=300_000_000, buy=450_000_000, sell=150_000_000, value=2_000_000_000, ratio=.15, ai=.3,
        price=25000, price_return=.001, low=-.1, high=.1,
        returns={"15m": .02, "close": .03, "t3": .04},
        return_as_of={"15m": day+"T09:45", "close": day+"T14:45", "t3": "2026-11-13T14:45"})


class EventTests(unittest.TestCase):
    def test_controls_cannot_use_t3_that_matures_after_detection(self):
        prior = row("2026-11-09", False)
        event = build_events([prior, row()], "2026-11-10", "ssi")[0]
        self.assertEqual(event["outcomes"]["15m"]["n"], 1)
        self.assertAlmostEqual(event["outcomes"]["15m"]["control"], .02)
        self.assertEqual(event["outcomes"]["t3"]["n"], 0)
        self.assertIsNone(event["outcomes"]["t3"]["control"])

    def test_source_identity_and_noise_filters(self):
        raw = row()
        ssi = build_events([raw], raw["day"], "ssi")[0]
        demo = build_events([raw], raw["day"], "demo")[0]
        self.assertNotEqual(ssi["id"], demo["id"])
        raw["deal"] = 15_000_000_000
        self.assertFalse(build_events([raw], raw["day"], "ssi", True))
        ai = row(rule=False)
        ai["ai"] = .7
        self.assertEqual(build_events([ai], ai["day"], "ssi")[0]["triggers"], ["ai"])

    def test_reviews_require_evidence_and_preserve_audit_on_conflicts(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/"events.sqlite3"
            events = build_events([row()], "2026-11-10", "ssi")
            event = events[0]
            with database(path) as db:
                init_store(db)
                persist_events(db, events)
            def save(state, note, revision, fingerprint=event["fingerprint"]):
                with database(path) as db:
                    return review_event(db, event["id"], state, note, revision, fingerprint)
            with self.assertRaises(ValueError):
                save("verified", "checked", 0)
            save("reviewing", "Compare source ticks", 0)
            with self.assertRaises(ReviewConflict):
                save("dismissed", "stale writer", 0)
            with self.assertRaises(ValueError):
                save("verified", "", 1)
            save("verified", "Compared price, flows and ETF context", 1)
            with database(path) as db:
                persist_events(db, events)
                self.assertEqual(events[0]["review"]["state"], "verified")
                self.assertEqual(len(audit_for(db, event["id"])), 2)
            # Maturing future returns should not invalidate reviewed detection evidence.
            matured = deepcopy(row()); matured["returns"]["t3"] = .1
            self.assertEqual(build_events([matured], matured["day"], "ssi")[0]["fingerprint"], event["fingerprint"])
            corrected = row(); corrected["ratio"] = .3
            changed = build_events([corrected], corrected["day"], "ssi")
            with database(path) as db:
                persist_events(db, changed)
                self.assertTrue(changed[0]["review"]["evidence_changed"])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM event_evidence_versions").fetchone()[0], 2)
            with self.assertRaises(ReviewConflict):
                save("reviewing", "old evidence", 2)

    def test_tick_rule_carries_flat_ticks_and_resets_after_gap(self):
        start = datetime(2026, 11, 10, 9, 15, tzinfo=VN)
        ticker = Ticker(start.date())
        for i, price in enumerate([100, 101, 101, 100, 100]):
            ticker.update("trade", start + timedelta(seconds=i), {"p":price, "q":100, "v":(i+1)*100})
        self.assertEqual((ticker.buy_active, ticker.sell_active), (200, 200))
        ticker.update("trade", start + timedelta(seconds=5), {"p":101, "q":100, "v":800})
        self.assertEqual((ticker.buy_active, ticker.sell_active), (0, 0))
        self.assertIsNone(ticker.obi)

    def test_inconsistent_daily_values_are_quarantined_without_rewriting_source(self):
        with TemporaryDirectory() as directory:
            with database(Path(directory)/"daily.sqlite3") as db:
                save_catalog(db, "2026-11-10", {"HNX":[{"symbol":"PVS", "stockType":"Stock"}]})
                db.execute("INSERT INTO daily_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("2026-11-10", "HNX", "PVS", 100000, 1000, 500, '{"close":25000,"totalDealValue":100}'))
                result = daily_view(db, "2026-11-10", "HNX", None)
                self.assertEqual(result["flagged"], 1)
                self.assertIsNone(result["net"])
                self.assertFalse(simulation_seeds(db))
                self.assertEqual(db.execute("SELECT buy FROM daily_summaries").fetchone()[0], 100000)

    def test_background_detector_persists_event_without_dashboard_and_is_idempotent(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/"worker.sqlite3"
            start = datetime(2026, 11, 10, 9, 15, tzinfo=VN)
            end = start + timedelta(minutes=15)
            with database(path) as db:
                save_batch(db, [(start, Snapshot("HPG", start, 0, 0, 0, 25000)),
                    (end, Snapshot("HPG", end, 1_200_000_000, 0, 2_000_000_000, 25000))])
            store = lambda: database(path)
            self.assertEqual(process_ssi_events(end, store), 1)
            self.assertEqual(process_ssi_events(end, store), 1)
            with database(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT windows FROM workflow_runs").fetchone()[0], 1)


class HttpSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name)/"events.sqlite3"
        events = build_events([row()], "2026-11-10", "ssi")
        self.event = events[0]
        with database(self.path) as db:
            init_store(db); persist_events(db, events)
        self.db_patch = patch.object(app, "database", lambda: database(self.path))
        self.db_patch.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.port = self.server.server_port
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.db_patch.stop(); self.tmp.cleanup()

    def request(self, path="/", method="GET", body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_read_boundary_headers_and_input_validation(self):
        status, headers, _ = self.request()
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.request(headers={"Host":"evil.example"})[0], 403)
        self.assertEqual(self.request(headers={"Origin":"https://evil.example"})[0], 403)
        self.assertEqual(self.request(headers={"Sec-Fetch-Site":"cross-site"})[0], 403)
        self.assertEqual(self.request("/.env")[0], 404)
        for path in ["/api/holdings?symbol=%3Cscript%3E", "/api/radar?source=ssi&source=demo",
                     "/api/radar?day=2026-99-01", "/api/radar?scope=../../.env"]:
            self.assertEqual(self.request(path)[0], 400)

    def test_evaluation_endpoint_validates_input_and_handles_no_data(self):
        with patch.object(app, "ssi", lambda: ([], "waiting", None)):
            status, _, body = self.request("/api/evaluation")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["events"], 0)
            for query in ("?last=0", "?top=999", "?scope=../x", "?foo=1", "?last=abc", "?exclude_noise=2"):
                self.assertEqual(self.request("/api/evaluation" + query)[0], 400, query)
        self.assertEqual(self.request("/api/evaluation", headers={"Host": "evil.example"})[0], 403)

    def test_oversized_and_unauthorised_posts_get_a_readable_error(self):
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json",
                   "X-Radar-Token": app.WRITE_TOKEN}
        self.assertEqual(self.request("/api/event-review", "POST", "x" * 20000, headers)[0], 413)
        self.assertEqual(self.request("/api/event-review", "POST", "x" * 20000,
                                      {"Content-Type": "application/json"})[0], 403)

    def test_review_csrf_conflict_and_audit(self):
        event = self.event
        body = json.dumps({"id":event["id"], "fingerprint":event["fingerprint"],
                           "state":"reviewing", "note":"<script>text only</script>", "revision":0})
        headers = {"Origin":f"http://127.0.0.1:{self.port}", "Content-Type":"application/json"}
        self.assertEqual(self.request("/api/event-review", "POST", body, headers)[0], 403)
        headers["X-Radar-Token"] = app.WRITE_TOKEN
        status, _, result = self.request("/api/event-review", "POST", body, headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(result)["revision"], 1)
        self.assertEqual(self.request("/api/event-review", "POST", body, headers)[0], 409)
        status, _, audit = self.request("/api/event-audit?id="+event["id"])
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(audit)), 1)
        self.assertEqual(self.request("/api/event-review", "POST", "[]", headers)[0], 400)


if __name__ == "__main__":
    unittest.main()
