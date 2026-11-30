"""Historical SSI response edge cases observed during the November trial."""
import unittest

from trial_ssi import fetch_pages


class FakeClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def get(self, route, **params):
        self.calls.append(params)
        return next(self.responses)


class TrialPaginationTests(unittest.TestCase):
    def test_follows_declared_pages(self):
        client = FakeClient([{"data": [{"id": 1}], "pagesCount": 2},
                             {"data": [{"id": 2}], "pagesCount": 2}])
        rows, _ = fetch_pages(client, "data/securitiesSummary", symbol="SSI")
        self.assertEqual([row["id"] for row in rows], [1, 2])
        self.assertEqual([call["pageIndex"] for call in client.calls], [1, 2])

    def test_no_content_is_not_a_zero_value_observation(self):
        rows, _ = fetch_pages(FakeClient([{"code": 204}]), "data/securitiesSummary")
        self.assertEqual(rows, [])

    def test_error_response_cannot_be_cached_as_success(self):
        with self.assertRaises(ValueError):
            fetch_pages(FakeClient([{"code": 403}]), "data/securitiesSummary")

    def test_overlapping_pages_preserve_raw_evidence_without_double_counting(self):
        row = {"symbol": "SSI", "tradingDate": "2026/11/23 14:45:00", "volume": "100"}
        client = FakeClient([{"data": [row], "pagesCount": 2}, {"data": [row], "pagesCount": 2}])
        rows, pages = fetch_pages(client, "data/ohlc")
        self.assertEqual(rows, [row])
        self.assertEqual(sum(len(page["data"]) for page in pages), 2)
