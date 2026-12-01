"""Rebuild the FIDELIS study from the CSV inputs, without network access."""

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from pricing import (CurveUnavailable, accrued_interest, fit_curves, is_bond_trading_day, is_trading_day,
                     load_bonds, premium, settlement_date)
from monthly import monthly_analysis
from quotes import pair_time_quality
from switches import compare_periods, evaluate_switch, relative_value, summarize_switch_days


ROOT = Path(__file__).resolve().parent


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def write_csv(path, rows):
    columns = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: format(v, ".12g") if isinstance(v, float) else v for k, v in row.items()})


def group_prices(rows, date_field, price_field):
    prices = defaultdict(dict)
    for row in rows:
        group = prices[row[date_field]]
        symbol = row["symbol"]
        if symbol in group:
            raise ValueError(f"Duplicate observation for {symbol} on {row[date_field]}")
        if row.get(price_field) and all(float(row.get(key) or 1) > 0 for key in ("trades", "volume")):
            price = float(row[price_field])
            if not math.isfinite(price) or price <= 0:
                raise ValueError(f"Invalid {price_field} for {symbol}: {price}")
            group[symbol] = price
    return prices


def sessions(first, last, currency):
    day = first
    while day <= last:
        if is_trading_day(day, currency):
            yield day
        day += timedelta(days=1)


def matched_pairs(bonds):
    groups = defaultdict(list)
    for bond in bonds.values():
        if bond.pair_id:
            groups[bond.pair_id].append(bond)
    pairs = []
    for pair_id, group in sorted(groups.items()):
        if len(group) != 2 or sum(b.role == "donor" for b in group) != 1:
            raise ValueError(f"Incomplete pair {pair_id}")
        ordinary, donor = sorted(group, key=lambda b: b.role == "donor")
        if ordinary.listing_date != donor.listing_date or ordinary.coupon_pct >= donor.coupon_pct:
            raise ValueError(f"Inconsistent matched issues for {pair_id}")
        pairs.append((ordinary, donor))
    return pairs


def valuation(bonds, prices, day, ordinary, donor):
    settle = settlement_date(day, ordinary.currency)
    eligible_prices = {symbol: price for symbol, price in prices.items()
                       if symbol in bonds and bonds[symbol].currency == ordinary.currency
                       and is_bond_trading_day(bonds[symbol], day)}
    row = dict(settlement=settle, fair=None, fair_alt=None, curve_status="no_controls",
               curve_symbols="", controls=0, maturities=0, min_knot_days=None,
               max_knot_days=None, fit_rmse=None, alt_rmse=None)
    try:
        fit = fit_curves(bonds, eligible_prices, settle, ordinary.symbol, donor.symbol)
    except CurveUnavailable as error:
        if any(s in bonds and bonds[s].currency == ordinary.currency and bonds[s].role != "donor"
               and s != ordinary.symbol and settle <= bonds[s].flows[-1].record_date for s in eligible_prices):
            row["curve_status"] = "fit_failed: " + str(error)
        return row
    return dict(settlement=settle, fair=premium(ordinary, donor, settle, fit.primary),
                fair_alt=premium(ordinary, donor, settle, fit.alternative), curve_status=fit.support,
                curve_symbols=" ".join(fit.symbols), controls=len(fit.symbols),
                maturities=len(fit.primary.knot_days), min_knot_days=min(fit.primary.knot_days),
                max_knot_days=max(fit.primary.knot_days), fit_rmse=fit.primary_rmse,
                alt_rmse=fit.alternative_rmse)


def daily_panel(bonds, pairs, history, coverage, last):
    panel = []
    for ordinary, donor in pairs:
        for day in sessions(ordinary.listing_date, min(last, ordinary.maturity_date), ordinary.currency):
            if not is_bond_trading_day(ordinary, day):
                continue
            prices = history.get(day.isoformat(), {})
            mark = valuation(bonds, prices, day, ordinary, donor)
            settle = mark["settlement"]
            regular_price = prices.get(ordinary.symbol)
            donor_price = prices.get(donor.symbol)
            measured = regular_price is not None and donor_price is not None
            relative = dict(observed_premium=None, residual=None, residual_bps=None)
            if measured:
                relative = relative_value(regular_price, donor_price,
                                          ordinary_accrued=accrued_interest(ordinary, settle),
                                          donor_accrued=accrued_interest(donor, settle),
                                          fair_premium=mark["fair"], nominal=ordinary.nominal)
            panel.append(dict(pair_id=ordinary.pair_id, currency=ordinary.currency, trade_date=day,
                              listing_date=ordinary.listing_date, ordinary=ordinary.symbol, donor=donor.symbol,
                              coverage=coverage.get(day.isoformat(), "unobserved"), both_traded=measured,
                              ordinary_clean=regular_price, donor_clean=donor_price, **relative, **mark))
    return panel


def midpoint(quote):
    try:
        bid, ask = float(quote["bid"]), float(quote["ask"])
        if 0 < bid <= ask and min(float(quote["bid_size"]), float(quote["ask_size"])) >= 1:
            return (bid + ask) / 2
    except (ValueError, KeyError, TypeError):
        pass
    return None


def quote_panel(bonds, pairs, data_dir, fee):
    captures = defaultdict(dict)
    files = [data_dir / "quotes.csv", *sorted((data_dir / "captures").glob("*.csv"))]
    for path in files:
        for row in read_csv(path):
            capture = captures[row["capture_id"]]
            if row["symbol"] in capture:
                raise ValueError(f"Duplicate quote for {row['symbol']} in {row['capture_id']}")
            capture[row["symbol"]] = row
    controls = defaultdict(dict)
    for row in read_csv(data_dir / "control_quotes.csv"):
        mid = midpoint(row)
        if mid is not None:
            controls[datetime.fromisoformat(row["quote_time"])][row["symbol"]] = mid
    result = []
    for capture in captures.values():
        for ordinary, donor in pairs:
            regular_quote, donor_quote = capture.get(ordinary.symbol), capture.get(donor.symbol)
            if not (regular_quote or donor_quote):
                continue
            observed = regular_quote or donor_quote
            stamp = observed.get("quote_time")
            day = datetime.fromisoformat(stamp).date() if stamp else date.fromisoformat(observed["capture_date"])
            if not is_bond_trading_day(ordinary, day):
                continue
            prices = {}
            if regular_quote and donor_quote:
                gate = pair_time_quality(regular_quote, donor_quote)
                if gate in {"closing_snapshot", "continuous_archive", "continuous_delayed"}:
                    stamp = datetime.fromisoformat(regular_quote["quote_time"])
                    if stamp == datetime.fromisoformat(donor_quote["quote_time"]):
                        prices.update(controls.get(stamp, {}))
                    for symbol, quote in capture.items():
                        mid = midpoint(quote)
                        if mid is not None and all(pair_time_quality(leg, quote) == gate
                                                   for leg in (regular_quote, donor_quote)):
                            prices[symbol] = mid
            mark = valuation(bonds, prices, day, ordinary, donor)
            settle = mark["settlement"]
            costs = evaluate_switch(regular_quote, donor_quote, ordinary_accrued=accrued_interest(ordinary, settle),
                                    donor_accrued=accrued_interest(donor, settle), fair_premium=mark["fair"],
                                    nominal=ordinary.nominal, fee_bps=fee,
                                    pair_id=ordinary.pair_id, currency=ordinary.currency)
            result.extend({**cost, **mark} for cost in costs)
    return result


def run(data_dir, output, fee):
    bonds = load_bonds(data_dir)
    pairs = matched_pairs(bonds)
    history = group_prices(read_csv(data_dir / "history.csv"), "date", "clean_close")
    coverage = {r["date"]: r["coverage_type"] for r in read_csv(data_dir / "history_sessions.csv")}
    monthly = group_prices(read_csv(data_dir / "monthly.csv"), "month", "clean_avg")
    quotes = quote_panel(bonds, pairs, data_dir, fee)
    end = max(date.fromisoformat(d) for d in set(coverage) | {r["trade_date"] for r in quotes} if d)
    daily = daily_panel(bonds, pairs, history, coverage, end)
    months, monthly_periods, monthly_inference = monthly_analysis(bonds, pairs, monthly)
    periods, inference = compare_periods(daily)
    expected = [(r["pair_id"], r["currency"], r["trade_date"]) for r in daily]
    quote_days = summarize_switch_days(quotes, expected)
    output.mkdir(parents=True, exist_ok=True)
    for filename, rows in [("daily.csv", daily), ("monthly_spreads.csv", months), ("switches.csv", quotes),
                           ("quote_coverage.csv", quote_days), ("listing_windows.csv", periods),
                           ("monthly_windows.csv", monthly_periods)]:
        write_csv(output / filename, rows)
    (output / "listing_inference.json").write_text(json.dumps(inference, indent=2) + "\n", encoding="utf-8")
    (output / "monthly_inference.json").write_text(json.dumps(monthly_inference, indent=2) + "\n", encoding="utf-8")
    from report import make_report
    make_report(output, pairs, daily, months, quotes, quote_days, inference, monthly_periods, monthly_inference, fee)
    return len(pairs), len(months), sum(r["residual"] is not None for r in daily)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs")
    parser.add_argument("--fee-bps", type=float, default=10.0, help="Fee per leg in basis points of dirty value")
    args = parser.parse_args()
    if not math.isfinite(args.fee_bps) or args.fee_bps < 0:
        parser.error("--fee-bps must be finite and nonnegative")
    n, months, days = run(args.data, args.output, args.fee_bps)
    print(f"{n} issue pairs; {months} published monthly spreads; {days} valued same-day pairs.")
