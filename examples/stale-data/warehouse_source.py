"""A read-only "python" source for the example: data/load_log.csv (one row per finished load: table_name,
loaded_at) as an in-memory SQLite table named `load_log`, so the watcher runs plain SQL through ctx.sql.

In a real install, point harness.json "sources" at your warehouse instead: {"type": "sqlite", "path": ...},
{"type": "http", "url": ..., "token_env": ...}, or your own "call" that runs the query with your driver.
"""
import csv
import os
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))


def query(sql, params=()):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE load_log (table_name TEXT, loaded_at TEXT)")
    with open(os.path.join(HERE, "data", "load_log.csv"), newline="", encoding="utf-8") as f:
        db.executemany("INSERT INTO load_log VALUES (?,?)", [(r["table_name"], r["loaded_at"]) for r in csv.DictReader(f)])
    try:
        return [dict(r) for r in db.execute(sql, params)]
    finally:
        db.close()
