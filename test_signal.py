"""Signal quality: economic floor, event cap, per-symbol standardisation."""
import unittest

import config
from events import build_events, is_event
from models import score_sessions, standardiser
from test_events import row


def small(**extra):
    base = row()
    base.update(value=400_000_000, net=50_000_000, buy=225_000_000, sell=175_000_000)
    base.update(extra)
    return base


class FloorAndCapTests(unittest.TestCase):
    def test_statistical_outlier_on_a_tiny_window_is_not_an_event(self):
        self.assertTrue(small()["rule"])
        self.assertFalse(is_event(small()))
        self.assertFalse(is_event(small(ai=.9, rule=False)))
        self.assertTrue(is_event(row()))

    def test_strong_flow_is_always_an_event(self):
        self.assertTrue(is_event(small(strong=True, rule=False)))

    def test_cap_drops_weakest_signal_events_but_never_strong_ones(self):
        rows = []
        for index in range(5):
            item = row()
            item.update(symbol="S%d" % index, severity=1 + index)
            rows.append(item)
        keeper = row()
        keeper.update(symbol="STRONG", severity=0, strong=True)
        rows.append(keeper)
        events = build_events(rows, "2026-11-10", "ssi", max_signal=2)
        symbols = [event["symbol"] for event in events]
        self.assertEqual(len(events), 3)
        self.assertEqual(symbols[0], "STRONG")
        self.assertEqual(set(symbols[1:]), {"S3", "S4"})
        self.assertEqual(len(build_events(rows, "2026-11-10", "ssi", max_signal=None)), 6)

    def test_version_marks_the_current_definition(self):
        self.assertEqual(build_events([row()], "2026-11-10", "ssi")[0]["version"], config.VERSION)
        self.assertNotEqual(config.VERSION, "foreign-flow-1")


class StandardiserTests(unittest.TestCase):
    def make(self, symbol, spread, count=40):
        return [dict(board="HOSE", symbol=symbol, ratio=spread * ((i % 9) - 4) / 4,
                     relative_value=1 + (i % 5) / 10, price_return=spread / 10 * ((i % 7) - 3),
                     streak=1 + i % 3) for i in range(count)]

    def test_same_move_is_normal_for_volatile_symbol_and_extreme_for_quiet_one(self):
        quiet, volatile = self.make("QUIET", .02), self.make("LOUD", .30)
        scale = standardiser(quiet + volatile)
        probe = dict(board="HOSE", ratio=.15, relative_value=1.2, price_return=0, streak=1)
        z_quiet = scale({**probe, "symbol": "QUIET"})[0]
        z_loud = scale({**probe, "symbol": "LOUD"})[0]
        self.assertGreater(abs(z_quiet), 5 * abs(z_loud))

    def test_unseen_or_thin_symbols_fall_back_to_pooled_moments(self):
        history = self.make("A", .1) + self.make("THIN", .1, count=3)
        scale = standardiser(history)
        pooled = scale(dict(board="HOSE", symbol="NEW", ratio=.05, relative_value=1, price_return=0, streak=1))
        thin = scale(dict(board="HOSE", symbol="THIN", ratio=.05, relative_value=1, price_return=0, streak=1))
        self.assertEqual(pooled, thin)

    def test_constant_feature_does_not_divide_by_zero(self):
        flat = [dict(board="HOSE", symbol="X", ratio=.1, relative_value=1, price_return=.001, streak=1)
                for _ in range(30)]
        scale = standardiser(flat)
        self.assertTrue(all(abs(value) < 1e9 for value in scale(flat[0])))

    def test_scoring_stays_finite_and_deterministic(self):
        def sessions():
            return [dict(day="%02d" % day, board="HOSE", symbol="S%d" % (i % 4), relative_value=1 + i / 100,
                         ratio=((i * 7) % 11 - 5) / 50, streak=1 + i % 3, price_return=((i * 3) % 7 - 3) / 1000,
                         ai=None) for day in range(12) for i in range(20)]
        first, second = sessions(), sessions()
        score_sessions(first)
        score_sessions(second)
        scored = [r["ai"] for r in first if r["ai"] is not None]
        self.assertTrue(scored)
        self.assertTrue(all(0 < score < 1 for score in scored))
        self.assertEqual([r["ai"] for r in first], [r["ai"] for r in second])


if __name__ == "__main__":
    unittest.main()
