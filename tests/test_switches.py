import unittest
from unittest.mock import patch

from switches import compare_periods, evaluate_switch, relative_value, summarize_switch_days


def quote(symbol, bid, ask, bid_size, ask_size):
    return dict(capture_id="sourceA", capture_date="2026-12-01",
                quote_time="2026-11-27T18:00:00+02:00", symbol=symbol,
                bid=bid, ask=ask, bid_size=bid_size, ask_size=ask_size)


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.ordinary = quote("ORD", 99.1, 99.3, 6, 8)
        self.donor = quote("DON", 100.2, 100.5, 23, 12)

    def evaluate(self, status, **changes):
        kwargs = dict(ordinary_accrued=1.5, donor_accrued=1.8, fee_bps=10,
                      fair_premium=2.1, pair_id="test", currency="RON")
        kwargs.update(changes)
        with patch("switches.pair_time_quality", return_value=status):
            return evaluate_switch(self.ordinary, self.donor, **kwargs)

    def test_dirty_cash_legs_fees_and_depth_are_direction_specific(self):
        forward, reverse = self.evaluate("continuous_delayed")
        forward_fee = (102.3 + 100.6) * .001
        reverse_fee = (100.8 + 102.0) * .001
        self.assertAlmostEqual(forward["switch_cost"], 1.7 + forward_fee)
        self.assertAlmostEqual(reverse["switch_cost"], -1.2 + reverse_fee)
        self.assertAlmostEqual(forward["premium_threshold"], forward["switch_cost"])
        self.assertAlmostEqual(reverse["premium_threshold"], -reverse["switch_cost"])
        self.assertEqual((forward["displayed_quantity"], reverse["displayed_quantity"]), (6, 8))
        self.assertEqual(forward["displayed_face"], 600)
        self.assertTrue(forward["positive_after_fees"])
        self.assertFalse(reverse["positive_after_fees"])
        self.assertAlmostEqual(forward["edge_at_displayed_size"], 6 * (2.1 - forward["switch_cost"]))
        self.assertAlmostEqual(reverse["edge_per_bond"], -2.1 - reverse["switch_cost"])

    def test_one_sided_book_still_supports_the_other_direction(self):
        self.ordinary["ask"] = ""
        forward, reverse = self.evaluate("continuous_delayed")
        self.assertFalse(forward["full_book"])
        self.assertTrue(forward["eligible"])
        self.assertEqual(reverse["status"], "missing_side")
        self.assertIsNone(reverse["positive_after_fees"])
        self.donor["ask_size"] = "0.5"
        self.assertEqual(self.evaluate("continuous_delayed")[0]["status"], "missing_side")

    def test_close_only_and_unpriced_flags_do_not_enter_hit_rate(self):
        closing = self.evaluate("closing_snapshot")
        self.assertEqual(closing[0]["trade_date"], "2026-11-27")
        self.assertEqual(closing[0]["capture_date"], "2026-12-01")
        self.assertGreater(closing[0]["edge_per_bond"], 0)
        self.assertIsNone(closing[0]["positive_after_fees"])
        self.assertFalse(closing[0]["eligible"])
        stale = self.evaluate("stale")
        self.assertIsNone(stale[1]["premium_threshold"])
        no_curve = self.evaluate("continuous_delayed", fair_premium=None)
        self.assertIsNone(no_curve[0]["positive_after_fees"])
        self.assertIsNotNone(no_curve[0]["switch_cost"])
        expected = [("test", "RON", "2026-11-26"), ("test", "RON", "2026-11-27")]
        summary = summarize_switch_days(closing, expected)[0]
        self.assertEqual(summary["unobserved_days"], 1)
        self.assertEqual(summary["closing_only_days"], 1)
        self.assertEqual(summary["positive_days"], 0)
        self.assertIsNone(summary["positive_fraction"])
        self.assertIsNone(summarize_switch_days(no_curve)[0]["positive_fraction"])

    def test_multiple_snapshots_count_as_one_day(self):
        first = self.evaluate("continuous_archive")
        self.ordinary["bid_size"] = 20
        self.ordinary["capture_id"] = self.donor["capture_id"] = "sourceB"
        second = self.evaluate("continuous_archive")
        forward = next(row for row in summarize_switch_days(first + second)
                       if row["direction"] == "ordinary_to_donor")
        self.assertEqual(forward["positive_days"], 1)
        self.assertEqual(forward["positive_fraction"], 1)
        self.assertEqual(forward["max_positive_displayed_quantity"], 12)
        self.assertEqual(forward["max_positive_displayed_face"], 1200)

    def test_percent_of_face_and_negative_accrued(self):
        values = relative_value(99, 99.5, ordinary_accrued=-1.5, donor_accrued=-2,
                                fair_premium=4, nominal=1000)
        self.assertAlmostEqual(values["observed_premium"], 4.5)
        self.assertAlmostEqual(values["residual_bps"], 5)
        with self.assertRaises(ValueError):
            relative_value(99, float("nan"), ordinary_accrued=0, donor_accrued=0, fair_premium=0)

    def test_negative_fee_and_same_symbol_rejected(self):
        with self.assertRaises(ValueError):
            self.evaluate("continuous_delayed", fee_bps=-1)
        self.donor["symbol"] = self.ordinary["symbol"]
        with self.assertRaises(ValueError):
            self.evaluate("continuous_delayed")

    def test_integration_with_exchange_time_and_capture_validation(self):
        args = dict(ordinary_accrued=1, donor_accrued=1.1, fair_premium=2, fee_bps=10)
        rows = evaluate_switch(self.ordinary, self.donor, **args)
        self.assertEqual(rows[0]["status"], "closing_snapshot")
        self.assertIsNotNone(rows[0]["switch_cost"])
        self.assertEqual(rows[0]["trade_date"], "2026-11-27")
        self.donor["capture_id"] = "different_capture"
        rows = evaluate_switch(self.ordinary, self.donor, **args)
        self.assertFalse(any(row["eligible"] for row in rows))
        self.assertIsNone(rows[0]["switch_cost"])


def observation(pair, day, value):
    return dict(pair_id=pair, currency="RON", listing_date="2026-01-31",
                trade_date=day, residual_bps=value)


class PeriodTests(unittest.TestCase):
    def test_calendar_anniversary_and_equal_pair_weights(self):
        rows = [observation("a", "2026-02-01", -2), observation("a", "2026-02-27", 6),
                observation("a", "2026-02-28", -2), observation("b", "2026-02-10", 2),
                observation("b", "2026-03-10", 8), observation("c", "2026-03-01", 100)]
        pairs, stats = compare_periods(rows)
        self.assertEqual(pairs[0]["days_first_month"], 2)
        self.assertEqual(stats["n_pairs_both"], 2)
        self.assertEqual(stats["mean_paired_change_bps"], 2)
        self.assertEqual(stats["loo_mean_low_bps"], -2)
        self.assertEqual(stats["loo_mean_high_bps"], 6)
        self.assertIsNone(stats["median_ci95_low_bps"])
        self.assertEqual(stats["sign_test_p"], 1)

    def test_sign_test_and_distribution_free_interval_for_six_clusters(self):
        rows = [observation(i, day, value) for i in range(6)
                for day, value in [("2026-02-10", 0), ("2026-02-28", i + 1)]]
        _, stats = compare_periods(rows)
        self.assertEqual(stats["sign_test_p"], 2 / 64)
        self.assertEqual(stats["median_ci95_low_bps"], 1)
        self.assertEqual(stats["median_ci95_high_bps"], 6)
        self.assertEqual(stats["median_ci95_coverage"], 1 - 2 / 64)

    def test_duplicate_day_rejected_and_empty_or_unpriced_observations(self):
        row = observation("a", "2026-02-01", None)
        with self.assertRaises(ValueError):
            compare_periods([row, row])
        pairs, stats = compare_periods([row])
        self.assertEqual(pairs[0]["days_first_month"], 0)
        self.assertIsNone(stats["mean_paired_change_bps"])
        self.assertEqual(compare_periods([])[1]["n_pairs"], 0)


if __name__ == "__main__":
    unittest.main()
