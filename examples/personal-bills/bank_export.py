"""A read-only "python" source for the example: a bank-export CSV as a list of rows.

Columns: date (YYYY-MM-DD), description, merchant, category, amount (negative is money out). Most banks can export
a CSV like this; their column names differ, so map them in COLUMNS below. The file is only read.

In a real install, point "path" in harness.json at the folder or file your bank export lands in (a scheduled
download, or one you drop in by hand each week). Nothing here logs in to a bank. If your bank offers a read-only
API, replace "call" with your own reader and pass its token by NAME with ctx.secret, never the value.
"""
import csv
from datetime import date

COLUMNS = {"date": "date", "description": "description", "merchant": "merchant", "category": "category",
           "amount": "amount"}


def read(path):
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            amount = float(str(r[COLUMNS["amount"]]).replace(",", "").replace("$", ""))
            rows.append({
                "date": date.fromisoformat(r[COLUMNS["date"]][:10]),
                "description": r.get(COLUMNS["description"], ""),
                "merchant": (r.get(COLUMNS["merchant"]) or r.get(COLUMNS["description"], "")).strip(),
                "category": (r.get(COLUMNS["category"]) or "").strip().lower(),
                "amount": amount,
            })
    rows.sort(key=lambda r: r["date"])
    return rows
