import csv
import io
import unittest
from datetime import date
from decimal import Decimal

from scripts.fetch_history import parse_export, parse_market_snapshot


class DailyPriceTests(unittest.TestCase):
    def test_intraday_snapshot_retains_only_earlier_sessions(self):
        source = io.StringIO()
        writer = csv.writer(source)
        writer.writerow(["Simbol / ISIN", "Societate", "Pret (%)", "Var. (%)", "Data"])
        for symbol, isin, timestamp in [
                ("R2706A", "ROROPQC7AIC0", "27.11.2026 16:31"),
                ("R2706B", "ROFIH9DER1W7", "26.11.2026 12:00")]:
            writer.writerow([f"{symbol} {isin}", "MINISTERUL FINANTELOR",
                             "100,4000", "0,20", timestamp])
        rows = parse_market_snapshot(source.getvalue(), date(2026, 11, 25),
                                     date(2026, 11, 27), csv_extract=True)
        self.assertEqual([(r["date"], r["symbol"]) for r in rows], [("2026-11-26", "R2706B")])
        self.assertEqual(rows[0]["clean_close"], Decimal("100.4"))
        self.assertEqual(rows[0]["volume"], "")

    def test_block_trade_and_untraded_reference_price_are_excluded(self):
        raw = ("Symbol;Market;No. trades;Volume;Close\n"
               "R2706B;REGT;2;18;100.4\n"
               "R2706B;DEALT;1;80;99.0\n"
               "R2706A;REGT;0;0;100.0\n")
        rows = parse_export(raw, date(2026, 11, 27), "day.csv")
        self.assertEqual(list(rows), ["R2706B"])
        self.assertEqual(rows["R2706B"]["volume"], 18)
