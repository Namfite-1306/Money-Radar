"""Regressions found by the market-monitor review, no real SSI/Telegram requests."""
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import collect_ssi
import health
import market_monitor as monitor
import ssi_context
import telegram_alerts
from radar import database
from market_store import save_catalog
from test_monitor import START,trade


class ReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.path=Path(self.tmp.name)/"review.sqlite3"

    def tearDown(self):self.tmp.cleanup()

    def test_room_counter_reset_cannot_break_market_only_pressure(self):
        feed=collect_ssi.Feed({"HPG":"HOSE"})
        for i in range(6):
            at=START+timedelta(minutes=i)
            if i in {0,2}:
                feed.ingest({"topic":"room.HPG","data":{"s":"HPG","t":at.strftime("%Y/%m/%d %H:%M:%S"),"bv":100 if i==0 else 0,"sv":0}},START.date())
            feed.ingest(trade(at,25000 if i==0 else 25100,(i+1)*100),START.date())
        with patch.object(collect_ssi,"database",lambda:database(self.path)):feed.flush("receiving")
        with database(self.path) as db:self.assertEqual(len(monitor.stored_windows(db,START+timedelta(minutes=5))),1)

    def test_replay_does_not_lose_valid_windows_when_later_samples_exist(self):
        feed=collect_ssi.Feed({"HPG":"HOSE"})
        for i in range(31):feed.ingest(trade(START+timedelta(minutes=i),25000+i,(i+1)*100),START.date())
        with patch.object(collect_ssi,"database",lambda:database(self.path)):feed.flush("receiving")
        with database(self.path) as db:
            rows=monitor.stored_windows(db,START+timedelta(minutes=5))
            self.assertEqual([r["slot"] for r in rows],["09:20"])

    def test_alert_cap_is_per_symbol_not_overlapping_windows(self):
        rows=[]
        for i in range(8):
            for minute in range(16):
                rows.append(dict(day="2026-11-16",board="HOSE",symbol="S"+str(i),slot=f"10:{minute+5:02d}",
                    coverage=1,pressure=(8-i)*1e9,pressure_ratio=.5))
        with database(self.path) as db:result=monitor.view(db,rows,"2026-11-16","ssi")
        self.assertEqual(len(result["alerts"]),8)
        self.assertEqual({r["slot"] for r in result["alerts"]},{"10:20"})

    def test_later_financial_fetch_is_not_historical_evidence(self):
        records=[("fundamental_list_income_summary",{"year_report":2026,"length_report":3,"profit_after_tax":100}),
                 ("fundamental_list_cash_flow_summary",{"year_report":2026,"length_report":3,"operating_cash_flow":-10})]
        with database(self.path) as db:
            db.executemany("INSERT INTO ssi_context VALUES (?,?,?,?)",[("HPG",tool,"2026-11-17T10:00:00+07:00",json.dumps({"data":[record]})) for tool,record in records])
        with database(self.path) as db:
            report=monitor.stock_report(db,"HPG",dict(day="2026-11-16",source="ssi",stocks=[]),True)
        self.assertFalse(report["fundamentals"]["observations"])
        self.assertIn("lấy sau phiên",report["context_note"])

    def test_old_negative_cashflow_does_not_override_a_healthy_later_period(self):
        context=[]
        for period,cash in [(4,20),(6,-10)]:
            for tool,values in [("fundamental_list_income_summary",{"profit_after_tax":100}),
                                ("fundamental_list_cash_flow_summary",{"operating_cash_flow":cash})]:
                context.append(dict(tool=tool,fetched_at=START.isoformat(),payload={"data":[dict(year_report=2026,length_report=period,**values)]}))
        result=monitor.financial_observations(context)
        self.assertNotIn("dòng tiền kinh doanh âm",result["assessment"])

    def test_date_only_news_does_not_imply_midnight_and_bad_links_do_not_break_report(self):
        context=[dict(tool="marketdata_list_company_news",fetched_at=START.isoformat(),payload={"data":[
            {"title":"Only a publication day","publishDate":"2026-11-16","url":"https://[invalid"}]})]
        result=monitor.news_observations(context,"2026-11-16T09:30:00+07:00")
        self.assertEqual(result[0]["timing"],"unknown")
        self.assertIsNone(result[0]["url"])

    def test_health_accepts_market_samples_when_foreign_samples_are_absent(self):
        with database(self.path) as db:
            db.execute("INSERT INTO feed VALUES (1, 'receiving', ?)",(START.isoformat(),))
            monitor.save_samples(db,[(START.isoformat(),"HOSE","HPG",START.isoformat(),"a",25000,0,0,0,0)])
        with database(self.path) as db:
            feed,latest,worker=health.read(db)
        self.assertEqual(latest,START.isoformat());self.assertIsNone(worker)

    def test_context_network_calls_never_hold_the_sqlite_write_lock(self):
        with database(self.path) as db:
            class FakeClient:
                def __init__(self,token):pass
                def initialize(self):pass
                def rpc(self,method,params=None):
                    if db.in_transaction:raise AssertionError("Network call inside a write transaction")
                    if method=="tools/list":return {"tools":[{"name":name} for name in ssi_context.TOOLS]}
                    return {"content":[{"type":"text","text":"{}"}]}
            with patch.object(ssi_context,"Client",FakeClient),patch.object(ssi_context,"load_env"),patch.dict(ssi_context.os.environ,{"SSI_MCP_ACCESS_TOKEN":"mock"}):
                result=ssi_context.fetch_context(db,"HPG")
            self.assertEqual(result["status"],"updated")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ssi_context").fetchone()[0],3)

    def test_health_does_not_report_silent_data_during_lunch(self):
        noon=START.replace(hour=12,minute=0)
        feed=("connected",noon.isoformat());morning=START.replace(hour=11,minute=30).isoformat()
        self.assertTrue(health.assess(noon,feed,morning,noon.isoformat())[0])
        resumed=noon.replace(hour=13,minute=15)
        self.assertFalse(health.assess(resumed,("connected",resumed.isoformat()),morning,resumed.isoformat())[0])

    def test_opposite_pressure_alerts_during_cooldown_without_replaying_older_windows(self):
        with database(self.path) as db:save_catalog(db,START.date().isoformat(),{"HOSE":[{"symbol":"HPG","stockType":"Stock"}]})
        with database(self.path) as db:monitor.save_preferences(db,dict(symbols=["HPG"],min_net=1e6,min_ratio=.2,min_coverage=.6,enabled=True,revision=0))
        def row(slot,pressure):return dict(day=START.date().isoformat(),board="HOSE",symbol="HPG",slot=slot,
            pressure=pressure,pressure_ratio=.5 if pressure>0 else -.5,coverage=1,price_return=0)
        with patch.object(telegram_alerts,"database",lambda:database(self.path)),patch.object(telegram_alerts,"send") as send,patch.object(monitor,"stored_windows") as rows:
            rows.return_value=[row("09:20",2e6)]
            telegram_alerts.dispatch(("mock","123"),START+timedelta(minutes=6,seconds=10))
            rows.return_value=[row("09:21",2e6),row("09:22",-2e6)]
            telegram_alerts.dispatch(("mock","123"),START+timedelta(minutes=7,seconds=10))
            self.assertEqual(send.call_count,2)
            rows.return_value=[row("09:21",2e6),row("09:23",-2e6)]
            telegram_alerts.dispatch(("mock","123"),START+timedelta(minutes=8,seconds=10))
            self.assertEqual(send.call_count,2)


class McpTransportTests(unittest.TestCase):
    def response(self,headers,read=None,lines=None):
        class Response:
            def __init__(self):self.headers=headers;self.lines=iter(lines or [])
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,limit):
                if read is None:raise AssertionError("Must not wait for the complete SSE body")
                return read
            def readline(self,limit):
                try:return next(self.lines)
                except StopIteration:raise AssertionError("Must stop once matching response arrives") from None
        return Response()

    def test_sse_multiline_response_returns_without_waiting_for_stream_close(self):
        response=self.response({"Content-Type":"text/event-stream"},lines=[
            b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n',b'\n',
            b'data: {"jsonrpc":"2.0","id":1,\n',b'data: "result":{"tools":[]}}\n',b'\n'])
        with patch.object(ssi_context,"build_opener") as opener:
            opener.return_value.open.return_value=response
            self.assertEqual(ssi_context.Client("mock").rpc("tools/list"),{"tools":[]})

    def test_json_response_must_match_request_id(self):
        response=self.response({"Content-Type":"application/json"},read=b'{"id":99,"result":{}}')
        with patch.object(ssi_context,"build_opener") as opener:
            opener.return_value.open.return_value=response
            with self.assertRaises(ValueError):ssi_context.Client("mock").rpc("tools/list")


if __name__=="__main__":unittest.main()
