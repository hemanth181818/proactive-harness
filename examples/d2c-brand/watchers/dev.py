"""tech (the tech agent) watcher: pipeline freshness from the fast tools' dev_q.cmd_status.

Kinds: dev.pipeline_stale (a source past its freshness line; band = the date it stops at, so it pings once per
stall, not every day it stays stale), dev.pipeline_recovered (green: a stale source caught up). Owner Tara.
Each ping says which decisions are blind while it's stale, and the fix.
"""
from __future__ import annotations

import os
import re
from datetime import date

from .base import Finding, day, emit, load_state, skip, unconfirmed, why
from .supply import stale_findings


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


FIX = {  # dev_q label -> (threshold key, table, what is blind, the fix)
    "the supply DB sales (Shopify)": ("sla_shopify", "sales_daily (shopify)", "D2C DRR and the WH reserve for D2C are off", "Check the Shopify sales sync job's last run and logs"),
    "the supply DB sales (Amazon VC)": ("sla_vc_sales", "sales_daily (amazon_vc)", "Amazon DRR reads low, so order quantities come out too small", "Check the Amazon VC sales sync job's last run and logs"),
    "the supply DB sales (Quick Commerce C)": ("sla_quick_commerce_c", "sales_daily (quick_commerce_c)", "Quick Commerce C DRR and top-ups are blind", "Check the Quick Commerce C sales sync job's last run and logs"),
    "Inventory master sheet": ("sla_inventory", "inventory_master_latest", "every stock, reorder and top-up call uses old stock", "Check the inventory master sheet sync job"),
    "Marketplace B sheet": ("sla_fk_sheet", "sheet_fk_mp_sales", "Marketplace B sales read low, so Marketplace B top-ups and Marketplace B ad calls are blind", "Check the Marketplace B sheet sync and whether the sheet itself is updated"),
    "Amazon VC PO sync (SP-API)": ("sla_vc_po", "amazon_spapi_vendor_purchase_orders", "we can't see new VC POs, so PO acceptance and Marketplace A top-ups are blind", "Check the SP-API vendor PO sync job and its credentials"),
    "the ads DB Meta ads": ("sla_meta", "ad_daily_metrics (meta)", "Meta ROAS and no-order checks are blind", "Check the the ads DB Meta sync and its token"),
    "Amazon Ads daily report": ("sla_ads_report", "data/amazon_ads_report_<date>.json", "Amazon spend, bleeder and winner checks are blind", "Check the Amazon Ads report job on the agent's machine"),
}


def run(cfg, *, state_dir=None, now=None, dry=False) -> list[dict]:
    import dev_q

    kind, agent, res = "dev.pipeline_stale", "tech", []
    try:
        st = dev_q.cmd_status()
    except Exception as e:
        return [skip(kind, f"freshness read failed: {str(e)[:120]}")]
    labels = {lab: (key, table, blind, "ping") for lab, (key, table, blind, fix) in FIX.items()}
    stale = stale_findings(cfg, st, kind, labels, now)
    for f in stale:  # the tech agent's wording: the fix
        lab = f.summary.split(":")[0]
        f.do = FIX[lab][3]
        f.line = f"{lab}: stuck since {day(f.band.replace('since ', ''))}. {FIX[lab][3]}."
        f.deadline = True
        f.remind = f"{lab}, stuck since {day(f.band.replace('since ', ''))}. Fixed?"
        f.esc = f"{lab} has been stuck since {day(f.band.replace('since ', ''))}; {FIX[lab][2]}."
        f.closed = f"Closed: {lab} is syncing again."
    failed = [x for x in st.get("stale") or [] if "check failed" in x or "unreachable" in x]
    for x in failed:
        lab = x.split(":")[0]
        stale.append(Finding(kind=kind, entity="pipeline:" + _norm(lab), severity="amber", band="check failed",
                             band_rank=2, summary=x[:200], what=f"{lab}: the freshness check failed on {day(date.today())}.",
                             why=why(x[len(lab) + 1:].strip()[:150] or "No detail", False), do="Check the DB proxy and read-only user for it"))
    prev = set(load_state(kind, state_dir).get("seen", {}))
    res.append(emit(cfg, agent, kind, stale, first_n=3, per_run_n=2, ping_n=3, state_dir=state_dir, now=now, dry=dry))
    now_stale = {f.entity for f in stale}
    fresh = {"pipeline:" + _norm(f["source"]): f for f in st.get("freshness") or []}
    rec = []
    for ent in sorted(prev - now_stale):
        f = fresh.get(ent)
        if not f:
            continue
        rec.append(Finding(kind="dev.pipeline_recovered", entity=ent, severity="green", band="fresh", band_rank=0, decision="digest",
                           summary=f"{f['source']} caught up: latest {f['latest']}",
                           what=f"{f['source']} caught up: latest data {f['latest']}, {f['age_days']} days old.",
                           line=f"{f['source']} caught up, data to {day(f['latest'])}. Nothing to do."))
    res.append(emit(cfg, agent, "dev.pipeline_recovered", rec, first_n=5, per_run_n=5, ping_n=0, state_dir=state_dir, now=now, dry=dry))
    res.append(run_parity(cfg, state_dir=state_dir, now=now, dry=dry))
    return res


# ---- dev.drr_parity: the inventory master's per-channel DRR vs the the supply DB DB (read-only) ---------------------------
# Replaces marketing's 10:30 "Overall Inventory Master DRR Channel Watchdog". It reads the sheet with a read-only
# service-account scope and never writes to it (the old job wrote audit cells). Owner: Tara (a data-correctness
# fault). The sheet id lives in watchers/sources.json ("inventory_master_sheet_id"), not in code.
PARITY_FIX = {
    "Marketplace B": "Make the Sales DRR pivot include 'Marketplace B' as well as 'Marketplace B'",
    "Quick Commerce C": "Map the Quick Commerce C item IDs in the Revenue and Run Rate per SKU sheet",
    "Shopify": "Make the Shopify DRR fall back to 30 days when 7 days is 0 (out-of-stock weeks)",
    "Marketplace A": "Fix the Marketplace A VLOOKUP for the missing SKUs",
}
INSTALL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # this example install (examples/d2c-brand)
SA_FILE = os.path.join(INSTALL, "secrets", "sa-credentials.json")
SOURCES = os.path.join(INSTALL, "watchers", "sources.json")


def parity_findings(sheet_rows: list, db: dict) -> list[Finding]:
    """sheet_rows: Master!A4:AU rows (SKU col 1, name 2, status 33, type 35, Marketplace A DRR 43, FK 44, Shopify 45,
    Quick Commerce C 46). db: sku -> {shopify_7d, shopify_30d, fk_7d, fk_30d, vc_7d, vc_30d, quick_commerce_c_7d, quick_commerce_c_30d}.
    The same rules as the old watchdog: the sheet shows 0 for a channel the DB says is selling."""
    gaps: dict = {}
    for r in sheet_rows:
        g = lambda i: r[i].strip() if len(r) > i and r[i] else ""
        if g(33) != "Active" or g(35) != "SKU":
            continue
        sku, name = g(1), g(2)
        num = lambda i: float(g(i).replace(",", "") or 0)
        d = db.get(sku, {})
        f = lambda k: float(d.get(k) or 0)
        checks = [("Quick Commerce C", num(46), f("quick_commerce_c_7d") > 1.0, f("quick_commerce_c_7d")),
                  ("Marketplace B", num(44), f("fk_7d") > 0.5 or f("fk_30d") > 1.0, f("fk_7d")),
                  ("Shopify", num(45), f("shopify_30d") > 1.0, f("shopify_30d")),
                  ("Marketplace A", num(43), f("vc_7d") > 1.0, f("vc_7d"))]
        for ch, sheet_v, selling, db_v in checks:
            if selling and sheet_v == 0:
                gaps.setdefault(ch, []).append((name or sku, db_v))
    out = []
    for ch, items in gaps.items():
        items.sort(key=lambda x: -x[1])
        n = len(items)
        top = items[0]
        band, rank = ("20+", 3) if n >= 20 else ("5-19", 2) if n >= 5 else ("1-4", 1)
        out.append(Finding(
            kind="dev.drr_parity", entity=f"drr_parity:{_norm(ch)}", severity="amber", band=band, band_rank=rank,
            summary=f"Inventory master shows 0 {ch} DRR for {n} SKUs the DB says are selling",
            what=f"The inventory master shows 0 {ch} sales for {n} SKU{'s' if n != 1 else ''} the DB says are selling.",
            why=why(f"Biggest: {top[0][:40]} sells {top[1]:.1f} a day on {ch} per the DB; the sheet has 0", False),
            do=PARITY_FIX[ch], line=f"Inventory master: 0 {ch} sales for {n} selling SKU{'s' if n != 1 else ''}. {PARITY_FIX[ch]}.",
            deadline=True, remind=f"Inventory master {ch} sales, still 0 for {n} selling SKUs. Fixed?",
            esc=f"the inventory master still shows 0 {ch} sales for {n} SKUs the DB says are selling.",
            closed=f"Closed: the inventory master's {ch} sales match the DB again.",
            metric="skus", value=float(n), direction="up_bad"))
    return out


def _db_channel_drr(q) -> dict:
    rows = q("supply", """
        SELECT canonical_sku AS sku,
          SUM(CASE WHEN marketplace='shopify' AND business_date >= CURRENT_DATE - 7 THEN units_positive ELSE 0 END) / 7.0 AS shopify_7d,
          SUM(CASE WHEN marketplace='shopify' THEN units_positive ELSE 0 END) / 30.0 AS shopify_30d,
          SUM(CASE WHEN marketplace='marketplace-b' AND business_date >= CURRENT_DATE - 7 THEN units_positive ELSE 0 END) / 7.0 AS fk_7d,
          SUM(CASE WHEN marketplace='marketplace-b' THEN units_positive ELSE 0 END) / 30.0 AS fk_30d,
          SUM(CASE WHEN marketplace='amazon_vc' AND business_date >= CURRENT_DATE - 7 THEN units_positive ELSE 0 END) / 7.0 AS vc_7d,
          SUM(CASE WHEN marketplace='amazon_vc' THEN units_positive ELSE 0 END) / 30.0 AS vc_30d,
          SUM(CASE WHEN marketplace='quick_commerce_c' AND business_date >= CURRENT_DATE - 7 THEN units_positive ELSE 0 END) / 7.0 AS quick_commerce_c_7d,
          SUM(CASE WHEN marketplace='quick_commerce_c' THEN units_positive ELSE 0 END) / 30.0 AS quick_commerce_c_30d
        FROM sales_daily WHERE business_date >= CURRENT_DATE - 30 GROUP BY canonical_sku""")
    return {r["sku"]: r for r in rows}


def _sheet_rows() -> list:
    import json
    import sys
    import urllib.parse
    import urllib.request
    from google.oauth2 import service_account
    import google.auth.transport.requests
    with open(SOURCES, encoding="utf-8") as f:
        sheet = json.load(f)["inventory_master_sheet_id"]
    creds = service_account.Credentials.from_service_account_file(SA_FILE, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    creds.refresh(google.auth.transport.requests.Request())
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet}/values/{urllib.parse.quote('Master!A4:AU250')}?valueRenderOption=FORMATTED_VALUE"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Bearer {creds.token}"}), timeout=30) as r:
        return json.loads(r.read()).get("values", [])


def run_parity(cfg, *, state_dir=None, now=None, dry=False) -> dict:
    """Once a day, after 10:30 IST (the sheet refreshes in the morning)."""
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from common import q
    ist = (now or _dt.now(_tz.utc)).astimezone(_tz(_td(hours=5, minutes=30)))
    st = load_state("dev.drr_parity.day", state_dir)
    if (ist.hour, ist.minute) < (10, 30):
        return skip("dev.drr_parity", "runs after 10:30")
    if st.get("checked") == ist.date().isoformat():
        return skip("dev.drr_parity", "already checked today")
    try:
        found = parity_findings(_sheet_rows(), _db_channel_drr(q))
    except Exception as e:
        return skip("dev.drr_parity", f"read failed: {type(e).__name__}: {str(e)[:120]}")
    from .base import save_state
    save_state("dev.drr_parity.day", {"checked": ist.date().isoformat()}, state_dir)
    return emit(cfg, "tech", "dev.drr_parity", found, first_n=4, per_run_n=4, ping_n=2, state_dir=state_dir, now=now, dry=dry)
