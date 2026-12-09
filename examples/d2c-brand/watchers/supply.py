"""supply watchers: the Overall Inventory Master, China inbound and the supply DB data freshness, through the fast tools.

Kinds: supply.order_now, supply.reorder, supply.china_inbound (owner Asha). Stale-data facts go to one owner
only: Tara via the tech agent (dev.pipeline_stale), not to Ravi (2026-12-08).
Owners come from team.md (supply.* Ravi unless a row names someone else). Lines are each owner's own
(proactive_harness.learn); the order model's target DOH, lead time and order-now line come live from the supply DB's
decision_thresholds unless the owner has set their own.

The agent makes the call itself. The master's action is one input: when it disagrees, it says so.
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta

from .base import Finding, T, day, emit, short, skip, unconfirmed, why


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _f(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def weighted_drr(r: dict, w: dict) -> float:
    """the supply DB's weighted_signal (7d 0.5, 30d 0.35, 60d 0.15). The inventory master has 7d, 14d and an overall
    DRR, not 30d/60d, so 14d stands in for 30d and the overall DRR for 60d (labelled approximation)."""
    w7, w30, w60 = _f(w.get("weight_7d", 0.5)), _f(w.get("weight_30d", 0.35)), _f(w.get("weight_60d", 0.15))
    d7, d14, dall = _f(r.get("overall_drr_7d")), _f(r.get("overall_drr_14d")), _f(r.get("overall_drr"))
    tot = w7 + w30 + w60
    return (w7 * d7 + w30 * d14 + w60 * dall) / tot if tot else d7


def order_qty(stock: float, incoming: float, drr: float, target_doh: float, moq: int | None) -> int:
    """target DOH x DRR - stock - incoming, rounded up to the MOQ (a whole number of MOQs, at least one)."""
    need = math.ceil(target_doh * drr - stock - incoming)
    if need <= 0:
        return 0
    if moq and moq > 1:
        return max(moq, math.ceil(need / moq) * moq)
    return need


def _lakh(v: float) -> str:
    return f"₹{v / 1e5:.1f}L"


def order_now(cfg, raw_rows: list[dict], dt: dict, products: dict, today: date | None = None) -> list[Finding]:
    kind = "supply.order_now"
    today = today or date.today()
    om, on, ws = dt.get("order_model", {}), dt.get("order_now", {}), dt.get("weighted_signal", {})
    target = T(cfg, kind, "target_doh", default=_f(om.get("target_doh")) or None)
    lead = T(cfg, kind, "lead_time", default=_f(om.get("lead_time_days")) or None)
    line = T(cfg, kind, "order_doh", default=_f(on.get("doh_days")) or None)
    red_cover, red_drr = T(cfg, kind, "red_cover"), T(cfg, kind, "red_drr")
    out = []
    for r in raw_rows:
        drr = weighted_drr(r, ws)
        if drr <= 0:
            continue
        stock = _f(r.get("total_inventory"))
        inc = _f(r.get("incoming_sea")) + _f(r.get("incoming_air"))
        cover_now, cover_all = stock / drr, (stock + inc) / drr
        moq = int(_f(r.get("moq"))) or None
        qty = order_qty(stock, inc, drr, target, moq)
        ours = cover_all < line and qty > 0
        master = (r.get("action") or "").upper() == "ORDER NOW"
        if not ours and not master:
            continue
        name = short(r.get("uc_sku_name"), 38)
        sku = r.get("canonical_sku")
        info = products.get(sku) or {}
        img = info.get("image_url")
        att = {"title": r.get("uc_sku_name") or sku, "image_url": img, "description": f"SKU {sku}"} if img else None
        if not ours:  # the master says order; the agent disagrees and says why (a digest line, not a ping)
            out.append(Finding(
                kind=kind, entity="sku:" + (sku or _norm(name)), severity="info", band="hold", band_rank=0, decision="digest",
                summary=f"{r.get('uc_sku_name')}: master ORDER NOW, agent holds; cover incl. incoming {cover_all:.0f}d",
                what=f"The master says order {name}; I'd hold: stock plus incoming covers {cover_all:.0f} days.",
                line=f"{name}: the master says order, but with incoming it has {cover_all:.0f} days. Hold.",
                metric="doh", value=round(cover_all, 1), direction="down_bad", extra={"score": 0}, tv={"order_doh": cover_all}))
            continue
        out_on = today + timedelta(days=int(cover_now))
        days_out = max(0, round(lead - cover_all))
        price = info.get("price")
        # lost sales: only when cover (with incoming) is under the lead time, as an upper bound
        lost = f"up to ~{_lakh(days_out * drr * price)} if we're out until the PO lands" if price and days_out else ""
        red = cover_now <= red_cover and drr >= red_drr
        inc_txt = f"{inc:,.0f} incoming" if inc else "nothing incoming"
        what = (f"We should order {qty:,} of {name} now; it is already out of stock." if stock <= 0
                else f"We should order {qty:,} of {name} now; it runs out around {day(out_on)}.")
        if days_out:
            base = (f"{cover_now:.0f} days of cover at {drr:.0f} a day, {inc_txt}; a PO takes {lead:.0f} days, so "
                    + (lost if lost else f"we'd be out ~{days_out} days"))
        else:
            base = f"{cover_now:.0f} days of cover at {drr:.0f} a day, {inc_txt}; a PO today lands before we run out"
        if not master:
            base += "; the master hasn't flagged it yet"
        band, rank = (("out", 5) if stock <= 0 else ("red", 4) if red else ("short", 3) if days_out else ("order", 1))
        out.append(Finding(
            kind=kind, entity="sku:" + (sku or _norm(name)), severity="red" if red else "amber", band=band, band_rank=rank,
            summary=f"{r.get('uc_sku_name')}: order {qty}, stock {stock:.0f}, incoming {inc:.0f}, DRR(w) {drr:.2f}, cover {cover_now:.1f}d, out ~{days_out}d",
            what=what, why=why(base, red and unconfirmed(cfg, kind, "red_cover", "red_drr")),
            line=(f"{name}: out of stock, selling {drr:.0f} a day. Order {qty:,} now." if stock <= 0
                  else f"{name}: {cover_now:.0f} days of stock at {drr:.0f} a day. Order {qty:,} now."),
            deadline=True,
            remind=(f"{name} order. It's out of stock. Order {qty:,}?" if stock <= 0
                    else f"{name} order. Cover is now {cover_now:.0f} days, runs out {day(out_on)}. Order {qty:,}?"),
            esc=(f"{name} is out of stock and needs a PO of {qty:,} today." if stock <= 0
                 else f"{name} runs out {day(out_on)}, needs a PO of {qty:,} today to limit the gap."),
            closed=f"Closed: {name} now has a PO or incoming stock.",
            do=f"Raise a factory PO for {qty:,} units" + (f" ({qty // moq} x the minimum order of {moq:,})" if moq else ""),
            steps=f"Raise the PO for {qty:,} with the factory; target {target:.0f} days at {drr:.1f} a day.",
            evidence=(f"Sells {drr:.2f} a day, weighted (last 7 days {_f(r.get('overall_drr_7d')):g}, 14 days {_f(r.get('overall_drr_14d')):g}, overall {_f(r.get('overall_drr')):g}).\n"
                      f"Order = {target:.0f} days x {drr:.2f} - {stock:.0f} stock - {inc:.0f} incoming" + (f", rounded to the minimum order of {moq}." if moq else ".") + "\n"
                      f"Master action: {r.get('action') or 'none'}."),
            metric="doh", value=round(cover_now, 1), direction="down_bad",
            extra={"score": drr / max(cover_now, 1.0), "qty": qty}, attach=att, tv={"order_doh": cover_all}))
    out.sort(key=lambda f: (f.severity != "red", -f.extra["score"]))
    return out


CASE_COLUMNS = ("case_size", "case_qty", "carton_qty", "pack_size")  # none exist in inventory_master_latest today


def topup_qty(soh: float, drr: float, wh: float, shopify_drr: float, case: int | None = None,
              cover_days: float = 30, reserve_days: float = 30, wh_min: float = 20) -> dict:
    """WH -> channel top-up. need = cover x channel DRR - channel SOH, rounded up to the case size when known.
    The WH keeps a D2C reserve of max(wh_min, reserve_days x Shopify DRR); the send is capped at what is spare
    above it (whole cases when a case size is known)."""
    need = max(0, math.ceil(cover_days * drr - soh))
    if case and case > 1:
        need = math.ceil(need / case) * case
    reserve = max(int(wh_min), math.ceil(reserve_days * max(shopify_drr, 0)))
    spare = max(0, int(wh) - reserve)
    qty = min(need, spare)
    if case and case > 1 and qty < need:
        qty = (qty // case) * case
    return {"need": need, "reserve": reserve, "spare": spare, "qty": qty, "short": qty < need}


def reorder(raw_rows: list[dict], sq, cfg=None) -> list[Finding]:
    """Channel cover under the owner's line while WH holds the minimum, for Marketplace A and Marketplace B, every SKU.
    Marketplace A exclusions from Acme's rules: no Keyboard SX, no Ring Lamp. Quantity from topup_qty (D2C reserve kept)."""
    kind = "supply.reorder"
    cover_line = T(cfg, kind, "cover") if cfg else 30
    wh_min = T(cfg, kind, "wh_min") if cfg else 20
    reserve_days = T(cfg, kind, "reserve_days") if cfg else 30
    unconf = unconfirmed(cfg, kind, "reserve_days") if cfg else False
    out = []
    for r in raw_rows:
        wh = _f(r.get("unicommerce"))
        if wh < wh_min:
            continue
        name = r.get("uc_sku_name") or "?"
        case = next((int(_f(r[c])) for c in CASE_COLUMNS if r.get(c)), None)
        for ch, drr_col in (("marketplace_a", "marketplace_a_drr"), ("marketplace_b", "marketplace_b_drr")):
            if ch == "marketplace_a" and any(x in _norm(name) for x in ("keyboardsx", "ringlamp")):
                continue
            d = _f(r.get(drr_col))
            soh = _f(r.get(ch))
            if d <= 0 or soh / d >= cover_line:
                continue
            doh = soh / d
            band, rank = ("0", 4) if soh <= 0 else ("0-7", 3) if doh <= 7 else ("7-14", 2) if doh <= 14 else ("14-30", 1)
            label = sq.LABELS[ch]
            t = topup_qty(soh, d, wh, _f(r.get("shopify_drr")), case, cover_line, reserve_days, wh_min)
            nm = short(name, 34)
            days_txt = f"{doh:.0f} day{'' if round(doh) == 1 else 's'}"
            keeps = f" (keeps {t['reserve']:,} for D2C)" if t["short"] else ""
            if t["qty"] > 0:
                what = f"We should send {t['qty']:,} {nm} to {label}: {days_txt} of cover there at {d:.0f} a day; WH has {int(wh):,}."
                if t["short"]:
                    base = f"{cover_line:.0f} days there needs {t['need']:,}; WH must keep {t['reserve']:,} for D2C, so that's all it can spare"
                else:
                    base = f"That brings it to {cover_line:.0f} days and WH still keeps {t['reserve']:,} for D2C"
                do = f"Create a WH to {label} transfer for {t['qty']:,} units"
                line = f"{nm} on {label}: {days_txt} of cover. WH has {int(wh):,}. Send {t['qty']:,}{keeps}."
            else:
                what = f"{nm} has {days_txt} of cover on {label}; WH has {int(wh):,}, nothing spare above the D2C reserve."
                base = f"WH must keep {t['reserve']:,} for D2C; {label} sells {d:.0f} a day"
                do = "Hold the top-up until WH stock rises"
                line = f"{nm} on {label}: {days_txt} of cover. WH has {int(wh):,}, all kept for D2C. Hold."
            out.append(Finding(
                kind=kind, entity=f"sku:{r.get('canonical_sku') or _norm(name)}:{ch}", severity="amber",
                band=band, band_rank=rank,
                summary=f"{name} on {label}: SOH {int(soh)}, DRR {d:.2f}, cover {doh:.1f}d, WH {int(wh)}, send {t['qty']} of {t['need']} (reserve {t['reserve']})",
                what=what, why=why(base, unconf), do=do, line=line, deadline=True,
                remind=f"{nm} top-up to {label}. Cover there is now {days_txt}, WH has {int(wh):,}. Send {t['qty']:,}?",
                esc=f"{nm} has {days_txt} of cover on {label}; send {t['qty']:,} from WH today.",
                closed=f"Closed: {nm} on {label} is back above {cover_line:.0f} days of cover.",
                steps=f"Create a WH to {label} transfer for {t['qty']:,} units." if t["qty"] else "Nothing to send until WH stock rises.",
                metric="channel_doh", value=round(doh, 1), direction="down_bad", extra={"score": d / max(doh, 1.0), **t},
                tv={"cover": doh}))
    out.sort(key=lambda f: -f.extra["score"])
    return out


def slip_days(days_to_stockout: int, buffer_days: float) -> int:
    """How many more days a late shipment can slip before we run out: stock-out - today - transit buffer."""
    return int(days_to_stockout - buffer_days)


def china_inbound(cfg, sq, items: list[dict], today: date | None = None) -> list[Finding]:
    """Open China shipments whose WH ETA has passed (amber) or is due within the owner's window (green heads-up),
    stated as what they mean for stock: when we run out, and how many more days the shipment can slip.
    Order: fresh slips (<= 30 days late) first, then arrivals due soon, then long-overdue ones."""
    from .marketing import match_products
    kind = "supply.china_inbound"
    today = today or date.today()
    due_days = T(cfg, kind, "due_days")
    buffer_days = T(cfg, kind, "transit_buffer")
    risk_days = T(cfg, kind, "risk_days")
    res = sq.cmd_incoming("")
    fresh, soon, old = [], [], []
    for s in res.get("shipments") or []:
        eta = s.get("eta_warehouse")
        if not eta:
            continue
        if isinstance(eta, str):
            eta = date.fromisoformat(eta[:10])
        n = (eta - today).days
        qty = int(_f(s.get("qty")))
        title = short(s.get("title"), 34)
        m = match_products([s.get("title") or ""], items).get(s.get("title") or "", [])
        units = sum(i["total"] for i in m)
        drr = sum(i["drr_7d"] for i in m)
        cover = units / drr if drr > 0 else None
        ent = "shipment:" + _norm(s.get("po_number") or s.get("title"))
        base_kw = dict(kind=kind, entity=ent, metric="eta_days", value=float(n), direction="down_bad",
                       summary=f"{s.get('title')} PO {s.get('po_number')}: {qty} units, {s.get('status')}, ETA {eta}, stock {units}, DRR {drr:.2f}")
        if n < 0:
            if cover is not None:
                to_out = int(cover)                       # days from today until we run out
                out_on = today + timedelta(days=to_out)
                slack = slip_days(to_out, buffer_days)    # stock-out - today - transit buffer (WH to sellable)
                if units <= 0:
                    what = f"{title} ({qty:,} units) is {-n} days late and we're already out of stock."
                elif to_out > risk_days:
                    what = f"{title} ({qty:,} units) is {-n} days late; no stock risk yet, we have stock until {day(out_on, today)}."
                else:
                    what = (f"{title} ({qty:,} units) is {-n} days late; we run out {day(out_on, today)}, so it can slip "
                            f"{slack} more day{'' if slack == 1 else 's'}." if slack > 0 else
                            f"{title} ({qty:,} units) is {-n} days late; we run out {day(out_on, today)}, before it can be sellable.")
                base = f"{units:,} in stock at {drr:.0f} a day; status {s.get('status')}, ETA was {day(eta, today)}"
                urgent = units <= 0 or (to_out <= risk_days and slack < 14)
                do = ("Chase the forwarder today; we're out before any realistic new ETA" if urgent
                      else "Get a new ETA from the forwarder this week")
                state = ("already out of stock" if units <= 0 else "no stock risk yet" if to_out > risk_days
                         else f"we run out {day(out_on, today)}")
                line = f"{title}: {-n} days late, {state}. " + ("Chase the forwarder today." if urgent else "Get a new ETA this week.")
            else:
                what = f"{title} ({qty:,} units, {s.get('mode') or 'sea'}) is {-n} days past its {day(eta)} WH ETA."
                base = f"Status {s.get('status')}; {title} isn't in the inventory master, so I can't tie the slip to stock"
                do = "Get a new ETA from the forwarder"
                line = f"{title}: {-n} days past its {day(eta, today)} ETA. Get a new ETA from the forwarder."
            f = Finding(severity="amber", band="overdue", band_rank=2, what=what, why=why(base, False), do=do, line=line,
                        deadline=True, remind=f"{title} ETA. Now {-n} days late. Got a new ETA?",
                        esc=f"{title} ({qty:,} units) is {-n} days late and needs a new ETA from the forwarder.",
                        closed=f"Closed: {title} has landed or has a new ETA.",
                        steps="Ask the forwarder for the new ETA, then update the China inbound tracker sheet.", **base_kw)
            (fresh if -n <= 30 else old).append((n, f))
        elif n <= due_days:
            when = "today" if n == 0 else f"in {n} day{'s' if n != 1 else ''}"
            soon.append((n, Finding(severity="green", band="due", band_rank=1, decision="digest",
                                    what=f"{title} ({qty:,} units) should land at the WH on {day(eta)}, {when}.",
                                    line=f"{title} ({qty:,} units) lands at the WH {when if n else 'today'}. Plan the receiving.",
                                    why=why(f"Status {s.get('status')}", unconfirmed(cfg, kind, "due_days")), **base_kw)))
    fresh.sort(key=lambda x: -x[0])   # 2 days late before 19 days late
    soon.sort(key=lambda x: x[0])
    old.sort(key=lambda x: -x[0])
    return [f for _, f in fresh + soon + old]


SOURCES = {  # dev_q label -> (threshold key, the supply DB table, what is blind while it's stale, ping or digest)
    "Inventory master sheet": ("sla_inventory", "inventory_master_latest", "every stock, reorder and top-up call uses old stock", "ping"),
    "Amazon VC PO sync (SP-API)": ("sla_vc_po", "amazon_spapi_vendor_purchase_orders", "new Amazon VC POs are invisible, so PO acceptance and Marketplace A top-ups are blind", "digest"),
    "Marketplace B sheet": ("sla_fk_sheet", "sheet_fk_mp_sales", "Marketplace B sales and DRR read low, so FK top-ups come out too small", "digest"),
    "the supply DB sales (Amazon VC)": ("sla_vc_sales", "sales_daily (amazon_vc)", "Amazon DRR reads low, so order quantities come out too small", "digest"),
}


# When a source's newest data usually lands, IST. Before that time the previous day's data isn't due yet, so one
# more day of age is normal. Amazon Ads report: observed ~10:08 for the previous day (12-08's at 10:08), so expected
# from 10:30. VC sales (T+2) and Quick Commerce C (T+1): landing hour not measured yet, 12:00 assumed.
LANDING = {"Amazon Ads daily report": (10, 30), "the supply DB sales (Amazon VC)": (12, 0), "the supply DB sales (Quick Commerce C)": (12, 0)}


def allowed_age(lab: str, sla: float, now_ist) -> float:
    """The age (days) a source may have right now: its line, plus one day before its usual landing time."""
    hm = LANDING.get(lab)
    if hm and (now_ist.hour, now_ist.minute) < hm:
        return sla + 1
    return sla


def stale_findings(cfg, status: dict, kind: str, labels: dict, now=None) -> list[Finding]:
    from datetime import datetime, timezone
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = (now or datetime.now(timezone.utc)).astimezone(ist)
    out = []
    for f in status.get("freshness") or []:
        lab = f["source"]
        if lab not in labels or f.get("age_days") is None:
            continue
        key, table, blind, decision = labels[lab]
        sla = T(cfg, kind, key, default=f["sla_days"]) if cfg else f["sla_days"]
        if f["age_days"] <= allowed_age(lab, sla, now_ist):
            continue
        out.append(Finding(
            kind=kind, entity="pipeline:" + _norm(lab), severity="amber", band=f"since {f['latest']}", band_rank=1,
            summary=f"{lab}: latest {f['latest']}, {f['age_days']} days old, limit {sla:g}",
            what=f"{lab} has been stuck since {day(f['latest'])}, {f['age_days']} days.",
            why=why(f"Until it syncs, {blind}", unconfirmed(cfg, kind, key) if cfg else False),
            do="Treat those numbers as stale until it syncs", decision=decision,
            evidence=f"Latest row in {table}: {f['latest']}.",
            metric="age_days", value=float(f["age_days"]), direction="up_bad", tv={key: f["age_days"]}))
    out.sort(key=lambda x: -x.value)
    return out


def run(cfg, *, state_dir=None, now=None, dry=False) -> list[dict]:
    import supply_q as sq
    from . import lookups as lk

    agent, res = "supply", []
    items = []
    try:
        raw = sq.q("supply", "SELECT * FROM inventory_master_latest WHERE is_active")
        items = [sq._row(r) for r in raw]
        try:
            dt = lk.decision_thresholds()
        except Exception:
            dt = {}
        try:
            products = lk.product_info([r.get("canonical_sku") for r in raw])
        except Exception:
            products = {}
        res.append(emit(cfg, agent, "supply.order_now", order_now(cfg, raw, dt, products), first_n=3, per_run_n=3, ping_n=1, state_dir=state_dir, now=now, dry=dry))
        res.append(emit(cfg, agent, "supply.reorder", reorder(raw, sq, cfg), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    except Exception as e:
        res += [skip(k, f"inventory master read failed: {str(e)[:120]}") for k in ("supply.order_now", "supply.reorder")]
    try:
        res.append(emit(cfg, agent, "supply.china_inbound", china_inbound(cfg, sq, items), first_n=6, per_run_n=3, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    except Exception as e:
        res.append(skip("supply.china_inbound", f"incoming read failed: {str(e)[:120]}"))
    # stale data is Tara's, via the tech agent (dev.pipeline_stale); any old supply.pipeline_stale events are closed
    res.append(dict(skip("supply.pipeline_stale", "moved to dev.pipeline_stale (Tara via the tech agent)"),
                    resolved=[] if dry else cfg.store.resolve_missing(agent_seen=agent, kinds=["supply.pipeline_stale"], still_open=set(), now=now)))
    # the old daily-proactive jobs (Ravi, Asha, Wes, Owen) and the ops-board's Marketplace B slot item
    from . import supply_po as P
    q = sq.q
    try:
        fresh, synced, age = P.vc_po_freshness(q)
        if fresh:
            lines = P.open_vc_lines(q)
            res.append(emit(cfg, agent, "supply.wh_dispatch", P.wh_dispatch(cfg, lines), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
            res.append(emit(cfg, agent, "supply.po_shortfall", P.po_shortfall(cfg, lines), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
        else:  # don't act on old POs: the tech agent already pings the stale sync to Tara
            res += [skip(k, f"held: VC PO data is {age} days old (synced {synced})") for k in ("supply.wh_dispatch", "supply.po_shortfall")]
    except Exception as e:
        res += [skip(k, f"VC PO read failed: {str(e)[:120]}") for k in ("supply.wh_dispatch", "supply.po_shortfall")]
    try:
        res.append(emit(cfg, agent, "supply.po_appointment", P.po_appointment(cfg, q), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    except Exception as e:
        res.append(skip("supply.po_appointment", f"PO read failed: {str(e)[:120]}"))
    try:
        res.append(emit(cfg, agent, "supply.drr_vs_bau", P.drr_vs_bau(cfg, q), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    except Exception as e:
        res.append(skip("supply.drr_vs_bau", f"sales read failed: {str(e)[:120]}"))
    return res
