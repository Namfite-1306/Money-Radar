"""Offline failure injection: no real credentials, sockets to services or notifications."""
import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import collect_ssi
import market_events
import market_monitor
from market_store import save_catalog
from offline_lab import fixture, frame
import preflight
from radar import VN, database
import telegram_alerts
import trading_calendar
from backup_db import backup
from package_demo import package
from zipfile import ZipFile

START = datetime(2026,11,16,9,15,tzinfo=VN)
PREFS = dict(symbols=["HPG"], min_net=1e9, min_ratio=.2, min_coverage=.6, enabled=True, revision=0)
SSI_CITATION = "https://www.ssi.com.vn/khach-hang-ca-nhan/thong-bao"


class OfflineHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.root = Path(self.tmp.name); self.path = self.root/"lab.sqlite3"
        with self.store() as db:
            save_catalog(db, START.date().isoformat(), {"HOSE": [{"symbol":"HPG","stockType":"Stock"}]})

    def tearDown(self): self.tmp.cleanup()

    def store(self): return database(self.path)

    def feed(self, minutes=6):
        feed = collect_ssi.Feed({"HPG":"HOSE"})
        for minute in range(minutes): feed.ingest(frame("HPG",START+timedelta(minutes=minute),25000+minute*10,100000,(minute+1)*100000),START.date())
        return feed

    def test_fixture_exercises_all_scenarios_without_network_or_notifications(self):
        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden")), \
             patch.object(telegram_alerts, "send", side_effect=AssertionError("send forbidden")):
            result = fixture(self.root/"synthetic.sqlite3")
        self.assertTrue(all(result["checks"].values()))
        self.assertGreater(result["after_maturity"]["horizons"]["t3"]["raw"]["n"], 0)

    def test_duplicate_and_late_frames_do_not_inflate_pressure(self):
        feed = self.feed(); state = feed.tickers["HPG"]; value = state.value
        feed.ingest(frame("HPG", START+timedelta(minutes=5),25050,100000,600000),START.date())
        feed.ingest(frame("HPG", START+timedelta(minutes=2),99999,100000,700000),START.date())
        feed.ingest({"topic":"trade.HPG","data":{"s":"HPG","t":"bad","p":"bad"}},START.date())
        self.assertEqual(state.value, value)
        feed.flush("receiving", self.store)
        with self.store() as db:
            rows = market_monitor.stored_windows(db, START+timedelta(minutes=5))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["turnover"], value)

    def test_reconnect_cannot_combine_two_independent_counters(self):
        first = self.feed(3); first.flush("receiving", self.store)
        second = collect_ssi.Feed({"HPG":"HOSE"})
        for i in range(3,6): second.ingest(frame("HPG",START+timedelta(minutes=i),25000+i*10,100000,(i+1)*100000),START.date())
        second.flush("receiving", self.store)
        with self.store() as db:
            self.assertFalse(market_monitor.stored_windows(db,START+timedelta(minutes=5)))

    def test_disconnect_flushes_market_only_frames(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return START
        class Socket:
            def __init__(self):
                self.messages = iter([{"method":"SUBSCRIBE","status":"ok"},frame("HPG",START,25000,100000,100000)])
            async def send(self, value): pass
            async def recv(self):
                item = next(self.messages, None)
                if item is None: raise OSError("fixture disconnect")
                return json.dumps(item)
        feed = collect_ssi.Feed({"HPG":"HOSE"})
        with patch.object(collect_ssi,"database",self.store),patch.object(collect_ssi,"datetime",Clock), self.assertRaises(OSError):
            asyncio.run(collect_ssi.stream(Socket(),feed,collect_ssi.subscription(feed.symbols,["HPG"])))
        with self.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM market_samples").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0],0)

    def test_transient_failure_reauthenticates_and_expired_access_is_explicit(self):
        class Connection:
            async def __aenter__(self): return object()
            async def __aexit__(self,*args): return False
        connect = lambda *args,**kwargs: Connection()
        with patch.object(collect_ssi,"database",self.store), \
             patch.object(collect_ssi,"authenticate",return_value="fixture-token") as auth, \
             patch.object(collect_ssi,"load_universe",return_value={"HPG":"HOSE"}), \
             patch.object(collect_ssi,"load_whale_thresholds",return_value={}), \
             patch.object(collect_ssi,"stream",new=AsyncMock(side_effect=[OSError("fixture"),PermissionError("fixture expired")])) as stream, \
             patch.object(collect_ssi.asyncio,"sleep",new=AsyncMock()) as sleep:
            result = asyncio.run(collect_ssi.collect(connect,{},["HPG"]))
        self.assertEqual(result,1); self.assertEqual(auth.call_count,2); self.assertEqual(stream.await_count,2)
        sleep.assert_awaited_once_with(2)
        with self.store() as db: self.assertEqual(db.execute("SELECT state FROM feed").fetchone()[0],"auth_error")

    def test_failed_notification_is_retryable_and_restart_does_not_repeat_success(self):
        self.feed().flush("receiving",self.store)
        with self.store() as db: market_monitor.save_preferences(db,PREFS)
        now = START+timedelta(minutes=5,seconds=10)
        with patch.object(telegram_alerts,"database",self.store),patch.object(telegram_alerts,"send",side_effect=OSError("fixture")):
            telegram_alerts.dispatch(("fixture","fixture"),now)
        with self.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM market_notifications").fetchone()[0],0)
            self.assertGreater(db.execute("SELECT count(*) FROM market_events").fetchone()[0],0)
        with patch.object(telegram_alerts,"database",self.store),patch.object(telegram_alerts,"send") as send:
            telegram_alerts.dispatch(("fixture","fixture"),now+timedelta(seconds=1))
            telegram_alerts.dispatch(("fixture","fixture"),now+timedelta(seconds=2))
            send.assert_called_once()

    def test_preflight_redacts_all_credentials_and_distinguishes_weekend(self):
        env = {"SSI_API_KEY":"NEVER_SHOW_KEY", "SSI_API_SECRET":"NEVER_SHOW_SECRET",
               "TELEGRAM_BOT_TOKEN":"123456:NEVER_SHOW_TOKEN", "TELEGRAM_CHAT_ID":"1234567"}
        result = preflight.inspect(self.root,self.path,now=datetime(2026,11,29,10,tzinfo=VN),environ=env)
        text = json.dumps(result)
        for value in env.values(): self.assertNotIn(value,text)
        self.assertEqual(result["operation"],"outside_hours")
        self.assertFalse(result["network_verified"])
        self.assertFalse(result["notifications_configured"])

    def test_fresh_demo_needs_no_key_but_live_configuration_does(self):
        missing = self.root/"empty"/"radar.sqlite3"
        demo = preflight.inspect(self.root,missing,mode="demo",environ={})
        live = preflight.inspect(self.root,missing,mode="live",environ={})
        self.assertTrue(demo["configuration_ready"])
        self.assertFalse(live["configuration_ready"])

    def test_calendar_requires_ssi_citation_and_refuses_to_close_observed_session(self):
        entry = dict(board="HOSE",day="2026-11-18",status="closed",source="https://example.com/calendar")
        with self.assertRaises(ValueError): trading_calendar.validate([entry])
        entry["source"] = SSI_CITATION
        with self.store() as db:
            db.execute("INSERT INTO session_observations VALUES ('HOSE','2026-11-18','SSI')")
            with self.assertRaises(ValueError): trading_calendar.apply(db,[entry])

    def test_calendar_correction_invalidates_metrics_and_preserves_original_outcome(self):
        now = datetime(2026,11,20,16,tzinfo=VN)
        with self.store() as db:
            for day in ["2026-11-17","2026-11-19","2026-11-20"]:
                db.execute("INSERT INTO session_observations VALUES ('HOSE',?,'SSI')",(day,))
            for day,price in [("2026-11-19",120),("2026-11-20",130)]:
                db.execute("INSERT INTO daily_summaries VALUES (?,'HOSE','HPG',0,0,1,?)",(day,json.dumps({"close":price})))
            entry = dict(board="HOSE",day="2026-11-18",status="open",source=SSI_CITATION)
            trading_calendar.apply(db,[entry])
            row = dict(day="2026-11-16",board="HOSE",symbol="HPG",slot="09:20",price=100,pressure=2e9,pressure_ratio=.4,coverage=1)
            market_events.persist(db,[row],PREFS,now); market_events.evaluate(db,now)
            self.assertAlmostEqual(market_events.summary(db)["horizons"]["t3"]["raw"]["mean"],.2)
            entry["status"] = "closed"
            with self.assertRaises(ValueError): trading_calendar.apply(db,[entry])
            trading_calendar.apply(db,[entry],replace=True)
            self.assertIsNone(market_events.summary(db)["horizons"]["t3"]["raw"])
            self.assertEqual(db.execute("SELECT count(*) FROM market_outcome_audit").fetchone()[0],1)
            market_events.evaluate(db,now)
            self.assertAlmostEqual(market_events.summary(db)["horizons"]["t3"]["raw"]["mean"],.3)

    def test_backup_refuses_overwrite_and_preserves_committed_data(self):
        target = self.root/"copy.sqlite3"
        self.feed().flush("receiving", self.store)
        backup(self.path, target)
        with database(target) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM market_samples").fetchone()[0],6)
        with self.assertRaises(FileExistsError): backup(self.path,target)
        with self.assertRaises(ValueError): backup(self.path,self.path)

    def test_real_event_identity_stays_compatible_and_synthetic_is_separate(self):
        row = dict(day="2026-11-16",board="HOSE",symbol="HPG",slot="09:20",price=100,pressure=2e9,pressure_ratio=.4,coverage=1)
        thresholds = {k:PREFS[k] for k in ["min_net","min_ratio","min_coverage"]}
        legacy_identity = sha256(json.dumps([row["day"],row["board"],row["symbol"],row["slot"],market_monitor.VERSION,thresholds],sort_keys=True).encode()).hexdigest()
        with self.store() as db:
            market_events.persist(db,[row],PREFS,START+timedelta(minutes=5))
            market_events.persist(db,[row],PREFS,START+timedelta(minutes=5),source="synthetic")
            self.assertEqual(db.execute("SELECT id FROM market_events WHERE source='ssi'").fetchone()[0],legacy_identity)
            self.assertEqual(market_events.summary(db)["events"],1)
            self.assertEqual(market_events.summary(db,source="synthetic")["events"],1)

    def test_future_feed_timestamp_is_not_reported_as_fresh(self):
        now = START+timedelta(minutes=10)
        with self.store() as db: db.execute("INSERT INTO feed VALUES (1,'receiving',?)",((now+timedelta(hours=1)).isoformat(),))
        result = preflight.inspect(self.root,self.path,now=now,environ={})
        self.assertEqual(result["operation"],"clock_error")

    def test_source_package_excludes_secrets_and_database(self):
        (self.root/"main.py").write_text("print('demo')",encoding="utf-8")
        (self.root/".env").write_text("SECRET=NEVER_INCLUDE_PRIVATE_DATA",encoding="utf-8")
        (self.root/".env.example").write_text("SECRET=",encoding="utf-8")
        (self.root/"data").mkdir()
        (self.root/"data"/"private.sqlite3").write_bytes(b"NEVER_INCLUDE_PRIVATE_DATA")
        target = self.root/"demo.zip"
        result = package(target,self.root)
        with ZipFile(target) as archive:
            self.assertIn(".env.example",archive.namelist()); self.assertNotIn(".env",archive.namelist())
            self.assertNotIn("NEVER_INCLUDE_PRIVATE_DATA",b"".join(archive.read(name) for name in archive.namelist()).decode())
        self.assertGreater(result["files"],0)
        with self.assertRaises(FileExistsError): package(target,self.root)

    def test_old_catalog_entries_are_not_counted_or_offered_as_current(self):
        with self.store() as db:
            db.execute("INSERT INTO securities VALUES ('HNX','OLD','Stock','Old instrument','2026-11-13','{}')")
            catalog = market_monitor.view(db,[],"2026-11-16","ssi")["catalog"]
            self.assertEqual([r["symbol"] for r in catalog],["HPG"])
            invalid = {**PREFS,"symbols":["OLD"]}
            with self.assertRaises(ValueError): market_monitor.save_preferences(db,invalid)
        result = preflight.inspect(self.root,self.path,environ={})
        catalog_check = next(c for c in result["checks"] if c["name"] == "catalog")
        self.assertTrue(catalog_check["detail"].startswith("1 cổ phiếu"))


class OfflineHttpTests(unittest.TestCase):
    def test_demo_study_never_writes_real_events_to_the_server_database(self):
        from test_events import HttpSecurityTests
        helper = HttpSecurityTests(); helper.setUp()
        try:
            status, _, body = helper.request("/api/market-evaluation?source=demo")
            self.assertEqual(status,200)
            result = json.loads(body)
            self.assertEqual(result["source"],"demo"); self.assertGreater(result["events"],0)
            with database(helper.path) as db: self.assertEqual(db.execute("SELECT count(*) FROM market_events").fetchone()[0],0)
        finally: helper.tearDown()

    def test_readiness_is_cached_read_only_and_has_strict_parameters(self):
        from test_events import HttpSecurityTests
        import app
        helper = HttpSecurityTests(); helper.setUp(); app.readiness_cache.clear()
        try:
            result = {"configuration_ready":True,"network_verified":False,"checks":[]}
            with patch.object(preflight,"inspect",return_value=result) as inspect:
                self.assertEqual(helper.request("/api/readiness?mode=demo")[0],200)
                self.assertEqual(helper.request("/api/readiness?mode=demo")[0],200)
                self.assertEqual(inspect.call_count,1)
                self.assertFalse(inspect.call_args.kwargs["write_probe"])
            for query in ["mode=other","path=secret","mode=live&mode=demo"]:
                self.assertEqual(helper.request("/api/readiness?"+query)[0],400)
        finally: helper.tearDown(); app.readiness_cache.clear()
