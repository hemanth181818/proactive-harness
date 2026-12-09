"""marketing watchers: Amazon Ads (daily report files) and Meta (the ads DB), through the install's read-only query helpers.

Kinds: amazon_ads.spend_cap, amazon_ads.bleeder, amazon_ads.winner, amazon_ads.spend_low_cover,
meta.zero_order_spend, meta.roas_drop. Owners come from team.md (amazon_ads.* Ravi, meta.* Mina).
Every line a watcher compares against is the owner's own (proactive_harness.learn, thresholds.json). Each ping states the
agent's own call with its reason and a size, and carries the thing itself (the ad's creative, the campaign link).
"""
from __future__ import annotations

import re
import statistics
from datetime import date, timedelta

from .base import Finding, T, day, emit, load_state, rupees, save_state, short, skip, unconfirmed, why

EXCLUDE_WORDS = ("mouseh", "oldmodel1", "oldmodel2", "oldmodel3", "oldmodel4", "oldmodel5")  # EOL (fast tools' EOL_WORDS)


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _tokens(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def _branded(name: str) -> bool:
    """'SP / Brand Core / Branded / ...' (brand defence) is always high ROAS; 'Non-Branded' is not branded."""
    return any(_norm(seg) == "branded" for seg in re.split(r"/", name or ""))


_PURPOSE_SKIP = {"nonbranded", "branded", "auto", "manual", "phrase", "exact", "broad", "kt", "ct", "sp", "sb", "sd"}


def cname(name: str) -> str:
    """A campaign's short name: product plus purpose, not the path.
    'SP/Monitor M/Clearance/Auto/Discovery' -> 'Monitor M clearance campaign'."""
    parts = [p.strip() for p in re.split(r"[/_]", name or "") if p.strip() and p.strip().upper() not in ("SP", "SB", "SD")]
    if not parts:
        return short(name, 40)
    purpose = next((p for p in parts[1:] if _norm(p) not in _PURPOSE_SKIP and len(_norm(p)) > 2), "")
    purpose = re.sub(r"^intent[-\s]*", "", purpose, flags=re.I).strip().lower().replace("catch all", "catch-all").replace("catchall", "catch-all")
    return short(f"{parts[0]} {purpose} campaign" if purpose else f"{parts[0]} campaign", 48)


def amazon_window(kq):
    latest = kq._latest_amazon_date()
    if not latest:
        return None, [], []
    end = date.fromisoformat(latest)
    rows, missing = kq._amazon_window(7, end)
    return end, rows, missing


def _campaign_attach(lk, name: str) -> tuple[dict | None, dict | None]:
    c = None
    try:
        c = lk.amazon_campaign(name)
    except Exception:
        pass
    if c and c.get("link"):
        return c, {"title": "Open the campaign in Amazon Ads", "link": c["link"],
                   "description": f"{name}\nCampaign ID {c['id']}" + (f", budget {rupees(c['budget'])}/day" if c.get("budget") else "")}
    return c, {"title": short(name, 200), "description": "No campaign ID in the the ads DB DB for this name, so no direct link."}


# ---- amazon_ads.spend_cap ---------------------------------------------------------------------------------
def spend_cap(cfg, kq, lk, end, now=None) -> list[Finding]:
    kind = "amazon_ads.spend_cap"
    rows = kq._amazon_day(end) or []
    tot = kq._sum(rows)
    cfg.store.reading("amazon_ads:account", "spend", tot["spend"], now=now)
    cap, red_at = T(cfg, kind, "cap"), T(cfg, kind, "red")
    if tot["spend"] <= cap:
        return []
    top = sorted(kq._by_campaign(rows), key=lambda c: c["spend"], reverse=True)[0]
    red = tot["spend"] >= red_at
    cut = T(cfg, "amazon_ads.bleeder", "cut_pct")
    _, att = _campaign_attach(lk, top["campaign"])
    return [Finding(
        kind=kind, entity=f"amazon_ads:account:{end.isoformat()}", severity="red" if red else "amber",
        band="red" if red else "over", band_rank=2 if red else 1,
        summary=f"Amazon Ads spend {rupees(tot['spend'])} on {end} (cap {rupees(cap)})",
        what=f"Amazon Ads spent {rupees(tot['spend'])} on {day(end)}, over your {rupees(cap)} cap.",
        why=why(f"The {cname(top['campaign'])} took {rupees(top['spend'])} at {top['roas']:.1f}x ROAS, the most of any; I'd trim it first",
                red and unconfirmed(cfg, kind, "red")),
        do=f"Cut the {cname(top['campaign'])}'s budget {cut:g}% for today",
        line=f"Amazon Ads spent {rupees(tot['spend'])} on {day(end)}, over the {rupees(cap)} cap. Cut the {cname(top['campaign'])}'s budget {cut:g}% today.",
        remind=f"Amazon spend {rupees(tot['spend'])} on {day(end)}, over the {rupees(cap)} cap. Cut {cname(top['campaign']).removesuffix(' campaign')}'s budget {cut:g}%?",
        steps="Amazon Ads console > Campaigns, sort by spend > lower the daily budget on the top one.",
        metric="spend", value=tot["spend"], direction="up_bad", attach=att, tv={"cap": tot["spend"]})]


# ---- amazon_ads.bleeder / winner ---------------------------------------------------------------------------
def amazon_bids(campaign: str, amz=None) -> tuple[str | None, list[dict]]:
    """(campaign id, its enabled keyword/target bids) from the Amazon Ads API, read-only, for naming the action a yes
    would run. No client, or any failure -> (None, []): the ping then carries steps only."""
    if amz is None:
        return None, []
    try:
        ids = getattr(amz, "_ids_cache", None)
        if ids is None:
            ids = amz._ids_cache = amz.campaign_ids()
        cid = ids.get(campaign)
        return (cid, amz.bids(cid)) if cid else (None, [])
    except Exception:
        return None, []


def bleeders(cfg, kq, lk, end, rows, amz=None) -> list[Finding]:
    from proactive_harness import learn as L
    kind = "amazon_ads.bleeder"
    min_spend, roas_line, clicks_line = T(cfg, kind, "min_spend"), T(cfg, kind, "roas"), T(cfg, kind, "min_clicks")
    cut, learned = L.size(cfg, L.owner(cfg, kind), kind, T(cfg, kind, "cut_pct"))
    acct = kq._sum(rows)
    out = []
    for c in kq._by_campaign(rows):
        if c["spend"] < min_spend:
            continue
        zero = c["orders"] == 0
        if not (zero or (c["roas"] < roas_line and c["clicks"] >= clicks_line)):
            continue
        band, rank = ("0 orders", 3) if zero else (("<1", 2) if c["roas"] < 1 else ("low", 1))
        name = cname(c["campaign"])
        _, att = _campaign_attach(lk, c["campaign"])
        what = (f"I'd pause the {name}: {rupees(c['spend'])} in 7 days and 0 orders." if zero
                else f"I'd cut the {name}'s bids {cut:g}%: {c['roas']:.1f}x ROAS on {rupees(c['spend'])} in 7 days.")
        line = (f"{name}: {rupees(c['spend'])} in 7 days, 0 orders. Pause it." if zero
                else f"{name}: {c['roas']:.1f}x ROAS on {rupees(c['spend'])} in 7 days. Cut bids {cut:g}%.")
        sn = name.removesuffix(" campaign")
        remind = (f"{sn}, {rupees(c['spend'])} in 7 days, 0 orders. Pause it?" if zero
                  else f"{sn}, {c['roas']:.1f}x ROAS on {rupees(c['spend'])}. Cut bids {cut:g}%?")
        base = f"{c['clicks']:,} clicks to {day(end)}; the whole account runs at {acct['roas']:.1f}x ROAS" + ("; size from what you approved" if learned else "")
        cid, bids = amazon_bids(c["campaign"], amz)
        action, do = None, ("Pause it" if zero else f"Cut its bids {cut:g}%")
        common = {"name": name, "clicks": c["clicks"], "roas": c["roas"], "catch_all": "catch-all" in name}
        if cid and zero:
            action = {"type": "amazon_ads.campaign.pause", "label": name, "params": {"id": cid, **common}}
        elif cid and bids:
            top = max(b["bid"] for b in bids)
            new = max(1.0, round(top * (1 - cut / 100), 2))
            same = len({b["bid"] for b in bids}) == 1
            do = f"Cut its bids {cut:g}% ({'' if same else 'top bid '}₹{top:,.2f} → ₹{new:,.2f})"
            action = {"type": "amazon_ads.campaign.bids", "label": name, "params": {"id": cid, "from": top, "to": new, **common}}
        out.append(Finding(
            kind=kind, entity="amazon_campaign:" + _norm(c["campaign"])[:90], severity="amber", band=band, band_rank=rank,
            summary=f"{c['campaign']}: spend {rupees(c['spend'])}, {c['orders']} orders, ROAS {c['roas']}, {c['clicks']} clicks, 7d to {end}",
            what=what, why=why(base, unconfirmed(cfg, kind, "min_spend", "roas", "cut_pct")), line=line, remind=remind,
            deadline=zero and c["spend"] >= 5 * min_spend,  # a big zero-order bleeder is money running out
            do=do, action=action,
            steps=f"Amazon Ads console > Campaigns > {short(c['campaign'], 80)} > " + ("pause." if zero else f"lower bids {cut:g}%."),
            metric="roas", value=c["roas"], direction="down_bad", extra={"spend": c["spend"]}, attach=att, tv={"min_spend": c["spend"]}))
    out.sort(key=lambda f: f.extra["spend"], reverse=True)
    return out


def winners(cfg, kq, lk, end, rows, covers: dict) -> list[Finding]:
    from proactive_harness import learn as L
    kind = "amazon_ads.winner"
    roas_line, min_cover = T(cfg, kind, "roas"), T(cfg, kind, "min_cover")
    clicks_line = T(cfg, "amazon_ads.bleeder", "min_clicks")
    raise_pct, learned = L.size(cfg, L.owner(cfg, kind), kind, T(cfg, kind, "raise_pct"))
    out = []
    for c in kq._by_campaign(rows):
        if c["roas"] <= roas_line or c["clicks"] < clicks_line or _branded(c["campaign"]):
            continue
        if any(w in _norm(c["campaign"]) for w in EXCLUDE_WORDS):
            continue
        name = cname(c["campaign"])
        sn = name.removesuffix(" campaign")
        r1 = f"{c['roas']:.1f}x"
        rx = f"{r1} ROAS"
        camp, att = _campaign_attach(lk, c["campaign"])
        cover = covers.get(kq._product(c["campaign"]))
        stock = f"{cover:.0f} days of stock" if cover is not None else "stock I couldn't match"
        avg = c["spend"] / 7
        budget = (camp or {}).get("budget")
        decision = "ping"
        if cover is not None and cover < min_cover:
            what = f"{name}: {rx}, but only {cover:.0f} days of stock, so I wouldn't scale it."
            base = f"{c['orders']} orders from {c['clicks']:,} clicks in 7 days; more spend brings the stock-out forward"
            do, decision = "Leave the budget as it is until stock lands", "digest"
            line = f"{name}: {rx}, but only {cover:.0f} days of stock. Leave the budget until stock lands."
            remind = f"{sn}, {rx}, {cover:.0f} days of stock. Keep the budget as is?"
        elif budget and avg >= 0.9 * budget:
            what = f"{name}: {rx}, spending its whole {rupees(budget)}/day."
            base = f"{c['orders']} orders from {c['clicks']:,} clicks in 7 days; {stock} covers the extra sales"
            do = f"Raise the daily budget to {rupees(budget * (1 + raise_pct / 100))}"
            line = f"{name}: {rx}, spending its full {rupees(budget)}/day. Raise the budget to {rupees(budget * (1 + raise_pct / 100))}."
            remind = f"{sn}, {rx}, spending its full {rupees(budget)}/day. Raise the budget {raise_pct:g}%?"
        elif budget:
            what = f"{name}: {rx}, only {rupees(avg)} of its {rupees(budget)}/day spent."
            base = f"Budget isn't the limit; {c['orders']} orders from {c['clicks']:,} clicks in 7 days, {stock}"
            do = f"Raise its bids {raise_pct:g}% to win more clicks"
            line = f"{name}: {rx}, only {rupees(avg)} of its {rupees(budget)}/day spent. Raise bids {raise_pct:g}% to get more clicks."
            remind = f"{sn}, {rx}, {rupees(avg)} of {rupees(budget)}/day spent. Raise bids {raise_pct:g}%?"
        else:
            what = f"{name}: {rx} on {rupees(c['spend'])} in 7 days."
            base = f"{c['orders']} orders from {c['clicks']:,} clicks; {stock}"
            do = f"Raise its budget or bids {raise_pct:g}%"
            line = f"{name}: {rx} on {rupees(c['spend'])} in 7 days. Raise its budget or bids {raise_pct:g}%."
            remind = f"{sn}, {rx} on {rupees(c['spend'])} in 7 days. Scale it {raise_pct:g}%?"
        if learned:
            base += "; size from what you approved"
        band, rank = ("25x+", 2) if c["roas"] >= 25 else ("over", 1)
        out.append(Finding(
            kind=kind, entity="amazon_campaign:" + _norm(c["campaign"])[:90], severity="green", band=band, band_rank=rank,
            summary=f"{c['campaign']}: ROAS {c['roas']} on {rupees(c['spend'])}, {c['orders']} orders, {c['clicks']} clicks, 7d to {end}",
            what=what, why=why(base, unconfirmed(cfg, kind, "raise_pct")), do=do, decision=decision, line=line, remind=remind,
            steps=f"Amazon Ads console > Campaigns > {short(c['campaign'], 80)} > {do[0].lower() + do[1:]}.",
            metric="roas", value=c["roas"], direction="down_bad", extra={"sales": c["sales"]}, attach=att, tv={"roas": c["roas"]}))
    out.sort(key=lambda f: f.extra["sales"], reverse=True)
    return out


# ---- amazon_ads.spend_low_cover ----------------------------------------------------------------------------
def inventory_rows(sq):
    """Every active inventory-master row via the fast tools' read-only helper and row shape."""
    return [sq._row(r) for r in sq.q("supply", "SELECT * FROM inventory_master_latest WHERE is_active")]


def match_products(products: list[str], items: list[dict]) -> dict[str, list[dict]]:
    """Confident fuzzy join: a variant belongs to a campaign product when its name starts with all of the product's
    words (e.g. 'Controller Lite' -> 'Controller Lite Wired Gaming Controller'; a leading 'Acme' is ignored). A variant
    goes to the longest product that matches, so 'Keyboard H' beats 'Keyboard H'. Products under 4 letters or
    with no letters are skipped."""
    prods = [(p, _tokens(p)) for p in products]
    prods = [(p, t) for p, t in prods if len("".join(t)) >= 4 and any(re.search("[a-z]", x) for x in t)]
    out: dict[str, list[dict]] = {}
    for it in items:
        vt = _tokens(it["name"])
        if vt[:1] == ["acme"]:  # 'Mic K Black ...' is the 'Mic K' product
            vt = vt[1:]
        best = None
        for p, t in prods:
            if vt[: len(t)] == t and (best is None or len(t) > len(best[1])):
                best = (p, t)
        if best:
            out.setdefault(best[0], []).append(it)
    return out


def product_covers(kq, rows, items) -> dict[str, tuple]:
    """campaign product -> (cover days, units, drr, incoming, n variants) for confident matches."""
    prods = {kq._product(r.get("campaignName")) for r in rows} - {""}
    out = {}
    for p, its in match_products(sorted(prods), items).items():
        units = sum(i["total"] for i in its)
        drr = sum(i["drr_7d"] for i in its)
        if drr > 0:
            out[p] = (units / drr, units, drr, sum(i["incoming"] or 0 for i in its), len(its))
    return out


def low_cover(cfg, kq, rows, pc: dict) -> list[Finding]:
    from proactive_harness import learn as L
    kind = "amazon_ads.spend_low_cover"
    cover_line, min_spend = T(cfg, kind, "cover_days"), T(cfg, kind, "min_spend")
    cut, _ = L.size(cfg, L.owner(cfg, kind), "amazon_ads.bleeder", T(cfg, "amazon_ads.bleeder", "cut_pct"))
    spend: dict[str, float] = {}
    for r in rows:
        p = kq._product(r.get("campaignName"))
        if p:
            spend[p] = spend.get(p, 0) + float(r.get("spend", r.get("cost")) or 0)
    out = []
    for p, (cover, units, drr, inc, n) in pc.items():
        if spend.get(p, 0) < min_spend or cover > cover_line:
            continue
        band, rank = (("out", 4) if units <= 0 else ("0-7", 3) if cover <= 7 else ("7-14", 2) if cover <= 14 else ("14-30", 1))
        out.append(Finding(
            kind=kind, entity="product:" + _norm(p), severity="amber", band=band, band_rank=rank,
            summary=f"{p}: Amazon spend {rupees(spend[p])} in 7d, {units} units, DRR {drr:.1f}, cover {cover:.1f}d",
            what=f"I'd cut Amazon ads on {short(p, 36)}: {cover:.0f} days of stock left and {rupees(spend[p])} spent in 7 days.",
            why=why(f"{units:,} units at {drr:.0f} a day" + (f", {inc:,} incoming" if inc else ", nothing incoming")
                    + "; more ads only bring the stock-out forward", unconfirmed(cfg, kind, "min_spend")),
            do=f"Cut {short(p, 30)} bids {cut:g}% until stock lands",
            line=f"{short(p, 36)}: {cover:.0f} days of stock, {rupees(spend[p])} ad spend in 7 days. Cut bids {cut:g}% until stock lands.",
            deadline=True, remind=f"Amazon ads on {short(p, 36)}. Now {cover:.0f} days of stock left. Cut bids {cut:g}%?",
            esc=f"Amazon ads are still spending on {short(p, 36)} with {cover:.0f} days of stock left.",
            closed=f"Closed: {short(p, 36)} has stock again or its ads are cut.",
            steps=f"Amazon Ads console > campaigns for {short(p, 40)} > lower bids {cut:g}%.",
            metric="cover_days", value=round(cover, 1), direction="down_bad", extra={"spend": round(spend[p])},
            tv={"min_spend": spend[p]}))
    out.sort(key=lambda f: f.extra["spend"], reverse=True)
    return out


# ---- meta ---------------------------------------------------------------------------------------------------
def meta_zero_orders(cfg, lk, today=None) -> list[Finding]:
    kind = "meta.zero_order_spend"
    line = T(cfg, kind, "spend")
    today = today or date.today()
    cpa = lk.meta_account_cpa(7)
    out = []
    for r in lk.meta_zero_order_ads(7, line):
        sp = float(r.get("spend") or 0)
        clicks, imps = int(float(r.get("clicks") or 0)), int(float(r.get("impressions") or 0))
        ctr = clicks / imps * 100 if imps else 0
        first = r.get("live_since") or r.get("first_day")
        age = (today - date.fromisoformat(str(first)[:10])).days if first else 99
        young = age < 2  # under 48 hours: orders may still be attributing
        since = ("since it went live today" if age == 0 else "since it went live yesterday" if age == 1
                 else f"since {day(first)}" if age <= 7 else "in 7 days")
        exp = sp / cpa if cpa else None
        base = f"{clicks:,} clicks ({ctr:.1f}% of people who saw it clicked)" + (f"; at our usual {rupees(cpa)} per order it should have ~{exp:.0f} by now" if exp else "")
        if young:
            base += f" (went live {'today' if age == 0 else 'yesterday'}; orders may still be attributing)"
        hold = young and sp <= 2 * line  # never suggest pausing a <48h ad unless it's past 2x the line
        band, rank = ("10k+", 3) if sp >= 10000 else ("5-10k", 2) if sp >= 5000 else ("over", 1)
        title = "Open the ad in Ads Manager" if r.get("link") else short(r.get("ad"), 200)
        desc = "\n".join(x for x in (r.get("ad"), f"Instagram post: {r['instagram']}" if r.get("instagram") else "",
                                     f"{(r.get('creative_type') or 'ad').lower()}, {r.get('status') or '?'}") if x)
        out.append(Finding(
            kind=kind, entity="meta_ad:" + _norm(r.get("ad"))[:90], severity="amber", band=band, band_rank=rank,
            summary=f"Meta ad {r.get('ad')}: spend {rupees(sp)}, 0 orders, {clicks} clicks, {imps} impressions, from {first}",
            what=(f"Watching the new Meta ad {short(r.get('ad'), 46)}: {rupees(sp)} and 0 orders {since}." if hold
                  else f"I'd pause the Meta ad {short(r.get('ad'), 46)}: {rupees(sp)} and 0 orders {since}."),
            why=why(base, False),
            do=("Give it until tomorrow; I'll check it again then" if hold
                else "Pause it, or swap the creative if you want to keep the hook"),
            line=(f"New Meta ad {short(r.get('ad'), 46)}: {rupees(sp)}, 0 orders {since}. Check again tomorrow." if hold
                  else f"Meta ad {short(r.get('ad'), 46)}: {rupees(sp)}, 0 orders {since}. Pause it."),
            deadline=not hold,  # spend is running
            remind=f"Meta ad {short(r.get('ad'), 46)}. Now {rupees(sp)} with 0 orders. Pause it?",
            esc=f"the Meta ad {short(r.get('ad'), 46)} has spent {rupees(sp)} with 0 orders and is still running.",
            closed=f"Closed: the Meta ad {short(r.get('ad'), 46)} is paused or has orders.",
            decision="digest" if hold else "ping",
            steps="Meta Ads Manager > Ads > open the linked ad > pause.",
            metric="spend", value=sp, direction="up_bad", tv={"spend": sp},
            attach={"title": title, "link": r.get("link") or r.get("instagram"), "description": desc, "image_url": r.get("image_url")}))
    return out


def _band_roas(x: float) -> tuple[str, int]:
    edges = [(2, "<2"), (3, "2-3"), (4, "3-4"), (5, "4-5"), (6, "5-6")]
    for i, (hi, name) in enumerate(edges):
        if x < hi:
            return name, 6 - i
    return "6+", 0


def _sd(xs):
    med = statistics.median(xs)
    mad = statistics.median([abs(x - med) for x in xs])
    return med, max(1.4826 * mad, 0.05 * med)


def meta_roas(cfg, kq, state_dir=None, now=None, today=None) -> list[Finding] | None:
    """Yesterday's Meta ROAS against its 7- and 28-day bands (median +/- k x robust spread, k = the owner's line).
    Data is daily, so this runs once a day; None when already checked today (nothing emitted or resolved)."""
    kind = "meta.roas_drop"
    today = today or date.today()
    y = today - timedelta(days=1)
    st = load_state("meta.roas_drop.day", state_dir)
    if st.get("checked") == y.isoformat():
        return None
    series = {}
    for i in range(0, 29):
        d = y - timedelta(days=i)
        m = [r for r in kq.cmd_spend(d.isoformat()).get("meta_google", []) if r.get("platform") == "meta"]
        if m and float(m[0].get("spend") or 0) > 0:
            series[d] = (float(m[0]["roas"]), float(m[0]["spend"]))
    save_state("meta.roas_drop.day", {"checked": y.isoformat()}, state_dir)
    if y not in series:
        return []
    hist = [series[d][0] for d in sorted(series) if d < y]
    if len(hist) < 20:
        return []
    r, sp = series[y]
    cfg.store.reading("meta:account", "roas", r, now=now)
    k = T(cfg, kind, "band")
    m7, sd7 = _sd(hist[-7:])
    m28, sd28 = _sd(hist[-28:])
    lo_band, hi_band = min(m7 - k * sd7, m28 - k * sd28), max(m7 + k * sd7, m28 + k * sd28)
    if lo_band <= r <= hi_band:
        return []
    bad = r < lo_band
    band, rank = _band_roas(r)
    return [Finding(
        kind=kind, entity="meta:account", severity="amber" if bad else "green", band=band, band_rank=rank if bad else 0,
        summary=f"Meta ROAS {r} on {y} vs 7d median {m7:.2f}, 28d median {m28:.2f}; spend {rupees(sp)}",
        what=f"Meta ROAS {'fell' if bad else 'rose'} to {r:.1f}x on {day(y)}, {'under' if bad else 'above'} its usual {lo_band:.1f}-{hi_band:.1f}x.",
        why=why(f"7-day median {m7:.1f}x, 28-day median {m28:.1f}x, on {rupees(sp)} of spend that day", unconfirmed(cfg, kind, "band")),
        do="Find the ad set that fell most and cut its budget 20%" if bad else "Move budget toward the ad sets that drove it",
        remind=(f"Meta ROAS {r:.1f}x on {day(y)}, under its usual {lo_band:.1f}-{hi_band:.1f}x. Cut the weakest ad set 20%?" if bad
                else f"Meta ROAS {r:.1f}x on {day(y)}, above its usual range. Move budget to what drove it?"),
        line=(f"Meta ROAS {r:.1f}x on {day(y)}, under its usual {lo_band:.1f}-{hi_band:.1f}x. Cut the weakest ad set's budget 20%." if bad
              else f"Meta ROAS {r:.1f}x on {day(y)}, above its usual {lo_band:.1f}-{hi_band:.1f}x. Move budget to the ad sets that drove it."),
        decision="ping" if bad else "digest", metric="roas", value=r, direction="down_bad")]


# ---- run ------------------------------------------------------------------------------------------------------
def run(cfg, *, state_dir=None, now=None, dry=False) -> list[dict]:
    import marketing_q as kq  # fast\v2
    import supply_q as sq
    from . import lookups as lk

    agent, res = "marketing", []
    end, rows, missing = amazon_window(kq)
    if end is None:
        res += [skip(k, "no Amazon Ads report files") for k in ("amazon_ads.spend_cap", "amazon_ads.bleeder", "amazon_ads.winner", "amazon_ads.spend_low_cover")]
    else:
        note = {"report_end": end.isoformat(), "missing_days": missing}
        r = emit(cfg, agent, "amazon_ads.spend_cap", spend_cap(cfg, kq, lk, end, now), first_n=1, per_run_n=1, ping_n=1, state_dir=state_dir, now=now, dry=dry)
        res.append(dict(r, **note))
        if len(missing) > 2:
            res += [skip(k, f"7-day window has {len(missing)} missing report days") for k in ("amazon_ads.bleeder", "amazon_ads.winner", "amazon_ads.spend_low_cover")]
        else:
            try:
                pc = product_covers(kq, rows, inventory_rows(sq))
            except Exception as e:
                pc = {}
                res.append(skip("amazon_ads.spend_low_cover", f"inventory read failed: {str(e)[:120]}"))
            try:  # the live Amazon Ads client, for reading the bids a yes would change (read-only here)
                from proactive_harness import adapters as A
                amz = A.build({}, ads_env=None).get("amazon_ads")
            except Exception:
                amz = None
            res.append(emit(cfg, agent, "amazon_ads.bleeder", bleeders(cfg, kq, lk, end, rows, amz), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
            res.append(emit(cfg, agent, "amazon_ads.winner", winners(cfg, kq, lk, end, rows, {p: v[0] for p, v in pc.items()}), first_n=2, per_run_n=1, ping_n=1, state_dir=state_dir, now=now, dry=dry))
            if pc:
                res.append(emit(cfg, agent, "amazon_ads.spend_low_cover", low_cover(cfg, kq, rows, pc), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    try:
        res.append(emit(cfg, agent, "meta.zero_order_spend", meta_zero_orders(cfg, lk), first_n=3, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    except Exception as e:
        res.append(skip("meta.zero_order_spend", f"the ads DB DB read failed: {str(e)[:120]}"))
    try:
        mr = meta_roas(cfg, kq, state_dir, now)
        res.append(skip("meta.roas_drop", "already checked today") if mr is None
                   else emit(cfg, agent, "meta.roas_drop", mr, first_n=1, per_run_n=1, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    except Exception as e:
        res.append(skip("meta.roas_drop", f"the ads DB DB read failed: {str(e)[:120]}"))
    return res
