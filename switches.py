"""Cash costs for a one-for-one FIDELIS switch and issue-pair statistics."""

import calendar
from collections import defaultdict
from datetime import date, datetime
from math import comb, isfinite
from statistics import mean, median

from quotes import pair_time_quality


DIRECTIONS = ("ordinary_to_donor", "donor_to_ordinary")
IN_SESSION = {"continuous_delayed", "continuous_archive"}
DISPLAYED = IN_SESSION | {"closing_snapshot"}


def _finite(value, label):
    value = float(value)
    if not isfinite(value):
        raise ValueError(f"{label} must be finite")
    return value


def _nominal(value):
    value = _finite(value, "nominal")
    if value <= 0:
        raise ValueError("nominal must be positive")
    return value


def relative_value(ordinary_clean, donor_clean, *, ordinary_accrued, donor_accrued,
                   fair_premium, nominal=100.0):
    """Value two same-date transaction prices quoted as percentages of face."""
    face = _nominal(nominal)
    ordinary = _finite(ordinary_clean, "ordinary clean price")
    donor = _finite(donor_clean, "donor clean price")
    if min(ordinary, donor) <= 0:
        raise ValueError("transaction prices must be positive")
    premium = (donor - ordinary) * face / 100 + (
        _finite(donor_accrued, "donor accrued") - _finite(ordinary_accrued, "ordinary accrued")
    )
    residual = None if fair_premium is None else premium - _finite(fair_premium, "fair premium")
    return {"observed_premium": premium, "residual": residual,
            "residual_bps": None if residual is None else residual * 10_000 / face}


def _side(quote, side):
    try:
        price = float(quote[side])
        size = float(quote[side + "_size"])
    except (KeyError, ValueError, TypeError):
        return None
    if not (isfinite(price) and price > 0 and size.is_integer() and size > 0):
        return None
    return price, int(size)


def evaluate_switch(ordinary_quote, donor_quote, *, ordinary_accrued, donor_accrued,
                    fair_premium, fee_bps, nominal=100.0, pair_id="", currency=""):
    """Return one row per direction. All cash amounts are in the issue currency.

    The proportional fee applies separately to each dirty consideration. A
    holder can exchange one bond for one bond up to the smaller displayed size.
    Closing books have illustrative costs, but no eligible observations.
    """
    ordinary, donor = ordinary_quote or {}, donor_quote or {}
    if ordinary.get("symbol") and ordinary["symbol"] == donor.get("symbol"):
        raise ValueError("a switch requires two distinct symbols")
    face = _nominal(nominal)
    fee = _finite(fee_bps, "fee_bps")
    if fee < 0:
        raise ValueError("fee_bps must be nonnegative")
    fair = None if fair_premium is None else _finite(fair_premium, "fair premium")
    ordinary_ai = _finite(ordinary_accrued, "ordinary accrued")
    donor_ai = _finite(donor_accrued, "donor accrued")
    gate = pair_time_quality(ordinary, donor) if ordinary and donor else "missing"
    full_book = all(_side(quote, side) for quote in (ordinary, donor) for side in ("bid", "ask"))
    capture = ordinary or donor
    quote_times = [q.get("quote_time") for q in (ordinary, donor) if q.get("quote_time")]
    quote_days = set()
    for timestamp in quote_times:
        try:
            quote_days.add(datetime.fromisoformat(timestamp).date().isoformat())
        except ValueError:
            continue
    trade_date = next(iter(quote_days)) if len(quote_days) == 1 else ""
    result = []
    for direction, buy, sell, buy_ai, sell_ai, sign in [
        (DIRECTIONS[0], donor, ordinary, donor_ai, ordinary_ai, 1),
        (DIRECTIONS[1], ordinary, donor, ordinary_ai, donor_ai, -1),
    ]:
        ask, bid = _side(buy, "ask"), _side(sell, "bid")
        status = "missing_side" if gate in DISPLAYED and (not ask or not bid) else gate
        row = dict(pair_id=pair_id, currency=currency, capture_id=capture.get("capture_id", ""),
                   trade_date=trade_date, capture_date=capture.get("capture_date", ""),
                   ordinary_quote_time=ordinary.get("quote_time", ""), donor_quote_time=donor.get("quote_time", ""),
                   direction=direction, status=status,
                   full_book=bool(full_book and gate in DISPLAYED), eligible=status in IN_SESSION,
                   buy_symbol=buy.get("symbol", ""), sell_symbol=sell.get("symbol", ""),
                   fee_bps=fee, fair_premium=fair, buy_dirty=None, sell_dirty=None,
                   fees_per_bond=None, switch_cost=None, premium_threshold=None, edge_per_bond=None,
                   displayed_quantity=None, displayed_face=None, edge_at_displayed_size=None,
                   positive_after_fees=None)
        if status in DISPLAYED:
            buy_dirty, sell_dirty = ask[0] * face / 100 + buy_ai, bid[0] * face / 100 + sell_ai
            if min(buy_dirty, sell_dirty) <= 0:
                raise ValueError("dirty considerations must be positive")
            fees = (buy_dirty + sell_dirty) * fee / 10_000
            cost = buy_dirty - sell_dirty + fees
            size = min(ask[1], bid[1])
            edge = None if fair is None else sign * fair - cost
            # A floating-point rounding error at exact break-even is not a signal.
            if edge is not None and abs(edge) < 1e-12 * face:
                edge = 0.0
            row.update(buy_dirty=buy_dirty, sell_dirty=sell_dirty, fees_per_bond=fees,
                       switch_cost=cost, premium_threshold=sign * cost, edge_per_bond=edge,
                       displayed_quantity=size, displayed_face=size * face,
                       edge_at_displayed_size=None if edge is None else edge * size,
                       positive_after_fees=(edge > 0 if row["eligible"] and edge is not None else None))
        result.append(row)
    return result


def _date(value):
    return date.fromisoformat(value) if isinstance(value, str) else value


def summarize_switch_days(rows, observation_days=()):
    """Summarize each pair/direction without adding the same standing orders across snapshots.

    observation_days contains (pair_id, currency, date) for the monitored calendar.
    The frequency denominator contains days with an in-session book and a valuation
    for this direction. A qualifying day needs one snapshot with positive edge.
    """
    groups = defaultdict(lambda: defaultdict(list))
    for pair, currency, day in observation_days:
        for direction in DIRECTIONS:
            groups[pair, currency, direction][_date(day)]
    for row in rows:
        # A synchronized displayed-book day is the exchange date. Failed polls
        # belong to their capture day, even when they return yesterday's book.
        day = row["trade_date"] if row["status"] in DISPLAYED | {"missing_side"} else row["capture_date"]
        if day:
            groups[row["pair_id"], row["currency"], row["direction"]][_date(day)].append(row)
    summary = []
    for (pair, currency, direction), by_day in sorted(groups.items()):
        record = dict(pair_id=pair, currency=currency, direction=direction, calendar_days=len(by_day),
                      sampled_days=0, unobserved_days=0, no_complete_book_days=0,
                      missing_side_days=0, other_unusable_days=0, closing_only_days=0,
                      in_session_days=0, valued_in_session_days=0, positive_days=0,
                      positive_fraction=None, max_positive_displayed_quantity=None,
                      max_positive_displayed_face=None)
        positive = []
        for snapshots in by_day.values():
            observed = [r for r in snapshots if r["capture_id"]]
            if not observed:
                record["unobserved_days"] += 1
                continue
            record["sampled_days"] += 1
            if not any(r["full_book"] for r in observed):
                record["no_complete_book_days"] += 1
            if any(r["eligible"] for r in observed):
                record["in_session_days"] += 1
            elif any(r["status"] == "closing_snapshot" for r in observed):
                record["closing_only_days"] += 1
            elif any(r["status"] == "missing_side" for r in observed):
                record["missing_side_days"] += 1
            else:
                record["other_unusable_days"] += 1
            valued = [r for r in observed if r["eligible"] and r["positive_after_fees"] is not None]
            if valued:
                record["valued_in_session_days"] += 1
            gain = [r for r in valued if r["positive_after_fees"]]
            if gain:
                record["positive_days"] += 1
                positive.extend(gain)
        if record["valued_in_session_days"]:
            record["positive_fraction"] = record["positive_days"] / record["valued_in_session_days"]
        if positive:
            record["max_positive_displayed_quantity"] = max(r["displayed_quantity"] for r in positive)
            record["max_positive_displayed_face"] = max(r["displayed_face"] for r in positive)
        summary.append(record)
    return summary


def _month_after(day):
    year, month = day.year + (day.month == 12), day.month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def compare_periods(rows):
    """Compare mean absolute residuals before and from the first monthly anniversary.

    Pool only within-pair changes, giving each complete issue pair equal weight.
    The exact two-sided sign test omits zero changes. The order-statistic interval
    bounds the population median under independent, representative issue pairs.
    Fewer than six pairs cannot give a bounded distribution-free 95% interval.
    """
    periods = defaultdict(lambda: ([], []))
    seen = set()
    for row in rows:
        pair, currency = row["pair_id"], row["currency"]
        day, listing = _date(row["trade_date"]), _date(row["listing_date"])
        if day < listing:
            raise ValueError(f"{pair} observation predates listing")
        if (pair, currency, day) in seen:
            raise ValueError(f"duplicate pair-day for {pair} on {day}")
        seen.add((pair, currency, day))
        samples = periods[pair, currency]
        if row["residual_bps"] is not None:
            samples[day >= _month_after(listing)].append(abs(_finite(row["residual_bps"], "residual_bps")))
    paired = []
    changes = []
    for (pair, currency), (early, late) in sorted(periods.items()):
        change = mean(late) - mean(early) if early and late else None
        if change is not None:
            changes.append(change)
        paired.append(dict(pair_id=pair, currency=currency, days_first_month=len(early), days_later=len(late),
                           mean_abs_first_month_bps=mean(early) if early else None,
                           mean_abs_later_bps=mean(late) if late else None, change_bps=change))
    n = len(changes)
    nonzero = [x for x in changes if x]
    m = len(nonzero)
    positives = sum(x > 0 for x in nonzero)
    small_tail = min(positives, m - positives)
    p = min(1.0, 2 * sum(comb(m, i) for i in range(small_tail + 1)) / 2**m) if m else None
    deleted = [(sum(changes) - item) / (n - 1) for item in changes] if n > 1 else []
    lo, hi, coverage = None, None, None
    ordered = sorted(changes)
    tail = 0
    for rank in range(n // 2):
        tail += comb(n, rank)
        confidence = 1 - 2 * tail / 2**n
        if confidence < .95:
            break
        lo, hi, coverage = ordered[rank], ordered[-1 - rank], confidence
    overall = dict(n_pairs=len(paired), n_pairs_both=n, mean_paired_change_bps=mean(changes) if n else None,
                   median_paired_change_bps=median(changes) if n else None,
                   loo_mean_low_bps=min(deleted) if deleted else None,
                   loo_mean_high_bps=max(deleted) if deleted else None,
                   sign_test_n=m, sign_test_p=p, median_ci95_low_bps=lo,
                   median_ci95_high_bps=hi, median_ci95_coverage=coverage)
    return paired, overall
