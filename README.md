# What is the extra FIDELIS coupon worth?

Romania issues government bonds with a higher coupon for blood donors. Some have an ordinary tranche with exactly the same payment dates. Once both trade on the Bucharest Stock Exchange, how much of the extra coupon is in the price?

In the seven sessions following the June 2025 listing, the average clean price was 100.70 for R2706B and 100.56 for R2706A. The donor paid one extra leu in each of the next two years. Their **0.14 RON** price difference compares with **1.76 RON** from a curve fitted to seven other bonds. The bulletin records 178 trades in the donor bond and 47 in the ordinary one. [BVB monthly bulletin, p. 22](https://m.bvb.ro/info/Rapoarte/Lunare/IUNIE2025.pdf#page=22)

![Clean monthly premiums and observed session prices for the June 2025 RON pair](outputs/figures/2025-06-RON.png)

The study covers 15 issue pairs from ten selected offers. BVB’s 21 monthly bulletins yield 130 matched pair-months. Eleven pairs have both a listing-month observation and at least one later full month. For nine of those eleven, the absolute gap between the observed and model premiums narrowed. The mean decline was **62.9 basis points of face value**, or about 0.63 per bond. The median decline was 16.5 bp. A second curve gives a mean decline of 62.5 bp. The sample is small, and a monthly mean on either leg can reflect trades on different days. [Full study (PDF)](paper/fidelis-report.pdf) · [HTML with all 15 figures](outputs/fidelis-report.html) · [Results by issue pair](outputs/monthly_windows.csv)

## What a holder would pay

The dirty fair premium is the present value of the remaining extra coupons to which the buyer is entitled. Principal cancels. To switch into the donor bond, pay its dirty ask, subtract the ordinary bond’s dirty bid, and add both commissions. To switch back, sell the donor at its bid and buy the ordinary at its ask. In either direction the smaller displayed order limits the number of bonds.

At 18:00 on 27 November 2026, switching from R2911AE into R2911BE would have cost **0.88 EUR per bond**, including 10 bp in fees on each leg. The extra coupons were worth **2.74 EUR** under the primary curve and **2.71 EUR** under the flat-yield check. Both sides displayed enough for **five bonds**. The quotes were recorded at the close. How often a holder could obtain these prices during trading hours remains unknown. [Switch costs and quantities](outputs/switches.csv) · [Quote coverage](outputs/quote_coverage.csv) · [Fee schedule](https://tradeville.ro/tranzactionare/comisioane-tradeville)

## Reproduce the results

Run the following commands in this directory with Python 3.10 or later.

```sh
python -m pip install -r requirements.txt
python study.py
python -m unittest discover -s tests
```

The English paper is written in [LaTeX](paper/fidelis-report.tex). Pandoc and Qt WebEngine rendered the supplied PDF. To rebuild with pdfLaTeX, run `python scripts/latex_tables.py` after updating the study, then run `pdflatex fidelis-report.tex` from the `paper` directory. The paper uses the figures in `outputs/figures`.

The analysis runs offline with the supplied inputs. To compare fee assumptions, run `python study.py --fee-bps 5 --output outputs-fee-5`. Open the generated HTML in a browser. Its figures are embedded.

| File | Contents |
|---|---|
| [Data notes](data/README.md) | Source coverage, collection commands and units |
| [Contract terms](data/terms.md) | Security master, coupon schedules, record dates and primary sources |
| [Monthly estimates](outputs/monthly_spreads.csv) | Reported premiums, both fitted values, residuals and benchmark tickers |
| [Daily estimates](outputs/daily.csv) | Session calendar, same-day trade prices, coverage and curve diagnostics |
| [Quote collector](quotes.py) | Timestamped top-of-book observations for subsequent sessions |
