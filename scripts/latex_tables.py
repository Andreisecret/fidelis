"""Rebuild the three tables in the FIDELIS paper from the study outputs."""

import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"
TABLES = ROOT / "paper" / "tables"
CLOSING_CAPTURE = "bvb-close-20261127"


def read_csv(name):
    with (OUTPUTS / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def number(value, digits):
    if value is None or value == "":
        return r"\textemdash{}"
    return f"${float(value):.{digits}f}$"


def write_table(name, columns, headings, rows):
    lines = [r"\begin{tabular}{@{}" + columns + r"@{}}", r"\toprule", *headings, r"\midrule"]
    lines.extend(" & ".join(row) + r" \\" for row in rows)
    lines.extend([r"\bottomrule", r"\end{tabular}"])
    (TABLES / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def monthly_windows():
    rows = []
    for r in read_csv("monthly_windows.csv"):
        rows.append([r["offer_month"], r["currency"], r["n_later"],
                     number(r["listing_mean_abs_bps"], 1), number(r["later_mean_abs_bps"], 1),
                     number(r["change_bps"], 1)])
    write_table("monthly_windows.tex", "llrrrr", [
        r" & & & \multicolumn{3}{c}{Absolute pricing gap (bp)} \\",
        r"\cmidrule(l){4-6}",
        r"Offer & CCY & Later months & Listing & Later & Change \\",
    ], rows)


def closing_books():
    books = {}
    for r in read_csv("switches.csv"):
        if r["capture_id"] != CLOSING_CAPTURE or r["status"] != "closing_snapshot":
            continue
        key = (r["pair_id"].rsplit("-", 1)[0], r["currency"])
        directions = books.setdefault(key, {})
        if r["direction"] in directions:
            raise ValueError(f"Duplicate switch direction for {key}")
        directions[r["direction"]] = r
    if not books:
        raise ValueError(f"Missing closing book {CLOSING_CAPTURE}")
    rows = []
    for (month, currency), directions in sorted(books.items()):
        sell = directions["donor_to_ordinary"]
        buy = directions["ordinary_to_donor"]
        rows.append([month, currency, number(buy["fair"], 2), number(buy["fair_alt"], 2),
                     number(sell["premium_threshold"], 2), number(buy["premium_threshold"], 2),
                     sell["displayed_quantity"], buy["displayed_quantity"]])
    write_table("closing_books.tex", "llrrrrrr", [
        r" & & \multicolumn{2}{c}{Model PV} & \multicolumn{2}{c}{Donor premium} & \multicolumn{2}{c}{Bonds} \\",
        r"\cmidrule(lr){3-4}\cmidrule(lr){5-6}\cmidrule(l){7-8}",
        r"Offer & CCY & Primary & Flat & Sell & Buy & Sell & Buy \\",
    ], rows)


def sensitivity():
    s = json.loads((OUTPUTS / "monthly_inference.json").read_text(encoding="utf-8"))
    rows = []
    for label, key in [
        ("Primary curve, mean change", "mean_paired_change_bps"),
        ("Primary curve, median change", "median_paired_change_bps"),
        ("Flat-yield curve, mean change", "alternative_mean_paired_change_bps"),
        ("Nonnegative forwards, mean change", "monotone_mean_paired_change_bps"),
        ("Constant coupon count, mean change", "constant_coupon_count_change_bps"),
    ]:
        rows.append([label, number(s[key], 1)])
    for label, lo, hi in [
        (r"95\% pair bootstrap interval", "bootstrap_pair_low_bps", "bootstrap_pair_high_bps"),
        ("Drop one pair, range of means", "loo_pair_low_bps", "loo_pair_high_bps"),
        ("Drop one offer month, range of means", "loo_offer_low_bps", "loo_offer_high_bps"),
    ]:
        rows.append([label, number(s[lo], 1) + " to " + number(s[hi], 1)])
    write_table("sensitivity.tex", "lr", [r"Estimate & Change (bp) \\"], rows)


if __name__ == "__main__":
    TABLES.mkdir(parents=True, exist_ok=True)
    monthly_windows()
    closing_books()
    sensitivity()
