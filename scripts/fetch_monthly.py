"""Rebuild the monthly clean-price panel from BVB bulletin PDFs (Poppler required)."""

import argparse
import csv
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MONTHS = (
    "IANUARIE FEBRUARIE MARTIE APRILIE MAI IUNIE IULIE AUGUST SEPTEMBRIE "
    "OCTOMBRIE NOIEMBRIE DECEMBRIE"
).split()
COLUMNS = ("month", "symbol", "clean_avg", "volume", "trades", "source_url")
INTEGER = r"(?:\d{1,3}(?:\.\d{3})+|\d+)"
AMOUNT = r"[\d.]+,\d+"
TRADE_ROW = re.compile(
    rf"^\s*(R\d{{4}}[A-Z]+)\s+({INTEGER})\s+({AMOUNT})\s+"
    rf"{AMOUNT}\s+{AMOUNT}\s+({INTEGER})\s*$"
)


def bulletin_url(year, month):
    # Both addresses are BVB mirrors. These are the copies used for the panel.
    host = "bvb.ro" if year == 2025 and month in (2, 3, 5, 8, 9) else "www.bvb.ro"
    return f"https://{host}/info/Rapoarte/Lunare/{MONTHS[month - 1]}{year}.pdf"


def bulletin_rows(text, month, url, symbols):
    active = False
    seen = set()
    for page_number, page in enumerate(text.split("\f"), start=1):
        for line in page.splitlines():
            # The contents page also lists G.4 and H, followed by dot leaders.
            if re.match(r"^\s*G\s*\.\s*4\s*\.?.*Trading data", line, re.I) and not re.search(r"\.{3,}", line):
                active = True
            if re.match(r"^\s*H\s*\.\s*Unit", line, re.I):
                active = False
            match = TRADE_ROW.fullmatch(line) if active else None
            if match:
                symbol, volume, price, trades = match.groups()
                if symbol not in symbols:
                    continue
                if symbol in seen:
                    raise ValueError(f"{month}: duplicate monthly price for {symbol}")
                seen.add(symbol)
                yield (month, symbol, price.replace(",", "."), volume.replace(".", ""),
                       trades.replace(".", ""), f"{url}#page={page_number}")
    if not seen:
        raise ValueError(f"{month}: no bond rows found in section G.4 of {url}")


def build(args):
    with (ROOT / "data" / "securities.csv").open(encoding="utf-8-sig", newline="") as handle:
        symbols = {row["symbol"] for row in csv.DictReader(handle)}
    if not (re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", args.start) and
            re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", args.end) and args.start <= args.end):
        raise ValueError("Use an inclusive range of months in YYYY-MM format")
    rows = []
    with tempfile.TemporaryDirectory() as workdir:
        for year in range(int(args.start[:4]), int(args.end[:4]) + 1):
            for number in range(1, 13):
                month = f"{year:04d}-{number:02d}"
                if not args.start <= month <= args.end:
                    continue
                url = bulletin_url(year, number)
                name = url.rsplit("/", 1)[1]
                if args.pdf_dir:
                    pdf = args.pdf_dir / name
                else:
                    pdf = Path(workdir) / name
                    request = Request(url, headers={"User-Agent": "FIDELIS research (monthly BVB statistics)"})
                    with urlopen(request, timeout=60) as response:
                        pdf.write_bytes(response.read())
                result = subprocess.run(
                    [args.pdftotext, "-layout", "-enc", "UTF-8", str(pdf), "-"],
                    check=True, stdout=subprocess.PIPE,
                )
                rows.extend(bulletin_rows(result.stdout.decode("utf-8"), month, url, symbols))
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                     dir=args.output.parent, delete=False) as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(sorted(rows))
    Path(handle.name).replace(args.output)
    print(f"{len(rows)} bond-months written to {args.output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2025-02", help="First month (YYYY-MM)")
    parser.add_argument("--end", default="2026-10", help="Last month (YYYY-MM)")
    parser.add_argument("--pdf-dir", type=Path, help="Local directory of BVB PDFs (for offline use)")
    parser.add_argument("--pdftotext", default="pdftotext", help="Poppler pdftotext executable")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "monthly.csv")
    build(parser.parse_args())
