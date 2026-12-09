"""A read-only "python" source for the example: the CSV export in data/stock.csv, loaded into an in-memory SQLite
table named `stock` so the watcher can run plain SQL through ctx.sql("shop", ...).

With a real store, swap this for {"type": "sqlite", "path": "..."} in harness.json, or point "call" at your own
function that runs the query against your database. The watcher does not change.
"""
import csv
import os
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))


def query(sql, params=()):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE stock (sku TEXT, name TEXT, units INTEGER, on_order INTEGER, sold_28d INTEGER, lead_time_days INTEGER)")
    with open(os.path.join(HERE, "data", "stock.csv"), newline="", encoding="utf-8") as f:
        rows = [(r["sku"], r["name"], int(r["units"]), int(r["on_order"]), int(r["sold_28d"]), int(r["lead_time_days"]))
                for r in csv.DictReader(f)]
    db.executemany("INSERT INTO stock VALUES (?,?,?,?,?,?)", rows)
    try:
        return [dict(r) for r in db.execute(sql, params)]
    finally:
        db.close()
