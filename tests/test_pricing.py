import math
import unittest
from dataclasses import replace
from datetime import date, timedelta

from pricing import (Bond, Cashflow, CurveUnavailable, DiscountCurve, accrued_interest,
                     dirty_price, entitled_cashflows, fit_curves, is_bond_trading_day, is_trading_day,
                     premium, settlement_date)


def d(text):
    return date.fromisoformat(text)


def security(symbol, years, coupon, role="benchmark", currency="RON"):
    start = d("2025-06-19")
    flows = []
    for i in range(years):
        begin = start.replace(year=start.year + i)
        end = begin.replace(year=begin.year + 1)
        payment = end + timedelta(days={5: 2, 6: 1}.get(end.weekday(), 0))
        flows.append(Cashflow(begin, end, end - timedelta(days=8), payment, coupon,
                              100 if i == years - 1 else 0))
    return Bond(symbol, symbol, currency, 100, coupon, start, start + timedelta(days=1),
                end, "" if role == "benchmark" else "pair", role, tuple(flows))


class SettlementTests(unittest.TestCase):
    def test_local_and_t2s_year_end(self):
        self.assertEqual(settlement_date(d("2025-12-23"), "RON"), d("2025-12-30"))
        self.assertEqual(settlement_date(d("2025-12-23"), "EUR"), d("2025-12-29"))
        self.assertFalse(is_trading_day(d("2025-12-24"), "EUR"))

    def test_target_easter_differs_from_orthodox_easter(self):
        self.assertTrue(is_trading_day(d("2026-04-03"), "RON"))
        self.assertFalse(is_trading_day(d("2026-04-03"), "EUR"))
        self.assertEqual(settlement_date(d("2026-04-02"), "RON"), d("2026-04-06"))
        self.assertEqual(settlement_date(d("2026-04-02"), "EUR"), d("2026-04-08"))
        self.assertEqual(settlement_date(d("2026-04-09"), "EUR"), d("2026-04-13"))

    def test_no_assumption_outside_calendar_or_on_holidays(self):
        with self.assertRaises(ValueError):
            settlement_date(d("2026-12-01"), "RON")
        with self.assertRaises(ValueError):
            settlement_date(d("2026-12-30"), "RON")


class BondTests(unittest.TestCase):
    def setUp(self):
        self.reg = security("A", 3, 7.35, "regular")
        self.donor = security("B", 3, 8.35, "donor")

    def test_entitlement_at_and_after_record(self):
        record = self.reg.flows[0].record_date
        after = record + timedelta(days=1)
        self.assertEqual(len(entitled_cashflows(self.reg, record)), 3)
        self.assertEqual(len(entitled_cashflows(self.reg, after)), 2)
        self.assertAlmostEqual(accrued_interest(self.reg, record), 7.35 * 357 / 365)
        self.assertAlmostEqual(accrued_interest(self.reg, after), -7.35 * 7 / 365)
        self.assertAlmostEqual(dirty_price(self.reg, 99.5, after), 99.5 - 7.35 * 7 / 365)
        self.assertEqual(accrued_interest(self.reg, self.reg.flows[0].accrual_end), 0)

    def test_unadjusted_period_and_act_act_leap_year(self):
        self.assertEqual(self.reg.flows[1].accrual_end, d("2027-06-19"))
        self.assertEqual(self.reg.flows[1].payment_date, d("2027-06-21"))
        self.assertAlmostEqual(accrued_interest(self.reg, d("2028-01-01")), 7.35 * 196 / 366)
        self.assertAlmostEqual(accrued_interest(self.reg, d("2027-06-21")), 7.35 * 2 / 366)

    def test_calendar_excludes_uncertain_coupon_window_and_redemption(self):
        # Synthetic record date June 11. A June 9 trade settles on record.
        self.assertTrue(is_bond_trading_day(self.reg, d("2026-06-09")))
        for day in ("2026-06-10", "2026-06-12", "2026-06-19"):
            self.assertFalse(is_bond_trading_day(self.reg, d(day)))
        self.assertTrue(is_bond_trading_day(self.reg, d("2026-06-22")))
        matured = security("short", 1, 7)
        self.assertFalse(is_bond_trading_day(matured, d("2027-03-01")))
        self.assertFalse(is_bond_trading_day(self.reg, d("2024-12-19")))

    def test_final_record_belongs_to_holder_including_principal(self):
        final = self.reg.flows[-1]
        self.assertEqual(entitled_cashflows(self.reg, final.record_date), ((final.payment_date, 107.35),))
        after = final.record_date + timedelta(days=1)
        self.assertEqual(entitled_cashflows(self.reg, after), ())
        with self.assertRaises(ValueError):
            dirty_price(self.reg, 100, after)

    def test_premium_excludes_detached_coupon_and_checks_contract_match(self):
        settle = self.reg.flows[0].record_date + timedelta(days=1)
        curve = DiscountCurve(settle, (365,), (-0.075,))
        expected = sum(math.exp(-0.075 * (f.payment_date - settle).days / 365)
                       for f in self.reg.flows[1:])
        self.assertAlmostEqual(premium(self.reg, self.donor, settle, curve), expected)
        with self.assertRaises(ValueError):
            premium(self.reg, replace(self.donor, currency="EUR"), settle, curve)
        with self.assertRaises(ValueError):
            premium(self.reg, security("C", 2, 4), settle, curve)


class CurveTests(unittest.TestCase):
    def setUp(self):
        self.settle = d("2025-07-14")
        instruments = [security("A", 2, 7, "regular"), security("B", 2, 8, "donor"),
                       security("Y1", 1, 5), security("Y3", 3, 5.2)]
        self.bonds = {b.symbol: b for b in instruments}

    def clean(self, symbol, curve):
        bond = self.bonds[symbol]
        pv = sum(amount * curve.discount(day) for day, amount in entitled_cashflows(bond, self.settle))
        return (pv - accrued_interest(bond, self.settle)) * 100 / bond.nominal

    def test_bootstrap_recovers_known_curve_and_excludes_pair_and_other_currency(self):
        days = tuple((self.bonds[k].flows[-1].payment_date - self.settle).days for k in ("Y1", "Y3"))
        curve = DiscountCurve(self.settle, days, (-0.05, -0.21))
        self.bonds["EUR"] = security("EUR", 4, 12, currency="EUR")
        self.bonds["OTHER_DONOR"] = security("OTHER_DONOR", 4, 12, role="donor")
        prices = {k: self.clean(k, curve) for k in self.bonds}
        prices.update(A=12, B=190, EUR=101, OTHER_DONOR=99)
        fit = fit_curves(self.bonds, prices, self.settle, "A", "B")
        self.assertEqual(fit.symbols, ("Y1", "Y3"))
        self.assertEqual(fit.support, "bracketed")
        for calculated, actual in zip(fit.primary.log_discounts, curve.log_discounts):
            self.assertAlmostEqual(calculated, actual)
        self.assertLess(fit.primary_rmse, 1e-10)
        self.assertGreater(fit.alternative_rmse, 0)

    def test_single_control_and_no_control(self):
        fit = fit_curves(self.bonds, {"Y1": 100}, self.settle, "A", "B")
        self.assertIn("beyond_last_benchmark", fit.support)
        self.assertIn("single_maturity", fit.support)
        for flow in self.bonds["A"].flows:
            self.assertAlmostEqual(fit.primary.discount(flow.payment_date),
                                   fit.alternative.discount(flow.payment_date))
        with self.assertRaises(CurveUnavailable):
            fit_curves(self.bonds, {"A": 101, "B": 103}, self.settle, "A", "B")

    def test_duplicate_maturity_matches_mean_dirty_price(self):
        self.bonds["Y1b"] = replace(self.bonds["Y1"], symbol="Y1b", isin="Y1b")
        prices = {"Y1": 99, "Y1b": 101}
        fit = fit_curves(self.bonds, prices, self.settle, "A", "B")
        self.assertAlmostEqual(fit.primary_rmse, 1)
        self.assertAlmostEqual(self.clean("Y1", fit.primary), 100)


if __name__ == "__main__":
    unittest.main()
