"""Collect and qualify delayed BVB top-of-book observations."""

import argparse
import calendar
import csv
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
from math import isfinite
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

from pricing import is_trading_day


FIELDS = ("capture_id", "symbol", "quote_time", "bid", "ask", "bid_size",
          "ask_size", "source_url", "capture_date", "received_at", "error")
MOBILE = "https://m.bvb.ro/FinancialInstruments/Details/FinancialInstrumentsDetails.aspx?s="
DATA = Path(__file__).resolve().parent / "data"


def bucharest_offset(day):
    """Romanian exchange hours in EET/EEST. Switch Sundays are non-trading days."""
    def last_sunday(month):
        end = date(day.year, month, calendar.monthrange(day.year, month)[1])
        return end - timedelta(days=(end.weekday() + 1) % 7)
    summer = last_sunday(3) <= day < last_sunday(10)
    return timezone(timedelta(hours=3 if summer else 2))


def _moment(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("quote timestamp needs a UTC offset")
    return moment.astimezone(bucharest_offset(moment.date()))


def _number(row, key):
    value = row.get(key)
    number = float(value) if value not in ("", None) else 0
    if not isfinite(number) or number < 0:
        raise ValueError("bad quote number")
    return number


def pair_time_quality(regular, donor):
    """Check capture, venue time, freshness and crossed books, before checking sides."""
    rows = (regular, donor)
    if any(not row or row.get("error") or not row.get("quote_time") for row in rows):
        return "missing"
    if not regular.get("capture_id") or regular["capture_id"] != donor.get("capture_id"):
        return "asynchronous"
    try:
        times = [_moment(row["quote_time"]) for row in rows]
        for row in rows:
            bid, ask = _number(row, "bid"), _number(row, "ask")
            for side in ("bid_size", "ask_size"):
                if _number(row, side) % 1:
                    return "invalid"
            if bid and ask and bid > ask:
                return "crossed"
    except (TypeError, ValueError):
        return "invalid"
    # The page prints whole seconds. Two different seconds need not overlap.
    if times[0] != times[1]:
        return "asynchronous"
    stamp = times[0]
    try:
        for row in rows:
            currency = "EUR" if row.get("symbol", "").endswith("E") else "RON"
            if not is_trading_day(stamp.date(), currency):
                return "outside_session"
    except ValueError:
        return "unknown_calendar"
    if stamp.time() == time(18):
        return "closing_snapshot"
    if not time(10, 0, 31) <= stamp.time() < time(17, 55):
        return "outside_session"
    if any(not row.get("received_at") for row in rows):
        return "unverified_capture"
    try:
        received = [_moment(row["received_at"]) for row in rows]
    except (TypeError, ValueError):
        return "invalid"
    # Public pages are delayed by 15 minutes. Allow one further minute for publication.
    if any(not timedelta(0) <= end - stamp <= timedelta(minutes=16) for end in received):
        return "stale"
    if abs(received[1] - received[0]) > timedelta(seconds=5):
        return "asynchronous"
    return "continuous_delayed"


def pair_quality(regular, donor):
    status = pair_time_quality(regular, donor)
    if status in {"continuous_delayed", "closing_snapshot"}:
        if any(not _number(row, field) for row in (regular, donor)
               for field in ("bid", "ask", "bid_size", "ask_size")):
            return "one_sided"
    return status


class TableRows(HTMLParser):
    """Keep row and cell boundaries, even when BVB nests layout tables."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = []
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.active.append([[], None])
        elif tag in ("td", "th") and self.active:
            self.active[-1][1] = []

    def handle_data(self, data):
        if self.active and self.active[-1][1] is not None:
            self.active[-1][1].append(data)

    def handle_endtag(self, tag):
        if not self.active:
            return
        cells, chunks = self.active[-1]
        if tag in ("td", "th") and chunks is not None:
            cells.append(" ".join("".join(chunks).split()))
            self.active[-1][1] = None
        if tag == "tr":
            self.active.pop()
            if len(cells) >= 2:
                self.rows.append((cells[0].lower().rstrip(":"), " ".join(cells[1:])))


def _bvb_value(value, size=False):
    value = value.strip().replace(" ", "")
    if value in ("", "-", "–", "—"):
        return ""
    pattern = r"(?:\d+|\d{1,3}(?:\.\d{3})+)" if size else r"(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?"
    if not re.fullmatch(pattern, value):
        raise ValueError(f"unrecognised BVB numeric format {value!r}")
    result = value.replace(".", "").replace(",", ".")
    return result if float(result) > 0 else ""


def parse_quote(html, symbol):
    table = TableRows()
    table.feed(html)
    if not any(key in {"simbol", "simbol / isin"} and value.split("/")[0].strip() == symbol
               for key, value in table.rows):
        raise ValueError(f"BVB page does not identify {symbol}")
    # There is a second Data/ora row for Ultimul pret, which can be several days old.
    start = next((i for i, row in enumerate(table.rows) if row[0] == "bid / ask"), None)
    if start is None:
        raise ValueError("BVB bid/ask table missing")
    fields = {}
    for key, value in table.rows[start:]:
        if key == "ultimul pret":
            break
        fields[key] = value
        if key == "data/ora":
            break
    try:
        bid, ask = fields["bid / ask"].split("/")
        bid_size, ask_size = fields["bid / ask vol."].split("/")
        stamp = datetime.strptime(fields["data/ora"], "%d.%m.%Y %H:%M:%S")
    except (KeyError, ValueError) as err:
        raise ValueError("incomplete or unrecognised BVB quote table") from err
    return dict(quote_time=stamp.replace(tzinfo=bucharest_offset(stamp.date())).isoformat(),
                bid=_bvb_value(bid), ask=_bvb_value(ask),
                bid_size=_bvb_value(bid_size, True), ask_size=_bvb_value(ask_size, True))


def fetch_symbol(symbol):
    url = MOBILE + symbol
    request = Request(url, headers={"User-Agent": "FIDELIS-research/1.0", "Accept-Language": "ro-RO"})
    row = dict(symbol=symbol, source_url=url)
    try:
        with urlopen(request, timeout=15) as response:
            html = response.read().decode(response.headers.get_content_charset() or "utf-8", errors="replace")
        row["received_at"] = datetime.now(timezone.utc).isoformat()
        row.update(parse_quote(html, symbol))
    except (OSError, ValueError) as err:
        row["error"] = f"{type(err).__name__}: {err}"
    return row


def capture(data_dir, symbols=None):
    now = datetime.now(timezone.utc)
    today = now.astimezone(bucharest_offset(now.date())).date().isoformat()
    with (data_dir / "securities.csv").open(newline="", encoding="utf-8-sig") as file:
        master = {row["symbol"]: row for row in csv.DictReader(file)}
    if symbols is None:
        symbols = [sym for sym, row in master.items() if row["listing_date"] <= today < row["maturity_date"]]
    symbols = sorted(set(symbols))
    if not symbols or set(symbols) - set(master):
        raise ValueError("choose at least one symbol from securities.csv")
    capture_id = now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12]
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = [dict(row, capture_date=today, capture_id=capture_id) for row in pool.map(fetch_symbol, symbols)]
    folder = data_dir / "captures"
    folder.mkdir(exist_ok=True, parents=True)
    dest = folder / (capture_id + ".csv")
    with tempfile.NamedTemporaryFile(mode="w", newline="", encoding="utf-8", delete=False, dir=folder,
                                     suffix=".tmp") as file:
        temporary = Path(file.name)
        try:
            writer = csv.DictWriter(file, FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        except BaseException:
            file.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, dest)
    finally:
        temporary.unlink(missing_ok=True)
    return dest, sum(bool(row.get("error")) for row in rows), len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA, help="directory with securities.csv")
    parser.add_argument("--symbols", nargs="+", help="BVB symbols; the default covers all listed issues in the study")
    args = parser.parse_args()
    path, failed, total = capture(args.data, args.symbols)
    print(f"{total - failed}/{total} books retrieved. Capture saved to {path}")
    raise SystemExit(1 if failed == total else 0)
