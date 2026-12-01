import unittest
from dataclasses import replace
from datetime import date

from monthly import _pair_statistics, minimum_forward_pct, monotone_curve, monthly_analysis
from pricing import (Bond, Cashflow, DiscountCurve, accrued_interest, fit_curves, premium,
                     settlement_date)


def d(text):
    return date.fromisoformat(text)


class MonthlyMarksTests(unittest.TestCase):
    def setUp(self):
        periods = [
            ("2025-06-19", "2026-06-19", "2026-06-11", "2026-06-19", 0),
            ("2026-06-19", "2027-06-19", "2027-06-11", "2027-06-21", 100),
        ]
        def bond(symbol, rate, role):
            flows = tuple(Cashflow(d(a), d(e), d(r), d(p), rate, face) for a, e, r, p, face in periods)
            return Bond(symbol, symbol, "RON", 100, rate, d("2025-06-19"), d("2025-06-20"),
                        d("2027-06-19"), "cohort", role, flows)
        self.a, self.b = bond("A", 7, "regular"), bond("B", 8, "donor")
        benchmark = bond("control", 7.5, "benchmark")
        self.bonds = {x.symbol: x for x in (self.a, self.b, benchmark)}
        self.pairs = [(self.a, self.b)]

    def test_calendar_phases_and_midpoint_after_listing(self):
        prices = {"A": 99, "B": 100.8, "control": 100.2}
        rows, paired, summary = monthly_analysis(self.bonds, self.pairs,
            {m: prices for m in ["2025-06", "2025-07", "2025-08"]})
        self.assertEqual([x["phase"] for x in rows], ["listing_month", "overlap", "later"])
        row = rows[0]
        self.assertEqual((row["window_start"], row["window_end"], row["active_sessions"]),
                         ("2025-06-20", "2025-06-30", 7))
        mark = d("2025-06-25")
        self.assertEqual(row["mark_date"], mark.isoformat())
        settle = settlement_date(mark, "RON")
        curve = fit_curves(self.bonds, prices, settle, "A", "B").primary
        fair = premium(self.a, self.b, settle, curve) - (accrued_interest(self.b, settle) -
                                                          accrued_interest(self.a, settle))
        self.assertAlmostEqual(row["residual_bps"], 100 * (1.8 - fair))
        self.assertAlmostEqual(paired[0]["change_bps"], abs(rows[2]["residual_bps"]) - abs(row["residual_bps"]))
        self.assertEqual(summary["n_pairs_both"], 1)
        self.assertIsNone(summary["loo_offer_low_bps"])

    def test_controls_must_cover_the_whole_mark_window(self):
        control = self.bonds["control"]
        late = replace(control, symbol="late", listing_date=d("2025-06-23"))
        mature_flow = replace(control.flows[0], record_date=d("2025-06-27"), principal=100,
                              accrual_end=d("2025-07-07"), payment_date=d("2025-07-07"))
        mature = replace(control, symbol="mature", maturity_date=mature_flow.payment_date, flows=(mature_flow,))
        self.bonds.update(late=late, mature=mature)
        rows, _, _ = monthly_analysis(self.bonds, self.pairs, {"2025-06":
            {"A": 99, "B": 100, "control": 100, "late": 10, "mature": 180}})
        self.assertEqual(rows[0]["control_symbols"], "control")

    def test_missing_leg_and_missing_control(self):
        rows, _, summary = monthly_analysis(self.bonds, self.pairs, {
            "2025-06": {"A": 99, "B": 101}, "2025-07": {"A": 99, "control": 100}})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "no_curve")
        self.assertAlmostEqual(rows[0]["observed_clean_premium"], 2)
        self.assertIsNone(rows[0]["residual_bps"])
        self.assertEqual(summary["n_pairs_both"], 0)

    def test_isotonic_projection_pools_violations_and_respects_unit_anchor(self):
        days = (30, 60, 90, 120)
        curve = DiscountCurve(d("2025-06-25"), days, (0.01, -0.02, -0.01, -0.05))
        projected = monotone_curve(curve)
        self.assertEqual(projected.log_discounts, (0, -0.015, -0.015, -0.05))
        self.assertLess(minimum_forward_pct(curve), 0)
        self.assertGreaterEqual(minimum_forward_pct(projected), 0)
        flat = DiscountCurve(curve.settlement, days, tuple(-.05 * t / 365 for t in days))
        self.assertEqual(monotone_curve(flat), flat)
        self.assertAlmostEqual(minimum_forward_pct(flat), 5)

    def test_leave_one_offer_groups_currencies_sharing_listing(self):
        pairs = [(replace(self.a, pair_id="p1"), self.b),
                 (replace(self.a, pair_id="p2", currency="EUR"), replace(self.b, currency="EUR")),
                 (replace(self.a, pair_id="p3", listing_date=d("2025-07-14")),
                  replace(self.b, listing_date=d("2025-07-14")))]
        rows = [dict(pair_id=key, phase=phase, settlement_date="2025-08-15",
                     residual_bps=val, alternative_residual_bps=val,
                     monotone_residual_bps=val, min_forward_pct=2)
                for key, late in [("p1", 12), ("p2", -14), ("p3", 4)]
                for phase, val in [("listing_month", 10), ("later", late)]]
        _, summary = _pair_statistics(pairs, rows)
        self.assertEqual(summary["mean_paired_change_bps"], 0)
        self.assertEqual((summary["loo_pair_low_bps"], summary["loo_pair_high_bps"]), (-2, 3))
        self.assertEqual((summary["loo_offer_low_bps"], summary["loo_offer_high_bps"]), (-6, 3))
        self.assertEqual(summary["alternative_mean_paired_change_bps"], 0)
        self.assertEqual((summary["bootstrap_pair_low_bps"], summary["bootstrap_pair_high_bps"]), (-6, 4))

    def test_constant_coupon_count_excludes_late_marks_after_first_record(self):
        record = self.a.flows[0].record_date.isoformat()
        rows = [dict(pair_id=self.a.pair_id, phase=phase, settlement_date=settle,
                     residual_bps=value, alternative_residual_bps=value, monotone_residual_bps=value,
                     min_forward_pct=5)
                for phase, settle, value in [("listing_month", "2025-06-25", -20),
                                              ("later", record, 10), ("later", "2026-07-14", 50)]]
        _, summary = _pair_statistics(self.pairs, rows)
        self.assertEqual(summary["mean_paired_change_bps"], 10)
        self.assertEqual(summary["constant_coupon_count_pairs"], 1)
        self.assertEqual(summary["constant_coupon_count_change_bps"], -10)


if __name__ == "__main__":
    unittest.main()
