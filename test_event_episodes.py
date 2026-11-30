"""SSI-only scope, immutable event evidence, episode sampling and quality guards."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import market_events as events
import market_monitor
from offline_lab import DEMO_DAY, demo_store, demo_windows
from radar import VN, database
import ssi_context


class EpisodeTests(unittest.TestCase):
    def event(self, slot, side=1, threshold=1):
        return dict(id=slot+str(side)+str(threshold), day=DEMO_DAY, board="HOSE", symbol="HPG",
                    source="ssi", version="test", slot=slot,
                    evidence=json.dumps(dict(window=dict(pressure=side), thresholds=dict(min_net=threshold))))

    def test_overlap_reversal_gaps_and_configuration_changes(self):
        rows = [self.event("09:20"),self.event("09:21"),self.event("09:22",-1),
                self.event("09:29",-1),self.event("09:30",-1,2)]
        groups = events.episodes(rows)
        self.assertEqual([len(g["members"]) for g in groups], [2,1,1,1])
        self.assertEqual(groups[0]["id"], rows[0]["id"])

    def test_one_demo_store_for_report_monitor_and_evaluation(self):
        import app
        with demo_store() as db:
            windows = demo_windows(db, DEMO_DAY, "HPG")
            result = events.summary(db, DEMO_DAY, source="synthetic")
            self.assertGreater(result["windows"], result["episodes"])
            report = app.stock_monitor("demo", DEMO_DAY, "HPG")
            self.assertEqual(report["stocks"], [max(windows,key=lambda r:r["slot"])])
            item = events.dossier(db, result["recent"][0]["id"], "synthetic")
            self.assertEqual(item["windows"],result["recent"][0]["windows"])
            # A pre-event session is no longer replanted with the event-day anomaly.
            self.assertEqual(events.summary(db,"2025-10-17",source="synthetic")["events"],0)
            scoped = events.summary(db,DEMO_DAY,source="synthetic",scope="index:VN30",members={("HOSE","HPG")})
            self.assertEqual({r["symbol"] for r in scoped["recent"]},{"HPG"})
            self.assertEqual(events.summary(db,DEMO_DAY,source="synthetic",scope="index:EMPTY",members=set())["events"],0)

    def test_news_tools_and_cached_news_do_not_reach_the_report(self):
        self.assertTrue(all(tool.startswith("fundamental_") for tool in ssi_context.TOOLS))
        with TemporaryDirectory() as directory, database(Path(directory)/"db.sqlite3") as db:
            db.execute("INSERT INTO ssi_context VALUES ('HPG','marketdata_list_company_news','2025-01-01','{}')")
            report=market_monitor.stock_report(db,"HPG",dict(stocks=[],day=DEMO_DAY,source="ssi"),True)
            self.assertNotIn("news",report)
            self.assertNotIn("explanation",report)
            self.assertEqual(report["context"],[])

    def test_force_reevaluation_audits_without_rewriting_evidence(self):
        from offline_lab import fixture
        with TemporaryDirectory() as directory:
            path=Path(directory)/"db.sqlite3"
            fixture(path)
            with database(path) as db:
                before=list(map(tuple,db.execute("SELECT id,evidence FROM market_events ORDER BY id")))
                count=db.execute("SELECT COUNT(*) FROM market_outcomes").fetchone()[0]
                prior=db.execute("SELECT COUNT(*) FROM market_outcome_audit").fetchone()[0]
                events.evaluate(db,datetime(2025,10,30,tzinfo=VN),limit=10000,force=True)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM market_outcome_audit").fetchone()[0]-prior,count)
                self.assertEqual(before,list(map(tuple,db.execute("SELECT id,evidence FROM market_events ORDER BY id"))))

    def test_price_conflict_blocks_eod_but_not_intraday(self):
        with TemporaryDirectory() as directory, database(Path(directory)/"db.sqlite3") as db:
            db.execute("INSERT INTO market_quality VALUES (?, 'HOSE','HPG','close_conflict','{}',?)", (DEMO_DAY,DEMO_DAY))
            row=dict(day=DEMO_DAY,board="HOSE",symbol="HPG",slot="09:20",price=25000)
            now=datetime(2025,10,30,tzinfo=VN)
            self.assertEqual(events.outcome(db,row,"close",now,{})["status"],"price_conflict")
            self.assertEqual(events.outcome(db,row,"15m",now,{})["status"],"missing_price")

    def test_http_dossier_and_global_scope_share_the_same_episode(self):
        from test_events import HttpSecurityTests
        helper=HttpSecurityTests()
        helper.setUp()
        try:
            status,_,body=helper.request("/api/market-evaluation?source=demo&scope=index:VN30")
            self.assertEqual(status,200)
            result=json.loads(body)
            self.assertTrue(result["recent"])
            self.assertLess(result["episodes"],result["windows"])
            identity=result["recent"][0]["id"]
            status,_,body=helper.request("/api/market-dossier?source=demo&id="+identity)
            self.assertEqual(status,200)
            self.assertEqual(json.loads(body)["source"],"demo")
            self.assertEqual(helper.request("/api/market-dossier?source=ssi&id="+identity)[0],404)
            for query in ("scope=evil","unit=evil","source=demo&scope=index:UNKNOWN"):
                self.assertEqual(helper.request("/api/market-evaluation?"+query)[0],400)
        finally:
            helper.tearDown()


if __name__ == "__main__":
    unittest.main()
