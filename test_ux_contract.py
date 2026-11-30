"""Offline provenance contracts supporting the UI's last-update labels."""
from datetime import date, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import sync_ssi
from market_store import daily_view, record_daily_fetch, save_catalog
from radar import VN, database


class FreshnessContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.path = Path(self.tmp.name)/"ui.sqlite3"
        with self.store() as db:
            save_catalog(db,"2026-11-16",{"HOSE":[{"symbol":"HPG","stockType":"Stock"}]})

    def tearDown(self): self.tmp.cleanup()

    def store(self): return database(self.path)

    def test_missing_fetch_time_is_not_replaced_with_page_load_time(self):
        with self.store() as db:
            db.execute("INSERT INTO daily_summaries VALUES ('2026-11-16','HOSE','HPG',100,50,1000,'{}')")
            self.assertIsNone(daily_view(db,"2026-11-16","ALL",None)["fetched_at"])

    def test_fetch_time_is_normalized_to_vietnam_and_never_moves_backwards(self):
        with self.store() as db:
            db.execute("INSERT INTO daily_summaries VALUES ('2026-11-16','HOSE','HPG',100,50,1000,'{}')")
            record_daily_fetch(db,"2026-11-16","2026-11-29T09:00:00+00:00")
            record_daily_fetch(db,"2026-11-16","2026-11-28T16:00:00+07:00")
            self.assertEqual(daily_view(db,"2026-11-16","ALL",None)["fetched_at"],"2026-11-29T16:00:00+07:00")
            with self.assertRaises(ValueError): record_daily_fetch(db,"2026-11-16","2026-11-29T16:00:00")

    def test_successful_daily_sync_records_its_actual_fetch_time(self):
        class Client:
            def __init__(self,token): pass
            def get(self,route,**params):
                return {"code":200,"data":[{"symbol":"HPG","tradingDate":"2026/11/16",
                    "totalForeignBuyValue":"100","totalForeignSellValue":"50","totalMatchValue":"1000"}]}
        fetched = datetime(2026,11,29,16,0,tzinfo=VN)
        with patch.object(sync_ssi,"database",self.store),patch.object(sync_ssi,"LimitedRequests",Client),patch.object(sync_ssi,"datetime") as clock:
            clock.now.return_value = fetched
            self.assertEqual(sync_ssi.sync_daily("fake",date(2026,11,16)),(1,0))
        with self.store() as db:
            self.assertEqual(daily_view(db,"2026-11-16","ALL",None)["fetched_at"],fetched.isoformat())

    def test_cached_fetch_metadata_is_restored_without_authentication_or_price_changes(self):
        from trial_ssi import restore_fetch_times
        cache = Path(self.tmp.name)/"cache"; cache.mkdir()
        (cache/"HOSE_HPG.json").write_text(json.dumps({"route":"data/securitiesSummary",
            "fetched_at":"2026-11-29T15:30:00+07:00","responses":[{"data":[{"symbol":"HPG","tradingDate":"2026/11/16"}]}]}),encoding="utf-8")
        with self.store() as db: db.execute("INSERT INTO daily_summaries VALUES ('2026-11-16','HOSE','HPG',100,50,1000,'{}')")
        with patch("trial_ssi.authenticate",side_effect=AssertionError("network forbidden")):
            result = restore_fetch_times(cache,self.store)
        self.assertEqual(result["network_calls"],0)
        with self.store() as db:
            self.assertEqual(daily_view(db,"2026-11-16","ALL",None)["fetched_at"],"2026-11-29T15:30:00+07:00")
            self.assertEqual(db.execute("SELECT buy,sell,matched_value FROM daily_summaries").fetchone()[:],(100,50,1000))
