"""Download dated bond closes from BVB, or parse saved BVB daily CSV exports."""

import argparse
import csv
import io
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


EXPORT = "https://www.bvb.ro/TradingAndStatistics/Trading/HistoricalTradingInfo.ashx"
MARKET = "https://www.bvb.ro/FinancialInstruments/Markets/Bonds"
FIELDS = ("date", "symbol", "clean_close", "volume", "trades", "source_url")
REGULAR_MARKETS = {"REGT", "EREGT"}
COLUMNS = {
    "symbol": {"symbol", "simbol"},
    "market": {"market", "piata"},
    "trades": {"transactions", "trades", "nrtranz", "nrtransaction", "nrtransactions",
               "nrtranzactii", "nooftrades", "notrades", "notransactions"},
    "volume": {"volume", "volum"},
    "close": {"close", "closing", "inchidere", "inch"},
}


def export_url(day):
    params = {"day": day.strftime("%Y%m%d"), "exchsegment": "BSE",
              "type": "b", "filetype": "csv", "lang": "en"}
    return EXPORT + "?" + urlencode(params)


def header_name(text):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]", "", plain.lower())


class TableRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in {"td", "th"}:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None and data.strip():
            self.cell.append(data.strip())

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell is not None:
            self.row.append(" ".join(self.cell))
            self.cell = None
        elif tag == "tr" and self.row:
            self.rows.append(self.row)


def parse_market_snapshot(content, start, end, *, csv_extract=False):
    if csv_extract:
        table_rows = list(csv.reader(io.StringIO(content)))
    else:
        table = TableRows()
        table.feed(content)
        table_rows = table.rows
    if not any(len(r) >= 5 and "Simbol" in r[0] and "ISIN" in r[0]
               and "Pret" in r[2] and "Data" in r[4] for r in table_rows):
        raise ValueError("Unrecognised BVB bond market table")
    dated = [(datetime.strptime(r[4], "%d.%m.%Y %H:%M"), r) for r in table_rows
             if len(r) >= 5 and re.fullmatch(r"\d\d\.\d\d\.\d{4} \d\d:\d\d", r[4])]
    if not dated:
        raise ValueError("The market table has no dated trades")
    last_print = max(stamp for stamp, _ in dated)
    if last_print.hour < 18:
        end = min(end, last_print.date() - timedelta(days=1))
    rows = []
    seen = set()
    for stamp, r in dated:
        if "MINISTERUL FINANTELOR" not in r[1]:
            continue
        match = re.fullmatch(r"(R\d{4}[A-Z]+)\s*(RO[A-Z0-9]{10})", r[0])
        if not match or not r[4]:
            continue
        day = stamp.date()
        if start <= day <= end:
            symbol = match[1]
            price = Decimal(r[2].replace(".", "").replace(",", "."))
            if not price.is_finite() or price <= 0 or symbol in seen:
                raise ValueError(f"{day} {symbol}: duplicate or invalid last trade")
            seen.add(symbol)
            rows.append(dict(zip(FIELDS, [day.isoformat(), symbol, price, "", "", MARKET])))
    return sorted(rows, key=lambda row: (row["date"], row["symbol"]))


def parse_export(content, day, source):
    """Keep actual trades in the regular RON/EUR order books. lang=en uses a decimal point."""
    header_line = next((line for line in content.splitlines()
                        if re.search(r"\b(Symbol|Simbol)\b", line, re.I)), None)
    if not header_line:
        raise ValueError(f"{day}: response has no CSV symbol header")
    delimiter = csv.Sniffer().sniff(header_line, delimiters=",;\t|").delimiter
    records = csv.DictReader(io.StringIO(content[content.index(header_line):]), delimiter=delimiter)
    normalized = {header_name(col): col for col in records.fieldnames}
    columns = {key: next((normalized[name] for name in aliases if name in normalized), None)
               for key, aliases in COLUMNS.items()}
    if not all(columns.values()):
        raise ValueError(f"{day}: missing required columns in {records.fieldnames}")
    result = {}
    for row in records:
        code = row[columns["symbol"]].strip().upper()
        if not re.fullmatch(r"R\d{4}[A-Z]+", code):
            continue
        if row[columns["market"]].strip().upper() not in REGULAR_MARKETS:
            continue
        trades = int(row[columns["trades"]].replace(",", "").strip())
        volume = int(row[columns["volume"]].replace(",", "").strip())
        if trades == 0:
            continue
        price = Decimal(row[columns["close"]].strip())
        if not price.is_finite() or price <= 0 or volume < trades or trades < 0:
            raise ValueError(f"{day} {code}: invalid close or trade counts")
        if code in result:
            raise ValueError(f"{day} {code}: duplicate regular-market close")
        result[code] = dict(zip(FIELDS, [day.isoformat(), code, price, volume, trades, source]))
    return result


def supplement_last_trades(rows, path, start, end):
    observed = {(row["date"], row["symbol"]): row for row in rows}
    with path.open(encoding="utf-8-sig", newline="") as file:
        for item in csv.DictReader(file):
            trade = datetime.fromisoformat(item["trade_local"])
            book = datetime.fromisoformat(item["book_local"])
            if book < trade or (book.date() == trade.date() and book.hour < 18):
                raise ValueError(f"{item['symbol']} has an unconfirmed session close")
            if start <= trade.date() <= end:
                date_text, symbol = trade.date().isoformat(), item["symbol"]
                key = date_text, symbol
                price = Decimal(item["last_price"])
                if key in observed and observed[key]["clean_close"] != price:
                    raise ValueError(f"{key} has conflicting closes")
                if not price.is_finite() or price <= 0:
                    raise ValueError(f"{key} has an invalid close")
                observed.setdefault(key, dict(zip(FIELDS, [date_text, symbol, price, "", "",
                                                           item["source_url"]])))
    return [observed[key] for key in sorted(observed)]


def write_rows(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument("--output", required=True, type=Path,
                        help="New directory for history.csv and history_sessions.csv")
    parser.add_argument("--local", type=Path,
                        help="Directory of saved BVB English daily exports named YYYY-MM-DD.csv")
    parser.add_argument("--snapshot", nargs="?", const="-",
                        help="Use the BVB Romanian market table, saved HTML, or its CSV extract. "
                             "Dates in this mode are each instrument's last trade.")
    parser.add_argument("--instruments", type=Path, help="Supplement the market snapshot with "
                        "timestamped historical BVB instrument-page extracts.")
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("--end must be on or after --start")
    if args.output.exists():
        parser.error("--output must be a new directory")
    if args.snapshot is not None and args.local:
        parser.error("--local and --snapshot refer to different sources")
    if args.instruments and args.snapshot is None:
        parser.error("--instruments requires --snapshot")
    if args.end >= datetime.now(timezone.utc).date():
        parser.error("Use an end date earlier than today for completed sessions")
    observations, sessions = [], []
    day = args.start
    if args.snapshot is not None:
        if args.snapshot == "-":
            with urlopen(Request(MARKET, headers={"Accept-Language": "ro-RO"}), timeout=30) as response:
                html = response.read().decode("utf-8-sig")
        else:
            html = Path(args.snapshot).read_text(encoding="utf-8-sig")
        observations = parse_market_snapshot(html, args.start, args.end,
                                             csv_extract=Path(args.snapshot).suffix.lower() == ".csv")
        if args.instruments:
            observations = supplement_last_trades(observations, args.instruments, args.start, args.end)
        sessions = [{"date": d, "coverage_type": "last_trade_observations"}
                    for d in sorted({r["date"] for r in observations})]
    while args.snapshot is None and day <= args.end:
        if day.weekday() < 5:
            source = export_url(day)
            if args.local:
                path = args.local / f"{day}.csv"
                raw = path.read_bytes() if path.exists() else b""
            else:
                request = Request(source, headers={"User-Agent": "FIDELIS bond pricing research"})
                with urlopen(request, timeout=30) as response:
                    raw = response.read()
            if raw.strip():
                values = parse_export(raw.decode("utf-8-sig"), day, source)
                if values:
                    observations.extend(values[symbol] for symbol in sorted(values))
                    sessions.append({"date": day.isoformat(), "coverage_type": "complete_market"})
        day += timedelta(days=1)
    if not observations:
        sys.exit("No dated FIDELIS trades returned for this interval.")
    args.output.mkdir(parents=True)
    write_rows(args.output / "history.csv", FIELDS, observations)
    write_rows(args.output / "history_sessions.csv", ["date", "coverage_type"], sessions)
    print(f"{len(observations)} closes across {len(sessions)} sessions.")


if __name__ == "__main__":
    main()
