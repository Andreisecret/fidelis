import csv
import tempfile
import unittest
from pathlib import Path

from pricing import load_bonds
from quotes import FIELDS
from study import ROOT, quote_panel


class QuoteReplayTest(unittest.TestCase):
    def test_intraday_replay_uses_only_contemporaneous_controls(self):
        bonds = load_bonds(ROOT / "data")
        pair = (bonds["R2706A"], bonds["R2706B"])
        at = "2026-11-27T13:00:00+02:00"
        def book(symbol, stamp):
            return dict(capture_id="replay", capture_date="2026-11-27", symbol=symbol,
                        quote_time=stamp, received_at="2026-11-27T13:15:00+02:00",
                        bid=100, ask=101, bid_size=5, ask_size=10)

        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            (data / "quotes.csv").write_text(",".join(FIELDS) + "\n", encoding="utf-8")
            # The frozen input contains valid closing controls for this same date.
            (data / "control_quotes.csv").write_bytes((ROOT / "data/control_quotes.csv").read_bytes())
            (data / "captures").mkdir()
            path = data / "captures/replay.csv"
            for control_time, expected in [("2026-11-27T13:00:01+02:00", 0), (at, 1)]:
                with path.open("w", newline="", encoding="utf-8") as file:
                    writer = csv.DictWriter(file, FIELDS)
                    writer.writeheader()
                    writer.writerows([book(pair[0].symbol, at), book(pair[1].symbol, at),
                                      book("R2704A", control_time)])
                rows = quote_panel(bonds, [pair], data, 10)
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(r["controls"] == expected for r in rows))
                self.assertTrue(all(r["eligible"] for r in rows))
                self.assertEqual(rows[0]["fair"] is not None, bool(expected))
