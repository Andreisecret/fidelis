"""Descriptive marks from published monthly mean clean prices."""

import calendar
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean, median

import numpy as np

from pricing import (CurveUnavailable, DiscountCurve, accrued_interest, fit_curves, is_bond_trading_day,
                     is_trading_day, premium, settlement_date)


def monotone_curve(curve):
    """Least-squares projection of log discounts with equal weight per maturity.

    Pool adjacent violating blocks until the log discounts are nonincreasing.
    Capping each block mean at zero enforces the fixed settlement anchor D(0)=1.
    """
    blocks = []
    for value in curve.log_discounts:
        total, count = value, 1
        while blocks and blocks[-1][0] / blocks[-1][1] < total / count:
            previous, size = blocks.pop()
            total += previous
            count += size
        blocks.append((total, count))
    projected = tuple(min(0.0, total / count) for total, count in blocks for _ in range(count))
    return DiscountCurve(curve.settlement, curve.knot_days, projected)


def minimum_forward_pct(curve):
    """Smallest annualized continuously compounded forward between adjacent knots."""
    days = (0,) + curve.knot_days
    logs = (0.0,) + curve.log_discounts
    return min(-36500 * (y - x) / (b - a) for a, b, x, y in zip(days, days[1:], logs, logs[1:]))


def _sessions(month_start, currency):
    month_days = calendar.monthrange(month_start.year, month_start.month)[1]
    days = (month_start + timedelta(days=i) for i in range(month_days))
    return [(day, settlement_date(day, currency)) for day in days if is_trading_day(day, currency)]


def _anniversary(day):
    year = day.year + (day.month == 12)
    month = day.month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _monthly_row(bonds, regular, donor, month, prices, sessions):
    listing = max(regular.listing_date, donor.listing_date)
    final_record = regular.flows[-1].record_date
    active = [(t, s) for t, s in sessions if t >= listing and is_bond_trading_day(regular, t)]
    if not active:
        return None
    first_trade, _ = active[0]
    _, last_settlement = active[-1]
    mark, settle = active[(len(active) - 1) // 2]
    month_start = date.fromisoformat(month + "-01")
    if month == listing.strftime("%Y-%m"):
        phase = "listing_month"
    elif sessions[-1][1] > final_record or regular.maturity_date <= sessions[-1][1]:
        phase = "redemption_month"
    elif month_start < _anniversary(listing):
        phase = "overlap"
    else:
        phase = "later"

    p_regular, p_donor = prices[regular.symbol], prices[donor.symbol]
    observed = (p_donor - p_regular) * regular.nominal / 100
    row = dict(month=month, pair_id=regular.pair_id, currency=regular.currency,
               ordinary_symbol=regular.symbol, donor_symbol=donor.symbol, listing_date=listing.isoformat(),
               window_start=first_trade.isoformat(), window_end=active[-1][0].isoformat(),
               active_sessions=len(active), mark_date=mark.isoformat(), settlement_date=settle.isoformat(),
               phase=phase, ordinary_clean_mean=p_regular, donor_clean_mean=p_donor,
               observed_clean_premium=observed, fair_clean_premium=None, alternative_fair_clean_premium=None,
               residual_bps=None, alternative_residual_bps=None, n_controls=0, control_symbols="",
               curve_support="", primary_rmse=None, alternative_rmse=None, status="no_curve",
               min_forward_pct=None, monotone_fair_clean_premium=None, monotone_residual_bps=None)
    # A bulletin gives a single mean per security. Restrict its use to bonds
    # eligible throughout the target's active window, including final settlement.
    controls = {
        symbol: price for symbol, price in prices.items() if symbol in bonds
        and bonds[symbol].listing_date <= first_trade
        and last_settlement <= bonds[symbol].flows[-1].record_date
        and bonds[symbol].currency == regular.currency and is_bond_trading_day(bonds[symbol], mark)
    }
    try:
        fit = fit_curves(bonds, controls, settle, regular.symbol, donor.symbol)
    except CurveUnavailable as error:
        row["curve_support"] = str(error)
        return row
    accrued_difference = accrued_interest(donor, settle) - accrued_interest(regular, settle)
    fair = premium(regular, donor, settle, fit.primary) - accrued_difference
    alternative = premium(regular, donor, settle, fit.alternative) - accrued_difference
    monotone = premium(regular, donor, settle, monotone_curve(fit.primary)) - accrued_difference
    row.update(fair_clean_premium=fair, alternative_fair_clean_premium=alternative,
               residual_bps=(observed - fair) * 10_000 / regular.nominal,
               alternative_residual_bps=(observed - alternative) * 10_000 / regular.nominal,
               n_controls=len(fit.symbols), control_symbols="|".join(fit.symbols), curve_support=fit.support,
               primary_rmse=fit.primary_rmse, alternative_rmse=fit.alternative_rmse, status="valued",
               min_forward_pct=minimum_forward_pct(fit.primary), monotone_fair_clean_premium=monotone,
               monotone_residual_bps=(observed - monotone) * 10_000 / regular.nominal)
    return row


def _pair_statistics(pairs, rows):
    samples = defaultdict(list)
    for row in rows:
        if row["residual_bps"] is not None:
            samples[row["pair_id"], row["phase"]].append(row)
    per_pair = []
    for regular, donor in pairs:
        key = regular.pair_id
        listing = samples[key, "listing_month"]
        later = samples[key, "later"]
        first_record = regular.flows[0].record_date.isoformat()
        before_detachment = [row for row in later if row["settlement_date"] <= first_record]
        def magnitude(observations, model="residual_bps"):
            return mean(abs(row[model]) for row in observations)
        early_mean = magnitude(listing) if listing else None
        late_mean = magnitude(later) if later else None
        def change(late_rows, model="residual_bps"):
            return magnitude(late_rows, model) - magnitude(listing, model) if listing and late_rows else None
        per_pair.append(dict(pair_id=key, currency=regular.currency,
                             offer_month=max(regular.listing_date, donor.listing_date).strftime("%Y-%m"),
                             n_listing=len(listing), n_later=len(later), listing_mean_abs_bps=early_mean,
                             later_mean_abs_bps=late_mean, change_bps=change(later),
                             alternative_change_bps=change(later, "alternative_residual_bps"),
                             monotone_change_bps=change(later, "monotone_residual_bps"),
                             constant_coupon_count_change_bps=change(before_detachment)))
    included = [r for r in per_pair if r["change_bps"] is not None]
    changes = [r["change_bps"] for r in included]
    same_count = [r["constant_coupon_count_change_bps"] for r in included
                  if r["constant_coupon_count_change_bps"] is not None]
    offers = sorted({r["offer_month"] for r in included})
    pair_means = [(sum(changes) - v) / (len(changes) - 1) for v in changes] if len(changes) > 1 else []
    offer_means = [mean(r["change_bps"] for r in included if r["offer_month"] != o)
                   for o in offers] if len(offers) > 1 else []
    low, high = None, None
    if len(changes) >= 2:
        # Conditional on these selected issue pairs. Resample whole pairs,
        # preserving all their monthly observations and the within-pair contrast.
        rng = np.random.default_rng(20261201)
        draws = rng.choice(sorted(changes), size=(20_000, len(changes)), replace=True)
        low, high = map(float, np.quantile(draws.mean(axis=1), [.025, .975]))
    forwards = [row["min_forward_pct"] for row in rows if row["min_forward_pct"] is not None]
    summary = dict(n_pairs=len(per_pair), n_pairs_both=len(changes), n_offer_months=len(offers),
                   mean_paired_change_bps=mean(changes) if changes else None,
                   constant_coupon_count_change_bps=mean(same_count) if same_count else None,
                   constant_coupon_count_pairs=len(same_count),
                   alternative_mean_paired_change_bps=mean(r["alternative_change_bps"] for r in included)
                   if included else None, bootstrap_pair_low_bps=low, bootstrap_pair_high_bps=high,
                   monotone_mean_paired_change_bps=mean(r["monotone_change_bps"] for r in included)
                   if included else None, n_negative_forward=sum(f < 0 for f in forwards),
                   worst_forward_pct=min(forwards, default=None),
                   median_paired_change_bps=median(changes) if changes else None,
                   loo_pair_low_bps=min(pair_means, default=None), loo_pair_high_bps=max(pair_means, default=None),
                   loo_offer_low_bps=min(offer_means, default=None), loo_offer_high_bps=max(offer_means, default=None))
    return per_pair, summary


def monthly_analysis(bonds, pairs, monthly_prices):
    """Value mean-to-mean premium gaps at the earlier middle eligible session.

    Monthly means of different bonds can reflect different trading dates and
    sizes. A model fitted to those means is retrospective, including information
    from after the midpoint. A row is reported only when both means are present.
    """
    pairs = list(pairs)
    rows = []
    for month, prices in sorted(monthly_prices.items()):
        month_start = date.fromisoformat(month + "-01")
        calendars = {}
        for regular, donor in pairs:
            if regular.symbol not in prices or donor.symbol not in prices:
                continue
            currency = regular.currency
            if currency not in calendars:
                calendars[currency] = _sessions(month_start, currency)
            row = _monthly_row(bonds, regular, donor, month, prices, calendars[currency])
            if row:
                rows.append(row)
    per_pair, summary = _pair_statistics(pairs, rows)
    return rows, per_pair, summary
