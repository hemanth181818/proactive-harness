"""A read-only "python" source for the example: tracking events as a list of parcels.

Each parcel: id, item, seller, carrier, promised (YYYY-MM-DD), link, and events [{at, status, place}], oldest first
after reading. The file is only read.

In a real install, fill this file from where your tracking lives: a carrier's tracking API read with a key passed by
NAME (ctx.secret("CARRIER_API_KEY")), or the shipping emails your inbox export already holds. Nothing here signs in
anywhere or changes a delivery.
"""
import json
from datetime import date, datetime


def read(path):
    with open(path, encoding="utf-8") as f:
        parcels = json.load(f)["parcels"]
    for p in parcels:
        p["promised"] = date.fromisoformat(p["promised"]) if p.get("promised") else None
        for e in p["events"]:
            e["at"] = datetime.fromisoformat(e["at"])
        p["events"].sort(key=lambda e: e["at"])
    return parcels
