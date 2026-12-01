"""Settlement, accrued interest and coupon-strip valuation for annual FIDELIS bonds."""

import csv
import math
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from scipy.optimize import brentq


def _dates(values):
    return frozenset(date.fromisoformat(value) for value in values.split())


# Romanian CSD local cash settlement and T2S delivery-versus-payment calendars.
# https://www.depozitarulcentral.ro/DespreNoi/OrarOperatiuni
# https://www.roclear.ro/Download?ID=10309&Lang=ro-RO
# https://www.depozitarulcentral.ro/Download?ID=11136&Lang=ro-RO
# BVB can close for trading while euro transfers on T2S continue.
_LOCAL_CLOSURES = _dates("""
    2025-01-01 2025-01-02 2025-01-06 2025-01-07 2025-01-24 2025-04-18
    2025-04-21 2025-05-01 2025-06-09 2025-08-15 2025-12-01 2025-12-24
    2025-12-25 2025-12-26 2025-12-31
    2026-01-01 2026-01-02 2026-01-06 2026-01-07 2026-04-10 2026-04-13
    2026-05-01 2026-06-01 2026-11-30 2026-12-01 2026-12-24 2026-12-25
    2026-12-31
""")
_T2S_CLOSURES = _dates("""
    2025-01-01 2025-04-18 2025-04-21 2025-05-01 2025-12-25 2025-12-26
    2026-01-01 2026-04-03 2026-04-06 2026-05-01 2026-12-25
""")


def _settlement_business_day(day, currency):
    if day.year not in (2025, 2026):
        raise ValueError(f"No verified settlement calendar for {day.year}")
    if currency not in ("RON", "EUR"):
        raise ValueError(f"Unknown settlement currency {currency}")
    closures = _LOCAL_CLOSURES if currency == "RON" else _T2S_CLOSURES
    return day.weekday() < 5 and day not in closures


def is_trading_day(day, currency):
    """A BVB session requires a local trading day and currency availability."""
    return _settlement_business_day(day, currency) and _settlement_business_day(day, "RON")


def settlement_date(trade_date, currency):
    """Apply T+2 on the local RON or T2S EUR settlement calendar (2025/26)."""
    if not is_trading_day(trade_date, currency):
        raise ValueError(f"No BVB session for {currency} on {trade_date}")
    settle = trade_date
    remaining = 2
    while remaining:
        settle += timedelta(days=1)
        if _settlement_business_day(settle, currency):
            remaining -= 1
    return settle


@dataclass(frozen=True)
class Cashflow:
    accrual_start: date
    accrual_end: date
    record_date: date
    payment_date: date
    coupon: float
    principal: float


@dataclass(frozen=True)
class Bond:
    symbol: str
    isin: str
    currency: str
    nominal: float
    coupon_pct: float
    issue_date: date
    listing_date: date
    maturity_date: date
    pair_id: str
    role: str
    flows: tuple[Cashflow, ...]


def is_bond_trading_day(bond, day):
    """Conservative eligible session under BVB Art. 220 and the FIDELIS maturity suspension.

    The study excludes executions through the payment day if T+2 settlement has
    passed record. This also removes the two-session boundary where execution and
    record-date ownership can disagree. Calendar years are checked only as needed.
    """
    if not bond.listing_date <= day <= bond.flows[-1].record_date:
        return False
    if not is_trading_day(day, bond.currency):
        return False
    settle = settlement_date(day, bond.currency)
    if settle > bond.flows[-1].record_date:
        return False
    if any(f.record_date < settle and day <= f.payment_date for f in bond.flows):
        return False
    # Suspending seven local business days before maturity is a separate
    # prospectus rule, even if a future contract specifies a different record date.
    days_to_maturity = (bond.maturity_date - day).days
    if days_to_maturity <= 30:
        working_days = sum(_settlement_business_day(day + timedelta(days=i), "RON")
                           for i in range(days_to_maturity))
        if working_days <= 7:
            return False
    return True


def load_bonds(data_dir):
    data_dir = Path(data_dir)
    schedules = defaultdict(list)
    with (data_dir / "cashflows.csv").open(newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            dates = [date.fromisoformat(row[key]) for key in
                     ("accrual_start", "accrual_end", "record_date", "payment_date")]
            schedules[row["symbol"]].append(Cashflow(*dates, float(row["coupon"]), float(row["principal"])))
    bonds = {}
    with (data_dir / "securities.csv").open(newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            symbol = row["symbol"]
            if symbol in bonds:
                raise ValueError(f"Duplicate security {symbol}")
            flows = tuple(sorted(schedules.pop(symbol, ()), key=lambda flow: flow.accrual_start))
            dates = [date.fromisoformat(row[key]) for key in ("issue_date", "listing_date", "maturity_date")]
            bond = Bond(symbol, row["isin"], row["currency"], float(row["nominal"]), float(row["coupon_pct"]),
                        *dates, row["pair_id"], row["role"], flows)
            _validate_schedule(bond)
            bonds[symbol] = bond
    if schedules:
        raise ValueError(f"Schedules with no security: {sorted(schedules)}")
    return bonds


def _validate_schedule(bond):
    start = bond.issue_date
    if not bond.flows or bond.nominal <= 0 or bond.currency not in ("RON", "EUR"):
        raise ValueError(f"Incomplete terms for {bond.symbol}")
    for flow in bond.flows:
        if not (flow.accrual_start == start <= flow.record_date < flow.accrual_end <= flow.payment_date):
            raise ValueError(f"Invalid coupon dates for {bond.symbol}: {flow}")
        if not (0 <= flow.coupon and 0 <= flow.principal):
            raise ValueError(f"Invalid cash amount for {bond.symbol}")
        start = flow.accrual_end
    if (start != bond.maturity_date or bond.flows[-1].principal != bond.nominal
            or any(flow.principal for flow in bond.flows[:-1])):
        raise ValueError(f"Invalid bullet repayment for {bond.symbol}")


def accrued_interest(bond, settle):
    """ACT/ACT in unit currency. After record the detached coupon is subtracted
    for analytical marks; eligible trading observations exclude that interval.
    """
    for flow in bond.flows:
        if flow.accrual_start <= settle < flow.accrual_end:
            fraction = (settle - flow.accrual_start).days / (flow.accrual_end - flow.accrual_start).days
            if settle > flow.record_date:
                fraction -= 1
            return flow.coupon * fraction
    raise ValueError(f"Settlement {settle} outside the coupon schedule for {bond.symbol}")


def dirty_price(bond, clean_pct, settle):
    """Convert a clean percentage to a dirty mark in issue currency, before fees.
    Executable observations also require an eligible instrument trading date.
    """
    if not math.isfinite(clean_pct) or clean_pct <= 0:
        raise ValueError(f"Invalid clean price for {bond.symbol}: {clean_pct}")
    if settle > bond.flows[-1].record_date:
        raise ValueError(f"Final redemption no longer transfers for {bond.symbol}")
    return bond.nominal * clean_pct / 100 + accrued_interest(bond, settle)


def entitled_cashflows(bond, settle):
    """Coupon and principal entitlements pass to the holder on record date."""
    return tuple((f.payment_date, f.coupon + f.principal) for f in bond.flows if settle <= f.record_date)


def _check_pair(regular, donor):
    def dates_and_principal(bond):
        return [(f.accrual_start, f.accrual_end, f.record_date, f.payment_date, f.principal) for f in bond.flows]

    if (regular.symbol == donor.symbol or regular.nominal != donor.nominal or regular.currency != donor.currency
            or dates_and_principal(regular) != dates_and_principal(donor)):
        raise ValueError(f"Unmatched contracts: {regular.symbol}, {donor.symbol}")


@dataclass(frozen=True)
class DiscountCurve:
    settlement: date
    knot_days: tuple[int, ...]
    log_discounts: tuple[float, ...]

    def log_discount(self, day):
        """Interpolate log D from D(0)=1 and hold the final spot rate beyond the last knot."""
        if day < 0:
            raise ValueError("A discount factor requires a future payment")
        ends = self.knot_days
        logs = self.log_discounts
        i = bisect_left(ends, day)
        if i == len(ends):
            return logs[-1] * day / ends[-1]
        left, left_value = (ends[i - 1], logs[i - 1]) if i else (0, 0.0)
        return left_value + (logs[i] - left_value) * (day - left) / (ends[i] - left)

    def discount(self, payment_date):
        return math.exp(self.log_discount((payment_date - self.settlement).days))


def premium(regular, donor, settle, curve):
    """PV per bond of the donor coupons acquired on settlement."""
    _check_pair(regular, donor)
    if curve.settlement != settle:
        raise ValueError("Coupon and curve settlement dates differ")
    if not regular.issue_date <= settle <= regular.flows[-1].record_date:
        raise ValueError("No outstanding matched position at settlement")
    return sum((d.coupon - r.coupon) * curve.discount(d.payment_date)
               for r, d in zip(regular.flows, donor.flows) if settle <= d.record_date)


class CurveUnavailable(ValueError):
    """The available same-currency benchmark prices cannot identify a curve."""


@dataclass(frozen=True)
class CurveFit:
    primary: DiscountCurve
    alternative: DiscountCurve
    symbols: tuple[str, ...]
    support: str
    primary_rmse: float
    alternative_rmse: float


def _root(function):
    # Solve for log D at maturity. Working in log D keeps every discount positive
    # and makes the bracket independent of the bond's time to maturity.
    if function(-20) >= 0 or function(5) <= 0:
        raise CurveUnavailable("Benchmark prices admit no positive discount knot in the calibration range")
    return brentq(function, -20.0, 5.0, xtol=1e-13)


def _bootstrap(by_maturity, settle):
    days, logs = [], []
    for maturity, instruments in sorted(by_maturity.items()):
        previous = DiscountCurve(settle, tuple(days), tuple(logs)) if days else None
        left = days[-1] if days else 0
        left_log = logs[-1] if logs else 0.0
        constant = -sum(price for _, price, _ in instruments)
        unknown = []
        for _, _, payments in instruments:
            for t, cash in payments:
                if t <= left:
                    constant += cash * math.exp(previous.log_discount(t))
                else:
                    weight = (t - left) / (maturity - left)
                    unknown.append((cash * math.exp((1 - weight) * left_log), weight))

        def error(log_discount):
            return constant + sum(cash * math.exp(weight * log_discount) for cash, weight in unknown)

        logs.append(_root(error))
        days.append(maturity)
    return DiscountCurve(settle, tuple(days), tuple(logs))


def fit_curves(bonds, close_prices, settle, regular_symbol, donor_symbol):
    """Fit independent controls from one trading session. Caller supplies its clean prices.

    Primary: bootstrap one discount factor per payment maturity. Controls sharing
    a maturity jointly match their mean dirty price per 100 face. Alternative:
    flat median of the controls' individual continuously compounded yields.
    """
    regular, donor = bonds[regular_symbol], bonds[donor_symbol]
    _check_pair(regular, donor)
    by_maturity = defaultdict(list)
    yields = []
    symbols = []
    for symbol in sorted(close_prices):
        if symbol not in bonds or symbol in (regular_symbol, donor_symbol):
            continue
        bond = bonds[symbol]
        if (bond.currency != regular.currency or bond.role == "donor"
                or not bond.listing_date <= settle <= bond.flows[-1].record_date):
            continue
        price = dirty_price(bond, close_prices[symbol], settle) * 100 / bond.nominal
        cash = entitled_cashflows(bond, settle)
        payments = [((day - settle).days, amount * 100 / bond.nominal) for day, amount in cash]
        maturity = payments[-1][0]
        log_discount = _root(lambda log_df: sum(c * math.exp(log_df * t / maturity)
                                                 for t, c in payments) - price)
        yields.append(-log_discount * 365 / maturity)
        by_maturity[maturity].append((symbol, price, payments))
        symbols.append(symbol)

    if not symbols:
        raise CurveUnavailable("No same-session, same-currency independent benchmark")
    primary = _bootstrap(by_maturity, settle)
    median_rate = median(yields)
    alternative = DiscountCurve(settle, (365,), (-median_rate,))
    target_days = [(f.payment_date - settle).days for f in regular.flows if settle <= f.record_date]
    if not target_days:
        raise ValueError("Target has no remaining entitlements")
    flags = []
    if len(by_maturity) == 1:
        flags.append("single_maturity")
    if min(target_days) < min(by_maturity):
        flags.append("before_first_benchmark")
    if max(target_days) > max(by_maturity):
        flags.append("beyond_last_benchmark")
    support = "|".join(flags) if flags else "bracketed"

    def rmse(curve):
        errors = [sum(c * math.exp(curve.log_discount(t)) for t, c in payments) - price
                  for group in by_maturity.values() for _, price, payments in group]
        return math.sqrt(sum(e * e for e in errors) / len(errors))

    return CurveFit(primary, alternative, tuple(symbols), support, rmse(primary), rmse(alternative))
