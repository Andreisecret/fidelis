import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from quotes import capture, pair_quality, pair_time_quality, parse_quote


HTML = """<table><tr><td>Simbol / ISIN:</td><td>R2706A / ROROPQC7AIC0</td></tr></table>
<table><tr><td>Bid / Ask</td><td><span>100,2000</span> / 100,4000</td></tr>
<tr><td>Bid / Ask Vol.</td><td>1.200 / 303</td></tr><tr><td>Pret referinta</td><td>100,2000</td></tr>
<tr><td>Data/ora</td><td>27.11.2026 18:00:00</td></tr>
<tr><td>Ultimul pret</td><td>100,4000</td></tr><tr><td>Data/ora</td><td>26.11.2026 12:32:00</td></tr>
</table>"""


def quote(**changes):
    row = dict(capture_id="poll-1", symbol="R2706A", quote_time="2026-11-27T15:00:00+02:00",
               received_at="2026-11-27T13:15:03+00:00", bid="99.75", ask="100.00", bid_size=2, ask_size=10)
    return dict(row, **changes)


class QuoteTests(unittest.TestCase):
    def test_bvb_quote_timestamp_and_locale(self):
        row = parse_quote(HTML, "R2706A")
        self.assertEqual(row["quote_time"], "2026-11-27T18:00:00+02:00")
        self.assertEqual((row["bid"], row["bid_size"]), ("100.2000", "1200"))
        with self.assertRaises(ValueError):
            parse_quote(HTML.replace("R2706A", "R2706B"), "R2706A")
        with self.assertRaises(ValueError):
            parse_quote(HTML.replace("Data/ora", "unlabelled", 1), "R2706A")

    def test_delay_and_capture_sync(self):
        a = quote()
        self.assertEqual(pair_time_quality(a, quote()), "continuous_delayed")
        self.assertEqual(pair_time_quality(a, quote(quote_time="2026-11-27T15:00:01+02:00")), "asynchronous")
        self.assertEqual(pair_time_quality(a, quote(received_at="2026-11-27T13:15:09+00:00")), "asynchronous")
        self.assertEqual(pair_time_quality(a, quote(received_at="2026-11-27T13:18:00+00:00")), "stale")
        self.assertEqual(pair_time_quality(a, quote(received_at="")), "unverified_capture")
        self.assertEqual(pair_time_quality(a, quote(capture_id="other")), "asynchronous")

    def test_closed_books_and_sides(self):
        close = quote(quote_time="2026-11-27T18:00:00+02:00", received_at="")
        self.assertEqual(pair_quality(close, close), "closing_snapshot")
        one_side = dict(close, bid="", bid_size="")
        self.assertEqual(pair_quality(close, one_side), "one_sided")
        self.assertEqual(pair_time_quality(close, one_side), "closing_snapshot")
        self.assertEqual(pair_quality(close, dict(close, bid=101)), "crossed")
        self.assertEqual(pair_quality(close, dict(close, ask_size=1.5)), "invalid")
        for day in ("2026-11-28", "2026-11-30", "2026-12-01"):
            closed = quote(quote_time=day+"T15:00:00+02:00")
            self.assertEqual(pair_time_quality(closed, closed), "outside_session")

    def test_capture_persists_failed_symbol_in_same_batch(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "securities.csv").write_text("symbol,listing_date,maturity_date\n"
                "R2706A,2025-06-20,2027-06-19\nR2706B,2025-06-20,2027-06-19\n")
            def sample(symbol):
                if symbol == "R2706B":
                    return {"symbol": symbol, "error": "HTTP error"}
                return {"symbol": symbol, **parse_quote(HTML, symbol)}
            with patch("quotes.fetch_symbol", side_effect=sample):
                path, failures, count = capture(data, ["R2706A", "R2706B"])
            self.assertEqual((failures, count), (1, 2))
            with path.open(newline="") as file:
                a, b = csv.DictReader(file)
            self.assertEqual(a["capture_id"], b["capture_id"])
            self.assertEqual(pair_time_quality(a, b), "missing")


if __name__ == "__main__":
    unittest.main()
