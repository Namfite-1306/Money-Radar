import json
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collect_ssi
import market_monitor as monitor
import ssi_context
import telegram_alerts
from market_store import save_catalog
from radar import VN,database
import test_events


START=datetime(2026,11,16,9,15,tzinfo=VN)


def trade(at,price,volume):
    return {"topic":"trade.HPG","data":{"s":"HPG","t":at.strftime("%Y/%m/%d %H:%M:%S"),"p":price,"q":100,"v":volume}}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.path=Path(self.tmp.name)/"monitor.sqlite3"
        with database(self.path) as db:save_catalog(db,START.date().isoformat(),{"HOSE":[{"symbol":"HPG","stockType":"Stock"}]})

    def tearDown(self):self.tmp.cleanup()

    def feed(self):
        feed=collect_ssi.Feed({"HPG":"HOSE"})
        for i in range(6):feed.ingest(trade(START+timedelta(minutes=i),25000 if i==0 else 25100,(i+1)*100),START.date())
        with patch.object(collect_ssi,"database",lambda:database(self.path)):feed.flush("receiving")
        return feed

    def test_market_flow_does_not_require_any_foreign_room_packet(self):
        self.feed()
        with database(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM market_samples").fetchone()[0],6)
            rows=monitor.stored_windows(db,START+timedelta(minutes=5))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["buy_pressure"],25100*500)
        self.assertEqual(rows[0]["sell_pressure"],0)
        self.assertEqual(rows[0]["coverage"],1)

    def test_preference_version_and_symbol_validation(self):
        body=dict(symbols=["HPG"],min_net=1e6,min_ratio=.2,min_coverage=.6,enabled=True,revision=0)
        with database(self.path) as db:result=monitor.save_preferences(db,body)
        self.assertEqual(result["revision"],1)
        with self.assertRaises(monitor.PreferenceConflict):
            with database(self.path) as db:monitor.save_preferences(db,body)
        for field,value in [("symbols",["EVIL"]),("min_net",float("nan")),("min_coverage",.1),("enabled","yes")]:
            bad={**body,field:value,"revision":1}
            with self.assertRaises(ValueError):
                with database(self.path) as db:monitor.save_preferences(db,bad)

    def test_telegram_only_saved_watches_and_only_once(self):
        self.feed();now=START+timedelta(minutes=5,seconds=10)
        with patch.object(telegram_alerts,"database",lambda:database(self.path)),patch.object(telegram_alerts,"send") as send:
            telegram_alerts.dispatch(("test","123"),now);send.assert_not_called()
            with database(self.path) as db:monitor.save_preferences(db,dict(symbols=["HPG"],min_net=1e6,min_ratio=.2,min_coverage=.6,enabled=True,revision=0))
            telegram_alerts.dispatch(("test","123"),now);telegram_alerts.dispatch(("test","123"),now)
            send.assert_called_once();self.assertIn("HPG",send.call_args[0][2]);self.assertIn("chưa được xác minh",send.call_args[0][2])

    def test_reset_or_unclassified_volume_does_not_generate_urgent_flow(self):
        feed=collect_ssi.Feed({"HPG":"HOSE"})
        for i in range(6):feed.ingest(trade(START+timedelta(minutes=i),25000,(i+1)*100),START.date())
        with patch.object(collect_ssi,"database",lambda:database(self.path)):feed.flush("receiving")
        with database(self.path) as db:
            rows=monitor.stored_windows(db,START+timedelta(minutes=5))
            self.assertEqual(rows[0]["coverage"],0)
            self.assertFalse(monitor.urgent(rows[0],dict(min_net=1,min_ratio=.01,min_coverage=.6)))
            db.execute("UPDATE market_samples SET segment='break' WHERE at=?",((START+timedelta(minutes=3)).isoformat(),))
        with database(self.path) as db:self.assertFalse(monitor.stored_windows(db,START+timedelta(minutes=5)))

    def test_no_company_facts_no_invented_fundamental_assessment(self):
        with database(self.path) as db:
            result=monitor.stock_report(db,"HPG",dict(stocks=[],day="2026-11-16",source="ssi"),True)
        self.assertEqual(result["explanation"]["status"],"unconfirmed")
        self.assertFalse(result["fundamentals"]["observations"])
        self.assertIn("Chưa đủ",result["assessment"])

    def test_news_after_window_is_not_called_its_cause(self):
        context=[dict(tool="marketdata_list_company_news",fetched_at=START.isoformat(),payload={"structuredContent":{"data":[
            {"title":"Tin sau giao dịch","publishDate":"2026-11-16T10:00:00+07:00"},
            {"title":"Tin trước giao dịch","publishDate":"2026-11-16T09:00:00+07:00"}]}})]
        items=monitor.news_observations(context,"2026-11-16T09:30:00+07:00")
        self.assertEqual([r["timing"] for r in items],["after_event","before_event"])

    def test_same_period_financial_risk_requires_actual_numbers(self):
        context=[dict(tool="fundamental_list_income_summary",fetched_at=START.isoformat(),payload={"data":[{"year_report":2026,"length_report":3,"profit_after_tax":100}]}),
            dict(tool="fundamental_list_cash_flow_summary",fetched_at=START.isoformat(),payload={"data":[{"year_report":2026,"length_report":3,"operating_cash_flow":-10}]})]
        self.assertIn("dòng tiền kinh doanh âm",monitor.financial_observations(context)["assessment"])
        context[1]["payload"]["data"][0]["length_report"]=2
        self.assertNotIn("dòng tiền kinh doanh âm",monitor.financial_observations(context)["assessment"])
        self.assertFalse(monitor.financial_observations([dict(tool="fundamental_list_income_summary",fetched_at=START.isoformat(),payload={"text":"invent profit=100"})])["observations"])

    def test_missing_mcp_authorization_never_reuses_api_secret(self):
        with patch.object(ssi_context,"load_env"),patch.dict(ssi_context.os.environ,{"SSI_MCP_ACCESS_TOKEN":"","SSI_API_SECRET":"private"}),patch.object(ssi_context,"Client") as client:
            with database(self.path) as db:result=ssi_context.fetch_context(db,"HPG")
            self.assertEqual(result["status"],"requires_ssi_login");client.assert_not_called()


class MonitorHttpTests(unittest.TestCase):
    def test_write_requires_csrf_and_report_parameters_are_validated(self):
        helper=test_events.HttpSecurityTests();helper.setUp()
        try:
            with database(helper.path) as db:save_catalog(db,"2026-11-16",{"HOSE":[{"symbol":"HPG","stockType":"Stock"}]})
            body=json.dumps(dict(symbols=["HPG"],min_net=1e9,min_ratio=.2,min_coverage=.6,enabled=True,revision=0))
            headers={"Origin":f"http://127.0.0.1:{helper.port}","Content-Type":"application/json"}
            self.assertEqual(helper.request("/api/monitor-preferences","POST",body,headers)[0],403)
            import app
            headers["X-Radar-Token"]=app.WRITE_TOKEN
            self.assertEqual(helper.request("/api/monitor-preferences","POST",body,headers)[0],200)
            self.assertEqual(helper.request("/api/monitor-preferences","POST",body,headers)[0],409)
            self.assertEqual(helper.request("/api/stock-report?symbol=%3Cscript%3E")[0],400)
        finally:helper.tearDown()



class AlertBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / "alerts.sqlite3"
        with database(self.path) as db:
            save_catalog(db, START.date().isoformat(), {"HOSE": [{"symbol": "HPG", "stockType": "Stock"}]})
        with database(self.path) as db:
            monitor.save_preferences(db, dict(symbols=["HPG"], min_net=1e6, min_ratio=.2, min_coverage=.6,
                                              enabled=True, revision=0))
        feed = collect_ssi.Feed({"HPG": "HOSE"})
        for i in range(9):
            feed.ingest(trade(START + timedelta(minutes=i), 25000 if i == 0 else 25100, (i + 1) * 100), START.date())
        with patch.object(collect_ssi, "database", lambda: database(self.path)):
            feed.flush("receiving")

    def tearDown(self):
        self.tmp.cleanup()

    def run_dispatch(self, minutes, **env):
        now = START + timedelta(minutes=minutes, seconds=10)
        with patch.object(telegram_alerts, "database", lambda: database(self.path)), \
                patch.object(telegram_alerts, "send") as send, patch.dict(telegram_alerts.os.environ, env):
            telegram_alerts.dispatch(("t", "1"), now)
        return send

    def test_one_alert_per_symbol_inside_the_cooldown_even_though_windows_overlap(self):
        first = self.run_dispatch(6)
        first.assert_called_once()
        # The next minute is a new, unsent window with the same pressure: must stay quiet.
        self.run_dispatch(7).assert_not_called()
        self.run_dispatch(8).assert_not_called()

    def test_alert_returns_after_the_cooldown(self):
        from config import MONITOR_COOLDOWN
        self.run_dispatch(6).assert_called_once()
        with database(self.path) as db:
            db.execute("UPDATE market_notifications SET at=?",
                       ((START - timedelta(seconds=MONITOR_COOLDOWN + 60)).isoformat(),))
        self.run_dispatch(8).assert_called_once()

    def test_messages_carry_the_dashboard_link_only_when_it_is_plain_https(self):
        self.assertIn("https://radar.example.app", self.run_dispatch(6, RADAR_PUBLIC_URL="https://radar.example.app").call_args[0][2])
        with database(self.path) as db:
            db.execute("DELETE FROM market_notifications")
        for bad in ("javascript:alert(1)", "http://radar.example.app", "https://x.app/ bad"):
            self.assertNotIn("Mở radar", self.run_dispatch(6, RADAR_PUBLIC_URL=bad).call_args[0][2])
            with database(self.path) as db:
                db.execute("DELETE FROM market_notifications")

    def test_foreign_digest_is_opt_in_and_one_failure_does_not_block_the_other(self):
        calls = []
        with patch.object(telegram_alerts, "dispatch_foreign", side_effect=RuntimeError("boom")) as foreign,                 patch.object(telegram_alerts, "dispatch", lambda config, now=None: calls.append(config)):
            with patch.dict(telegram_alerts.os.environ, {"TELEGRAM_FOREIGN_ALERTS": "0"}):
                telegram_alerts.dispatch_all(("t", "1"))
            foreign.assert_not_called()
            with patch.dict(telegram_alerts.os.environ, {"TELEGRAM_FOREIGN_ALERTS": "1"}):
                telegram_alerts.dispatch_all(("t", "1"))
            foreign.assert_called_once()
        self.assertEqual(calls, [("t", "1"), ("t", "1")])
        self.assertIs(collect_ssi.dispatch_all, telegram_alerts.dispatch_all)


if __name__=="__main__":unittest.main()
