"""finance watcher: finance.recon_gap from the latest month's receivables workbook (fast tools' finance_q.cmd_recon).

Only runs when the workbook parses cleanly: the platform table (section 3, the row with "Collection %") must have
10 cells a row, numbers where numbers belong, and its rows must add up to its TOTAL row (orders exactly, values
within Rs 1). Otherwise the kind is skipped and says why. Wording rule: unsettled orders are "Recent / In-Flight",
never "Unpaid". Owner: finance.* (Asha).
"""
from __future__ import annotations

import re
from datetime import date

from .base import Finding, T, emit, skip, unconfirmed, why

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


class ParseError(ValueError):
    pass


def _num(x: str) -> float:
    m = re.match(r"^\s*(-?[\d,]+(?:\.\d+)?)", x or "")
    if not m:
        raise ParseError(f"not a number: {x[:30]!r}")
    return float(m.group(1).replace(",", ""))


def parse_platforms(lines: list[str]) -> tuple[list[dict], dict]:
    try:
        h = next(i for i, l in enumerate(lines) if "Collection %" in l and l.split(" | ")[0].lower().startswith("platform"))
    except StopIteration:
        raise ParseError("no platform table with a Collection % column")
    rows, total = [], None
    for l in lines[h + 1:]:
        cells = [c.strip() for c in l.split(" | ")]
        if len(cells) != 10:
            raise ParseError(f"row has {len(cells)} cells, expected 10: {cells[0][:30]!r}")
        r = {"platform": cells[0], "orders": _num(cells[1]), "gmv": _num(cells[2]), "settled_orders": _num(cells[3]),
             "net_cash": _num(cells[6]), "recv_orders": _num(cells[7]), "recv_value": _num(cells[8]),
             "collection": cells[9]}
        if cells[0].upper().startswith("TOTAL"):
            total = r
            break
        rows.append(r)
    if total is None or not rows:
        raise ParseError("platform table has no TOTAL row")
    if abs(sum(r["orders"] for r in rows) - total["orders"]) > 0.5:
        raise ParseError("platform orders don't add up to the TOTAL row")
    if abs(sum(r["recv_value"] for r in rows) - total["recv_value"]) > 1:
        raise ParseError("receivable values don't add up to the TOTAL row")
    if abs(sum(r["gmv"] for r in rows) - total["gmv"]) > 1:
        raise ParseError("GMV doesn't add up to the TOTAL row")
    return rows, total


def lakh(v: float) -> str:
    return f"₹{v / 1e5:.1f}L"


def _coll(r) -> float:
    return _num(r["collection"]) if re.match(r"^\s*[\d.]", r["collection"]) else 0.0


def recon_gap(res: dict, month: str, cfg=None) -> list[Finding]:
    kind = "finance.recon_gap"
    rows, tot = parse_platforms(res.get("summary") or [])
    if tot["recv_value"] <= 0:
        return []
    pct = tot["recv_value"] / tot["gmv"] * 100 if tot["gmv"] else 0
    line = T(cfg, kind, "inflight_pct") if cfg else 10
    if pct < line:
        return []
    band, rank = ("30%+", 4) if pct >= 30 else ("20-30%", 3) if pct >= 20 else ("10-20%", 2) if pct >= 10 else ("<10%", 1)
    live = [r for r in rows if r["recv_value"] > 0]
    worst = min(live, key=lambda r: (_coll(r), -r["recv_value"]))
    nxt = sorted([r for r in live if r is not worst], key=lambda r: (_coll(r), -r["recv_value"]))
    y, m = int(month[:4]), int(month[5:7])
    mname = MONTHS[m - 1]
    chan = re.sub(r"\s*\(.*?\)", "", worst["platform"]).strip()
    note = " (statement pending)" if "pending" in worst["collection"].lower() else ""
    coll = re.match(r"^\s*([\d.]+%)", worst["collection"])
    share = worst["recv_value"] / tot["recv_value"] * 100
    nx = ""
    if nxt:
        nname = re.sub(r"\s*\(.*?\)", "", nxt[0]["platform"]).strip()
        nx = f"; next is {nname} at {_coll(nxt[0]):g}% collected"
    return [Finding(
        kind="finance.recon_gap", entity=f"recon:{month}", severity="amber", band=band, band_rank=rank,
        summary=f"{mname} {y} recon ({res.get('file')}): {tot['recv_value']:.0f} of {tot['gmv']:.0f} receivable, {tot['recv_orders']:.0f} orders",
        what=f"We should chase the {chan} {mname} statement: {lakh(worst['recv_value'])} across {int(worst['recv_orders']):,} orders isn't tied out{note}.",
        why=why(f"That's {share:.0f}% of the {lakh(tot['recv_value'])} still Recent / In-Flight from {mname}{nx}",
                unconfirmed(cfg, kind, "inflight_pct") if cfg else False),
        do=f"Download the {chan} {mname} merchant statement and add it to the recon",
        line=f"{chan} {mname}: {lakh(worst['recv_value'])} across {int(worst['recv_orders']):,} orders not tied out. Chase the statement.",
        deadline=True,
        remind=f"{chan} {mname} statement. {lakh(worst['recv_value'])} across {int(worst['recv_orders']):,} orders still not tied out. Chased it?",
        esc=f"the {chan} {mname} statement is still missing; {lakh(worst['recv_value'])} across {int(worst['recv_orders']):,} orders isn't tied out.",
        closed=f"Closed: {chan} {mname} is tied out.",
        steps=f"Download the {chan} {mname} merchant statement and add it to the reconciliation workbook.",
        evidence=f"Workbook {res.get('file')}, sheet {res.get('sheet')}, modified {res.get('modified')}.",
        metric="receivable", value=round(tot["recv_value"]), direction="up_bad", tv={"inflight_pct": pct})]


def run(cfg, *, state_dir=None, now=None, dry=False, today: date | None = None) -> list[dict]:
    import finance_q

    today = today or date.today()
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    month = f"{y}-{m:02d}"
    try:
        res = finance_q.cmd_recon(month)
    except Exception as e:
        return [skip("finance.recon_gap", f"workbook read failed: {str(e)[:120]}")]
    if res.get("error"):
        return [skip("finance.recon_gap", res["error"])]
    if res.get("note"):  # the month's own workbook isn't there; never ping off another month's file
        return [skip("finance.recon_gap", res["note"])]
    try:
        found = recon_gap(res, month, cfg)
    except ParseError as e:
        return [skip("finance.recon_gap", f"workbook not clean to parse: {e}")]
    out = emit(cfg, "finance", "finance.recon_gap", found, first_n=1, per_run_n=1, ping_n=1, state_dir=state_dir, now=now, dry=dry)
    out["file"] = res.get("file")
    return [out]
