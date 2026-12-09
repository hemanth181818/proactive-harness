"""supply watchers that replace the old daily-proactive jobs (Ravi, Asha, Wes, Owen) and the
operations-board pulse. Read-only, through the fast tools' query path. Written fresh; the old scripts were read for
logic only.

Kinds:
  supply.wh_dispatch    (Wes)  open Marketplace A (Amazon VC) PO lines the main warehouse can fully pack now
  supply.po_shortfall   (Asha)   open Marketplace A PO lines the WH can't cover: cancel the balance or map to inbound
  supply.po_appointment (Ravi)    Marketplace B POs raised in the last 14 days, still open, with no dock appointment
  supply.drr_vs_bau     (Asha; Owen reads it in his daily summary)  SKUs selling well below or above their
                                   September normal (BAU 10+/day; 20% under or 30% over)

The two Marketplace A PO kinds read amazon_spapi_vendor_purchase_orders; when that sync is stale (past its line) they
hold back instead of acting on old POs, and say so in the run log (the tech agent already pings the stale sync).
"""
from __future__ import annotations

from datetime import date

from .base import Finding, T, day, short, unconfirmed, why

WH_NODE = "MAIN_WH"
BAU_FROM, BAU_TO = "2026-09-01", "2026-09-30"  # the September normal the old job used (pre-festive)


def _lakh(v: float) -> str:
    return f"₹{float(v) / 1e5:.1f}L"


def vc_po_freshness(q) -> tuple[bool, str, int]:
    d = q("supply", "SELECT MAX(synced_at)::date d FROM amazon_spapi_vendor_purchase_orders")[0]["d"]
    age = (date.today() - d).days if d else 999
    return age <= 1, str(d), age


def open_vc_lines(q) -> list[dict]:
    return q("supply", f"""
        SELECT po.purchase_order_number AS po, po.purchase_order_date::date AS po_date, pol.canonical_sku AS sku,
               COALESCE(NULLIF(pol.title, ''), p.product_name, pol.canonical_sku) AS title,
               pol.remaining_accepted_quantity::int AS rem, COALESCE(b.qty, 0)::int AS wh
        FROM amazon_spapi_vendor_purchase_order_lines pol
        JOIN amazon_spapi_vendor_purchase_orders po ON pol.purchase_order_number = po.purchase_order_number
        LEFT JOIN products p ON p.canonical_sku = pol.canonical_sku
        LEFT JOIN (SELECT canonical_sku, SUM(available_qty) qty FROM inventory_position_latest
                   WHERE node_name = '{WH_NODE}' GROUP BY canonical_sku) b ON b.canonical_sku = pol.canonical_sku
        WHERE po.is_open AND pol.remaining_accepted_quantity > 0""")


def _by_po(lines: list[dict]) -> dict:
    out: dict = {}
    for l in lines:
        out.setdefault(l["po"], []).append(l)
    return out


def wh_dispatch(cfg, lines: list[dict], today: date | None = None) -> list[Finding]:
    """POs whose every open line is in the WH now: ready to pack (the old Wes job, and Ravi's open-PO check)."""
    today = today or date.today()
    out = []
    for po, ls in _by_po(lines).items():
        if any(l["wh"] < l["rem"] for l in ls):
            continue
        units = sum(l["rem"] for l in ls)
        big = max(ls, key=lambda l: l["rem"])
        po_date = ls[0]["po_date"]
        age = (today - po_date).days if po_date else 0
        n = len(ls)
        out.append(Finding(
            kind="supply.wh_dispatch", entity=f"vcpo:{po}", severity="amber", band="ready", band_rank=1,
            summary=f"Marketplace A PO {po} ({po_date}): {units} units over {n} lines, all in WH",
            what=f"Marketplace A PO {po} is ready to pack: {units:,} unit{'s' if units != 1 else ''} over {n} SKU{'s' if n != 1 else ''}, all in the WH.",
            why=why(f"Raised {day(po_date, today)}, {age} days ago; the biggest line is {short(big['title'] or big['sku'], 40)} x {big['rem']:,}", False),
            do="Pack it and reply with the Unicommerce gatepass number",
            line=f"Marketplace A PO {po}: {units:,} units ready in the WH. Pack it and share the gatepass.",
            deadline=True, remind=f"Marketplace A PO {po} packing, {units:,} units ready in the WH. Packed?",
            esc=f"Marketplace A PO {po} ({units:,} units, all in the WH) still isn't packed.",
            closed=f"Closed: Marketplace A PO {po} is packed or closed.",
            metric="units", value=float(units), direction="up_bad", extra={"age": age}))
    out.sort(key=lambda f: -f.extra["age"])  # oldest PO first
    return out


def po_shortfall(cfg, lines: list[dict]) -> list[Finding]:
    """PO lines the WH can't cover (the old Asha job's Marketplace A PO shortfall)."""
    out = []
    for po, ls in _by_po(lines).items():
        short_ls = [l for l in ls if l["wh"] < l["rem"]]
        if not short_ls:
            continue
        need = sum(l["rem"] for l in short_ls)
        have = sum(min(l["wh"], l["rem"]) for l in short_ls)
        deficit = need - have
        worst = max(short_ls, key=lambda l: l["rem"] - l["wh"])
        name = short(worst["title"] or worst["sku"], 40)
        out.append(Finding(
            kind="supply.po_shortfall", entity=f"vcpo_short:{po}", severity="amber", band="short", band_rank=1,
            summary=f"Marketplace A PO {po}: short {deficit} units over {len(short_ls)} lines",
            what=f"Marketplace A PO {po} is short {deficit:,} units: it needs {need:,} and the WH has {have:,}.",
            why=why((f"The short line is {name}, from the {day(ls[0]['po_date'])} PO" if len(short_ls) == 1 else
                     f"{len(short_ls)} lines short; the biggest gap is {name}, {worst['rem'] - worst['wh']:,} units"), False),
            do="Cancel the short balance on Vendor Central or map it to the next container",
            line=f"Marketplace A PO {po}: short {deficit:,} units. Cancel the balance on Vendor Central or map it to inbound.",
            deadline=True, remind=f"Marketplace A PO {po}, still {deficit:,} units short. Cancel or map it?",
            esc=f"Marketplace A PO {po} is still short {deficit:,} units and needs a cancel or an inbound mapping.",
            closed=f"Closed: Marketplace A PO {po} is covered or closed.",
            metric="deficit", value=float(deficit), direction="up_bad", extra={"deficit": deficit}))
    out.sort(key=lambda f: -f.extra["deficit"])
    return out


def po_appointment(cfg, q, today: date | None = None) -> list[Finding]:
    """Marketplace B POs raised in the last 14 days, open, with no dock appointment (the ops-board's E-Hub item)."""
    today = today or date.today()
    rows = q("supply", """
        SELECT po_number, reference_date, quantity_requested_total AS qty, total_cost_sum AS value, expected_date_min
        FROM purchase_orders_latest
        WHERE vendor = 'Marketplace B' AND lifecycle_status = 'open' AND appointment_booked_date_min IS NULL
          AND reference_date >= CURRENT_DATE - 14
        ORDER BY reference_date""")
    out = []
    for r in rows:
        qty = int(float(r.get("qty") or 0))
        val = float(r.get("value") or 0)
        exp = r.get("expected_date_min")
        out.append(Finding(
            kind="supply.po_appointment", entity=f"fkpo:{r['po_number']}", severity="amber", band="no slot", band_rank=1,
            summary=f"Marketplace B PO {r['po_number']} ({r['reference_date']}): {qty} units, {val:.0f}, no appointment",
            what=f"Marketplace B PO {r['po_number']} ({qty:,} units, {_lakh(val)}) has no dock slot booked; it was raised {day(r['reference_date'], today)}.",
            why=why("Open in the Marketplace B PO sheet with no appointment date" + (f"; expected by {day(exp, today)}" if exp else ""), False),
            do="Book a dock slot on E-Hub",
            line=f"Marketplace B PO {r['po_number']}: {qty:,} units, no dock slot. Book one on E-Hub.",
            deadline=True, remind=f"Marketplace B PO {r['po_number']} dock slot, {qty:,} units. Booked?",
            esc=f"Marketplace B PO {r['po_number']} ({qty:,} units) still has no dock slot on E-Hub.",
            closed=f"Closed: Marketplace B PO {r['po_number']} has a dock slot.",
            metric="qty", value=float(qty), direction="up_bad", extra={"value": val}))
    out.sort(key=lambda f: -f.extra["value"])
    return out


def drr_vs_bau(cfg, q) -> list[Finding]:
    """SKUs whose last-7-day sales rate is well below or above their September normal (the old Owen job)."""
    kind = "supply.drr_vs_bau"
    bau_min, drop, surge = T(cfg, kind, "bau_min"), T(cfg, kind, "drop_pct"), T(cfg, kind, "surge_pct")
    window = int(T(cfg, kind, "window") or 0)
    if window:  # the owner chose a rolling normal: the last N days before this week, sale days left out
        # (a sale day = a day whose company-wide units were over 1.5x that window's median day)
        bau_cte = f"""bau AS (
            SELECT s.canonical_sku, MAX(s.display_name) AS name, SUM(s.units_positive) / COUNT(DISTINCT s.business_date)::numeric AS bau
            FROM sales_daily s
            WHERE s.business_date BETWEEN CURRENT_DATE - {window + 7} AND CURRENT_DATE - 8
              AND s.business_date NOT IN (
                SELECT d FROM (SELECT business_date d, SUM(units_positive) u FROM sales_daily
                               WHERE business_date BETWEEN CURRENT_DATE - {window + 7} AND CURRENT_DATE - 8 GROUP BY 1) x
                WHERE u > 1.5 * (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY u2) FROM
                                 (SELECT SUM(units_positive) u2 FROM sales_daily WHERE business_date BETWEEN CURRENT_DATE - {window + 7} AND CURRENT_DATE - 8 GROUP BY business_date) y))
            GROUP BY s.canonical_sku HAVING SUM(s.units_positive) >= 60)"""
        label = f"its normal of the last {window // 7} weeks"
    else:
        bau_cte = f"""bau AS (SELECT canonical_sku, MAX(display_name) AS name, SUM(units_positive) / 30.0 AS bau
                     FROM sales_daily WHERE business_date BETWEEN '{BAU_FROM}' AND '{BAU_TO}'
                     GROUP BY canonical_sku HAVING SUM(units_positive) >= 60)"""
        label = "its September normal"
    rows = q("supply", f"""
        WITH {bau_cte},
             r7 AS (SELECT canonical_sku, SUM(units_positive) / 7.0 AS rec FROM sales_daily
                    WHERE business_date >= CURRENT_DATE - 7 GROUP BY canonical_sku),
             inv AS (SELECT canonical_sku, SUM(available_qty) AS soh FROM inventory_position_latest GROUP BY canonical_sku)
        SELECT b.canonical_sku AS sku, b.name, b.bau, COALESCE(r.rec, 0) AS rec, COALESCE(i.soh, 0) AS soh
        FROM bau b LEFT JOIN r7 r ON r.canonical_sku = b.canonical_sku LEFT JOIN inv i ON i.canonical_sku = b.canonical_sku
        WHERE b.bau >= {float(bau_min)}""")
    out = []
    for r in rows:
        bau, rec, soh = float(r["bau"]), float(r["rec"]), float(r["soh"])
        pct = (rec - bau) / bau * 100 if bau else 0
        if -drop < pct < surge:
            continue
        down = pct <= -drop
        doh = soh / rec if rec > 0 else None
        name = short(r["name"] or r["sku"], 40)
        stock = f"{soh:,.0f} units in stock, {doh:.0f} days at this pace" if doh is not None else f"{soh:,.0f} units in stock and no sales this week"
        band = ("down 50%+" if pct <= -50 else "down") if down else ("up 60%+" if pct >= 60 else "up")
        out.append(Finding(
            kind=kind, entity="sku:" + str(r["sku"]), severity="amber" if down else "green", band=band,
            band_rank=(2 if pct <= -50 else 1) if down else 0,
            summary=f"{r['name']}: 7d {rec:.1f}/day vs September {bau:.1f}/day ({pct:+.0f}%), stock {soh:.0f}",
            what=f"{name} sells {rec:.1f} a day this week, {abs(pct):.0f}% {'under' if down else 'over'} {label} of {bau:.1f}.",
            why=why(stock, unconfirmed(cfg, kind, "bau_min", "drop_pct", "surge_pct")),
            do=(("Restock it; low stock explains most of the drop" if soh < 7 * bau else "Check its ad budget caps and Buy Box status")
                if down else "Make sure the next factory order covers this pace"),
            decision="ping" if down else "digest",
            line=(f"{name}: {rec:.1f} a day vs {bau:.1f} normal ({pct:+.0f}%), {soh:,.0f} in stock. Restock it." if down and soh < 7 * bau else
                  f"{name}: {rec:.1f} a day vs {bau:.1f} normal ({pct:+.0f}%). Check ad caps and the Buy Box." if down
                  else f"{name}: {rec:.1f} a day vs {bau:.1f} normal ({pct:+.0f}%). Make sure the next order covers it."),
            metric="drr", value=round(rec, 1), direction="down_bad", extra={"pct": abs(pct)}, tv={"drop_pct": -pct if down else pct}))
    out.sort(key=lambda f: (f.severity != "amber", -f.extra["pct"]))
    return out
