"""Unit tests for the desk's sizing, brake and tagging rules."""

import math
import unittest

import bind
import bot


class TrendScoreTests(unittest.TestCase):
    def test_rising_series_scores_positive(self):
        closes = [100.0 * (1.002 ** i) for i in range(96)]
        self.assertGreater(bot.trend_score(closes), 0.3)

    def test_falling_series_scores_negative(self):
        closes = [100.0 * (0.998 ** i) for i in range(96)]
        self.assertLess(bot.trend_score(closes), -0.3)

    def test_short_series_is_flat(self):
        self.assertEqual(bot.trend_score([100.0] * 10), 0.0)


class WeightTests(unittest.TestCase):
    def test_gross_cap_holds_at_full_signal(self):
        weights = bot.target_weights({"BTC": 1.0, "ETH": 1.0, "SOL": 1.0}, 1.0)
        self.assertLessEqual(sum(abs(w) for w in weights.values()),
                             bot.GROSS_CAP + 1e-9)

    def test_flat_signal_still_opens_starter_legs(self):
        weights = bot.target_weights({"BTC": 0.0, "ETH": 0.0, "SOL": 0.0}, 1.0)
        self.assertTrue(all(w > 0 for w in weights.values()))

    def test_brake_zero_flattens(self):
        weights = bot.target_weights({"BTC": 1.0, "ETH": -1.0, "SOL": 0.5}, 0.0)
        self.assertTrue(all(w == 0.0 for w in weights.values()))


class BrakeTests(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(bot.brake_factor(99.0, 100.0), 1.0)
        self.assertEqual(bot.brake_factor(96.5, 100.0), 0.5)
        self.assertEqual(bot.brake_factor(93.0, 100.0), 0.0)


class PlanTests(unittest.TestCase):
    def test_order_cap_and_minimum_nudge(self):
        prices = {"BTC": 100000.0, "ETH": 3000.0, "SOL": 150.0}
        weights = {"BTC": 0.20, "ETH": 0.0, "SOL": 0.0}
        deltas = bot.plan_orders(weights, {}, prices, 100000.0)
        self.assertLessEqual(abs(deltas["BTC"]), 0.10 * 100000.0 + 1e-9)
        quiet = bot.plan_orders({"BTC": 0.0, "ETH": 0.0, "SOL": 0.0},
                                {}, prices, 100000.0)
        self.assertEqual(len(quiet), 1)
        self.assertGreaterEqual(abs(next(iter(quiet.values()))),
                                bot.MIN_TRADE_USD)


class BindTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self):
        nonce = bind.bind_nonce("account-123", "agt_example")
        self.assertEqual(nonce, bind.bind_nonce("account-123", "agt_example"))
        self.assertRegex(nonce, r"^mf1:[a-z2-7]{40}$")
        self.assertNotEqual(nonce, bind.bind_nonce("account-124", "agt_example"))


if __name__ == "__main__":
    unittest.main()
