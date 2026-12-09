"""A read-only "python" source for the example: price checks on things you are watching.

Each item: id, item, store, url, an optional line (your price), and checks [{at, price}], oldest first after
reading. The file is only read.

In a real install, something else fills this file: a small scheduled script that reads each product page or a
store's public price feed and appends a check. Keep that script separate from the watcher, polite (a few checks a
day) and within each store's terms. Nothing here buys anything.
"""
import json
from datetime import datetime


def read(path):
    with open(path, encoding="utf-8") as f:
        items = json.load(f)["watching"]
    for it in items:
        for c in it["checks"]:
            c["at"] = datetime.fromisoformat(c["at"])
            c["price"] = float(c["price"])
        it["checks"].sort(key=lambda c: c["at"])
    return items
