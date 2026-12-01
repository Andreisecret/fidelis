"""Figures and self-contained HTML for the FIDELIS study."""

import base64
import io
from collections import defaultdict
from datetime import date
from html import escape
from statistics import median

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


INK, BLUE, ORANGE, GRAY = "#202c34", "#16637a", "#b55420", "#637483"


def fmt(value, digits=2):
    return "—" if value is None else f"{value:,.{digits}f}"


def table(head, rows):
    labels = "".join(f'<th scope="col">{escape(str(h))}</th>' for h in head)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{labels}</tr></thead><tbody>{body}</tbody></table></div>'


def date_ticks(axis):
    locator = mdates.AutoDateLocator(minticks=2, maxticks=6)
    axis.xaxis.set_major_locator(locator)
    axis.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))


def pair_figure(regular, donor, months, days, quotes):
    dates = [date.fromisoformat(r["month"] + "-01") for r in months]
    same_day = [r for r in days if r["observed_premium"] is not None]
    bands = defaultdict(dict)
    for r in quotes:
        if r["premium_threshold"] is not None:
            bands[r["trade_date"], r["capture_id"]][r["direction"]] = r
    has_daily = bool(same_day or bands)
    fig, axes = plt.subplots(1 + int(bool(months) and has_daily), 1, squeeze=False,
                             figsize=(9.0, 5.3 if months and has_daily else 3.2), layout="constrained")
    fig.suptitle(f"{regular.symbol} / {donor.symbol}   ·   due {regular.maturity_date:%d %b %Y}",
                 fontsize=12, fontweight="bold", color=INK)
    first, last = axes[0, 0], axes[-1, 0]
    for ax in axes.flat:
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["bottom", "left"]].set_color("#bcc8ce")
        ax.grid(axis="y", alpha=.28, linewidth=.6)
        ax.set_axisbelow(True)
        ax.tick_params(labelsize=8, length=3)
        ax.set_ylabel(f"{regular.currency} per bond", fontsize=9)
    if months:
        first.plot(dates, [r["observed_clean_premium"] for r in months], color=INK,
                   marker="o", markersize=3.5, linewidth=1.2, label="Difference of monthly clean means")
        first.plot(dates, [r["fair_clean_premium"] for r in months], color=BLUE,
                   marker=".", linewidth=1.4, label="Model at mid-period")
        first.plot(dates, [r["alternative_fair_clean_premium"] for r in months], color=ORANGE,
                   marker=".", linestyle=":", linewidth=1, label="Flat-yield check")
        first.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, 1.24), fontsize=8, ncol=3)
        first.set_xlabel("BVB bulletin month", fontsize=8)
        date_ticks(first)
    if has_daily:
        last.scatter([r["trade_date"] for r in same_day], [r["observed_premium"] for r in same_day],
                     s=20, facecolor=INK, zorder=4)
        fits = [r for r in same_day if r["fair"] is not None]
        last.scatter([r["trade_date"] for r in fits], [r["fair"] for r in fits], marker="+", s=36,
                     color=BLUE, zorder=4)
        has_marks = False
        for (day, _), sides in bands.items():
            x = date.fromisoformat(day)
            endpoints = [r["premium_threshold"] for r in sides.values()]
            if len(endpoints) == 2:
                last.vlines(x, min(endpoints), max(endpoints), color=GRAY, linewidth=2)
            last.scatter([x] * len(endpoints), endpoints, marker="_", color=GRAY, s=90)
            fair = next(iter(sides.values()))["fair"]
            if fair is not None:
                last.scatter(x, fair, marker="D", s=32, facecolor="white", edgecolor=ORANGE, zorder=6)
                has_marks = True
        entries = []
        if same_day:
            entries.append(("o", INK, "Dirty last-trade gap"))
        if fits:
            entries.append(("+", BLUE, "Model from trades"))
        if bands:
            entries.append(("|", GRAY, "Switch thresholds"))
        if has_marks:
            entries.append(("D", ORANGE, "Model from quotes"))
        handles = [Line2D([], [], marker=m, color=c, linestyle="", markersize=6, label=l)
                   for m, c, l in entries]
        last.legend(handles=handles, frameon=False, loc="upper left", bbox_to_anchor=(0, 1.24),
                    fontsize=8, ncol=len(entries))
        date_ticks(last)
        unique_days = {r["trade_date"] for r in same_day} | {date.fromisoformat(d) for d, _ in bands}
        if len(unique_days) == 1:
            x = mdates.date2num(next(iter(unique_days)))
            last.set_xlim(x-1, x+1)
            last.set_xticks([x], [next(iter(unique_days)).strftime("%d %b %Y")])
        last.set_xlabel("Trading session", fontsize=8)
    if not months and not has_daily:
        first.text(.5, .5, "No matched price observations", ha="center", transform=first.transAxes)
        first.set_axis_off()
    stream = io.BytesIO()
    fig.savefig(stream, format="png", dpi=145, facecolor="white", metadata={"Software": "Matplotlib"})
    plt.close(fig)
    return stream.getvalue()


STYLE = """
*{box-sizing:border-box}html{background:#fff;color:#202c34;font-family:Arial,Helvetica,sans-serif}
body{margin:0 auto;padding:40px 30px 60px;max-width:1020px}header{border-top:4px solid #16637a}
h1,h2,h3{font-family:Georgia,serif}h1{font-size:clamp(34px,5vw,53px);letter-spacing:-.04em;margin:28px 0 8px}
h2{font-size:27px;margin:40px 0 12px}h3{font-size:20px;margin:22px 0 8px}p,li{font-size:16px;line-height:1.55;max-width:84ch}
header p{font-size:19px}.muted,figcaption,.note{color:#53636b;font-size:14px}a{color:#135d78;text-underline-offset:2px}
table{border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums;width:100%;margin:12px 0 4px}
td,th{text-align:right;border-bottom:1px solid #dce1e5;padding:8px 10px;white-space:nowrap}th{font-size:13px;background:#f1f5f6}
td:first-child,th:first-child{text-align:left}.scroll{overflow-x:auto}figure{margin:10px 0 18px}img{width:100%;height:auto}
summary{cursor:pointer;padding:10px 0;font-weight:600}details{border-top:1px solid #dce1e5}details[open]{margin-bottom:20px}
.math{font:italic 20px/1.5 Georgia,serif;padding-left:16px;border-left:3px solid #c8dce2}
@media(max-width:600px){body{padding:18px 14px}td,th{padding:7px}.scroll{margin:0 -4px}}
@media print{body{max-width:none;padding:0}figure,table{break-inside:avoid}details:not([open]){display:none}}
"""


def make_report(output, pairs, daily, months, quotes, coverage, inference, monthly_periods, monthly_inf, fee):
    by_id = {a.pair_id: (a, b) for a, b in pairs}
    valued = [r for r in daily if r["residual"] is not None]
    monthly_valued = [r for r in months if r["residual_bps"] is not None]
    closes = [r for r in quotes if r["status"] == "closing_snapshot"]
    snapshot_days = sorted({r["trade_date"] for r in closes})
    n_sessions = len({r["trade_date"] for r in daily})
    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    focus = [x for x in ("2025-06-RON", "2026-06-RON", "2026-06-EUR") if x in by_id]
    sections = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
                '<meta name="viewport" content="width=device-width, initial-scale=1">',
                '<title>The FIDELIS donor coupon</title><style>', STYLE, '</style></head><body>',
                '<header><h1>The FIDELIS donor coupon</h1>',
                '<p>What is an extra leu or euro a year worth on the Bucharest Stock Exchange?</p></header>']
    first = next((r for r in months if r["pair_id"] == "2025-06-RON" and r["month"] == "2025-06"), None)
    if first and first["fair_clean_premium"] is not None:
        sections.append(f'<p>The June 2025 two-year donor bond promises an extra 1 RON at each of its two coupon dates. '
                        f'Its average clean price in the listing month exceeded the ordinary bond’s by <strong>'
                        f'{fmt(first["observed_clean_premium"])} RON</strong>. The independent bond curve put the clean value '
                        f'of those coupons at <strong>{fmt(first["fair_clean_premium"])} RON</strong> per bond '
                        f'at the representative settlement date. The two averages reflect different trades.</p>')
    sections.append(f'<p class="muted">{len(pairs)} matched issue pairs from {len({a.issue_date for a,b in pairs})} selected '
                    f'offers. {len(monthly_valued)} monthly comparisons have a model value. '
                    f'{len(valued)} pair-days have same-session trades on both legs and independent price controls.</p>')
    sections.append('<h2>At listing and afterwards</h2>')
    sections.append(f'<p>For each issue pair, take the absolute difference between the observed and model clean premiums. '
                    f'Compare its listing-month value with its average across later full months. '
                    f'Across the {monthly_inf["n_pairs_both"]} pairs observed in both periods, '
                    f'the equal-weight change was <strong>{fmt(monthly_inf["mean_paired_change_bps"],1)} basis points '
                    f'of face value</strong> (later minus listing). One basis point is 0.01 RON or EUR per 100 nominal. '
                    f'The comparison omits the calendar month that straddles the one-month anniversary.</p>')
    sections.append(table(["Monthly comparison","Change in mean absolute gap, bp"],[
        ("Equal weight per issue pair",fmt(monthly_inf["mean_paired_change_bps"],1)),
        ("95% paired bootstrap interval",f'{fmt(monthly_inf["bootstrap_pair_low_bps"],1)} to {fmt(monthly_inf["bootstrap_pair_high_bps"],1)}'),
        ("Flat-yield alternative",fmt(monthly_inf["alternative_mean_paired_change_bps"],1)),
        ("Nonnegative-forward alternative",fmt(monthly_inf["monotone_mean_paired_change_bps"],1)),
        ("Later observations before the first coupon record date",fmt(monthly_inf["constant_coupon_count_change_bps"],1)),
        ("Median change across pairs",fmt(monthly_inf["median_paired_change_bps"],1)),
        ("Range after dropping one pair",f'{fmt(monthly_inf["loo_pair_low_bps"],1)} to {fmt(monthly_inf["loo_pair_high_bps"],1)}'),
        ("Range after dropping one offer month",f'{fmt(monthly_inf["loo_offer_low_bps"],1)} to {fmt(monthly_inf["loo_offer_high_bps"],1)}')]))
    sections.append('<p class="note">The bootstrap resamples whole issue pairs 20,000 times. Its interval describes '
                    'variation within this selected sample. Issue pairs from the same offer '
                    'can share market conditions. Premiums shrink as remaining coupons run off. Limiting the later '
                    'window to observations before the first coupon record date keeps the number of coupons constant. '
                    'Trading dates, liquidity and time to maturity can still affect the comparisons.</p>')
    sections.append('<details><summary>Monthly results for each issue pair</summary>' +
                    table(["Pair", "Listing |gap|, bp", "Later |gap|, bp", "Later months", "Change, bp"],
                          [[r["pair_id"], fmt(r["listing_mean_abs_bps"],1), fmt(r["later_mean_abs_bps"],1),
                            r["n_later"], fmt(r["change_bps"],1)] for r in monthly_periods]) + '</details>')
    sections.append('<h2>What would the switch cost?</h2>')
    sections.append(f'<p>A holder selling the ordinary bond receives its dirty bid and pays the donor’s dirty ask. '
                    f'The reverse switch uses the other two sides of the books. Both legs incur a fee of {fee:g} basis '
                    f'points on dirty consideration. The quantity is the smaller displayed size on the two required sides.</p>')
    if snapshot_days:
        last = snapshot_days[-1]
        recent = [r for r in closes if r["trade_date"] == last]
        indexed = defaultdict(dict)
        for r in recent:
            indexed[r["pair_id"]][r["direction"]] = r
        lines = []
        for label in sorted(indexed):
            sides = indexed[label]
            upper, lower = sides.get("ordinary_to_donor"), sides.get("donor_to_ordinary")
            anchor = upper or lower
            lines.append([label, fmt(anchor["fair"]), fmt(anchor["fair_alt"]), fmt(lower["premium_threshold"]) if lower else "—",
                          fmt(upper["premium_threshold"]) if upper else "—",
                          str(lower["displayed_quantity"]) if lower else "—",
                          str(upper["displayed_quantity"]) if upper else "—"])
        sections.append(f'<h3>BVB closing book, {escape(last)}</h3>')
        sections.append(table(["Pair","Model PV","Flat-yield PV","Sell donor¹","Buy donor²","Qty sell","Qty buy"],lines))
        sections.append('<p class="note">¹ Net premium received when selling the donor bond and buying the ordinary bond. '
                        '² Premium paid for the reverse exchange. Values are RON or EUR per bond as indicated by the pair. '
                        'A model PV inside these bounds favours holding the existing position. Orders were displayed at '
                        'the close. The following session can open at different prices or sizes.</p>')
        disagreements = []
        positive_both = []
        for label, sides in sorted(indexed.items()):
            for direction, r in sides.items():
                if r["fair"] is None or r["fair_alt"] is None:
                    continue
                sign = 1 if direction == "ordinary_to_donor" else -1
                description = label + (" (buy donor)" if sign == 1 else " (sell donor)")
                positive_primary = r["edge_per_bond"] > 0
                positive_alternative = sign * r["fair_alt"] - r["switch_cost"] > 0
                if positive_primary != positive_alternative:
                    disagreements.append(description)
                elif positive_primary:
                    positive_both.append(f'{description}, {r["displayed_quantity"]} bonds')
        if positive_both:
            sections.append('<p>At these closing prices both curves imply a positive after-fee edge for '
                            + escape(" and ".join(positive_both)) + '. These are hypothetical exchanges at the displayed size.</p>')
        if disagreements:
            sections.append('<p>The sign of the after-fee model edge changes under the flat-yield curve for '
                            + escape(", ".join(disagreements)) + '.</p>')
    eligible = sum(r["valued_in_session_days"] for r in coverage)
    positive = sum(r["positive_days"] for r in coverage)
    sections.append(f'<p>Across both directions, {eligible} pair-direction-days had a synchronized in-session observation '
                    f'and a fitted curve. ' + (f'The model edge exceeded fees on {positive} of them.' if eligible else
                    'The frequency of attainable after-fee gains is therefore unmeasured.') + '</p>')
    sections.append('<h2>Prices by issue pair</h2><p class="note">Monthly panels compare clean prices. Session panels '
                    'include accrued interest. A vertical bar joins the two fee-adjusted switch thresholds at a single '
                    'snapshot. Trade markers use the last actual trade on each leg that day. Trades may be hours apart.</p>')
    for label in focus + [a.pair_id for a,b in pairs if a.pair_id not in focus]:
        a,b = by_id[label]
        mm = [r for r in months if r["pair_id"] == label]
        dd = [r for r in daily if r["pair_id"] == label]
        qq = [r for r in quotes if r["pair_id"] == label]
        graphic = pair_figure(a,b,mm,dd,qq)
        (figures / f"{label}.png").write_bytes(graphic)
        caption = (f'{a.symbol} ({a.coupon_pct:.2f}%) and {b.symbol} ({b.coupon_pct:.2f}%). '
                   f'Maturity {a.maturity_date}.')
        src = base64.b64encode(graphic).decode("ascii")
        figure = (f'<figure><img alt="{label} monthly and session premiums" src="data:image/png;base64,{src}">'
                  f'<figcaption>{escape(caption)}</figcaption></figure>')
        if label == "2025-06-RON":
            sections.append(f'<h3>{label}</h3>{figure}')
        else:
            sections.append(f'<details><summary>{label} · {a.symbol} / {b.symbol}</summary>{figure}</details>')
    sections.append('<h2>Valuation and coverage</h2>')
    sections.append('<p>The two bonds have the same issuer, currency, nominal, maturity, coupon schedule and '
                    'record dates. Principal cancels in a one-for-one swap. The dirty value of the donor premium is</p>'
                    '<p class="math">V(s) = Σ ΔCᵢ D(s, tᵢ), summed over coupons owned at settlement s.</p>'
                    '<p>Accrued interest uses the actual days in each contractual coupon period. The record-date holder '
                    'receives the coupon. The study excludes offers near redemption and conservatively omits '
                    'sessions around each coupon when T+2 settlement falls after the record date, through payment. '
                    'To compare clean prices, subtract the donor’s accrued interest and add '
                    'the ordinary bond’s.</p>')
    sections.append('<p>Each curve uses other Romanian sovereign issues in the same currency. Both target legs and all '
                    'donor tranches are excluded. The model bootstraps discount factors from dirty benchmark prices, '
                    'interpolates log discount factors, and extends the final spot rate past the last maturity. '
                    'The check uses the median continuously compounded yield of the controls at every maturity. '
                    'Both methods coincide with a single benchmark. Liquidity differences remain in either estimate.</p>')
    sections.append(f'<p>The primary curve interpolates noisy market prices. In {monthly_inf["n_negative_forward"]} '
                    f'of {len(monthly_valued)} monthly marks it implied a negative forward rate between consecutive '
                    f'maturities. The lowest annualized forward was {fmt(monthly_inf["worst_forward_pct"],1)}%. '
                    f'A third calculation pools adjacent discount factors in log space until they decline with maturity, '
                    f'giving equal weight to each maturity. Its estimated change appears in the listing comparison above.</p>')
    diffs = [abs(r["fair_clean_premium"]-r["alternative_fair_clean_premium"]) for r in monthly_valued]
    if diffs:
        sections.append(f'<p>The median absolute change in the monthly fair premium under the alternative curve was '
                        f'{fmt(median(diffs),3)} per 100 nominal across the {len(diffs)} valued observations. '
                        f'The largest change was {fmt(max(diffs),3)}. The exported rows identify each benchmark '
                        f'and flag maturities outside the observed range.</p>')
    sections.append('<p>Monthly marks use BVB’s average clean prices and a representative session in the part of the '
                    'month when the pair was outstanding. The control prices also average the month’s trades. This '
                    'comparison can be calculated only after the month ends. Session-level trade marks use control '
                    'trades from the same day. Quote marks use synchronized two-sided midpoints and are reported separately.</p>')
    sections.append(f'<p>The study calendar covers {n_sessions} distinct BVB sessions from the first listing to '
                    f'{max(r["trade_date"] for r in daily)}. The daily input identifies observed trades on '
                    f'{len({r["trade_date"] for r in daily if r["coverage"] != "unobserved"})} of those dates. '
                    f'Only {inference["n_pairs_both"]} issue pairs support a within-pair daily comparison before and after '
                    f'the first month. A blank date in a partial archive gives no information about whether a trade occurred.</p>')
    sections.append('<h3>Sources</h3><ul>'
                    '<li>BVB final terms, calendars and donor designations. '
                    '<a href="https://www.bvb.ro/Offers/Gbonds/GovRomaniaIPO_GBonds_2025_June.aspx">June 2025</a> · '
                    '<a href="https://www.bvb.ro/offers/gbonds/GovRomaniaIPO_GBonds_2026_June.aspx">June 2026</a></li>'
                    '<li>Monthly bulletin, section G.4. The input file records the PDF page beside every row. '
                    '<a href="https://www.bvb.ro/info/Rapoarte/Lunare/IUNIE2025.pdf">June 2025 bulletin</a></li>'
                    '<li>BVB prices, last-trade timestamps and book sizes. '
                    '<a href="https://www.bvb.ro/FinancialInstruments/Markets/Bonds">Market prices</a> · '
                    '<a href="https://www.bvb.ro/FinancialInstruments/Details/FinancialInstrumentsDetails.aspx?s=R2706B">Example bond</a></li>'
                    '<li>TradeVille’s FIDELIS fee schedule. '
                    '<a href="https://tradeville.ro/tranzactionare/comisioane-tradeville">Broker fees</a></li></ul></body></html>')
    (output / "fidelis-report.html").write_text("\n".join(sections), encoding="utf-8")
