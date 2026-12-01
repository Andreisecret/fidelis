# Data

All security-level prices are clean percentages of nominal. Every issue in the master has a face value of 100 in its own currency. Cash flows, dirty prices, premiums and switch costs are expressed per bond. Volumes count bonds. RON and EUR amounts are kept separate.

| File | Observation | Source |
|---|---|---|
| [securities.csv](securities.csv), [cashflows.csv](cashflows.csv) | 74 issues and 319 scheduled payments. 15 ordinary/donor pairs share all payment and record dates. | [Issue terms and conventions](terms.md) |
| [monthly.csv](monthly.csv) | One row per printed security-month, with average clean price, traded quantity and number of trades. February 2025 through October 2026. | BVB monthly bulletin, section G.4. Every row links to its PDF page. |
| [history.csv](history.csv), [history_sessions.csv](history_sessions.csv) | Last traded clean prices, stored on their own trade dates. Empty size and trade counts mean the source did not give them. | [Saved market table](raw/bvb_bonds_2026-11-27.csv) and [instrument-page observations](raw/bvb_instrument_last_trades.csv) |
| [quotes.csv](quotes.csv) | Bid, ask, sizes and exchange timestamps. Retrieval date is separate from the date shown by the exchange. | Instrument pages identified in each row |
| [control_quotes.csv](control_quotes.csv) | Twelve additional two-sided books at 18:00 Bucharest time on 27 November 2026, used at their exact timestamp. | Instrument pages identified in each row |

The monthly bulletin rounds clean prices to two decimals. A difference of two monthly averages can combine different trade dates, sizes and liquidity conditions. For example, at the end of June 2026 the average price of the ten-year EUR donor tranche exceeded that of its ordinary counterpart by 4.44 EUR. The ordinary bond traded 19 units across five trades that month. The donor bond traded 12,893 across 309. [June 2026, p. 26](https://www.bvb.ro/info/Rapoarte/Lunare/IUNIE2026.pdf#page=26)

The daily table is a partial historical sample. Each dated trade is used only on the date shown by BVB. Missing tickers on a partially observed day may still have traded. The independent controls for a trade-based mark must themselves have traded on that date. A quote-based mark uses the midpoint of two-sided books observed at the same time within the collector’s tolerance. Either fit excludes both legs of the target pair and all other donor bonds.

## Updating the inputs

To rebuild the 21-month input, install Poppler’s `pdftotext` and run `python scripts/fetch_monthly.py` from the project directory. With saved BVB PDFs, add `--pdf-dir PATH`. The offline study reads the supplied CSV directly.

Use `python scripts/fetch_history.py --help` for official daily CSV exports or a saved rolling-market snapshot. Daily exports go to a new directory. A complete daily file reports actual trade counts. A rolling market capture can retain only the last trade still visible for each security.

This command reproduces the supplied daily sample from its two extracts.

```sh
python scripts/fetch_history.py --start 2026-02-06 --end 2026-11-27 --snapshot data/raw/bvb_bonds_2026-11-27.csv --instruments data/raw/bvb_instrument_last_trades.csv --output snapshot
```

Run `python quotes.py` during a BVB session to collect the listed issues in the study. It writes one CSV to `data/captures/`. The next `python study.py` run reads those files together with the original observations. The stored sample has closing books for 14 pairs on 27 November 2026 and for the retired R2602A/B pair on 6 February 2026. A closed or stale market cannot establish a contemporaneous trading opportunity.

The settlement calendars cover 2025 and 2026. A valuation that needs a later settlement year requires that year's BVB, Romanian CSD and T2S calendars.
