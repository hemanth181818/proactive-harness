"""marketing: the Amazon Ads account, watched all day (replaces the 14/17/20/23 spend-cap watchdog).

The old watchdog read amazon_ads_report_<today>.json, which only exists the next morning, so in practice it re-read
yesterday's file. This watch reads TODAY's numbers, read-only, with the existing credentials (read at run time from
the secrets file, by path; never printed or logged):

  every check (owner's line, default 15 min, around the clock), one shared call for all checks:
    POST {region}/sp/campaigns/budget/usage   budget used % per campaign (Amazon's near-real-time pacing data; each
                                              row carries usageUpdatedTimestamp). spend today ~= budget x usage %.
  once an hour (cached):
    POST {region}/sp/campaigns/list           ids, names, daily budgets, state
    POST {region}/reporting/reports           today's Sponsored Products campaign report (orders, sales, spend);
    GET  {region}/reporting/reports/{id}      requested on one check, collected on a later one. Amazon's same-day
                                              report data lags (often a few hours), so it's used for orders and
                                              ROAS, not for the spend pace.
  429 = exponential back-off; a check that still can't read is skipped, never retried in a tight loop.
  Upgrade path (not set up): Amazon Marketing Stream (hourly traffic and conversion pushed to an SQS queue).

What it watches (kinds; owner Ravi via amazon_ads.*):
  amazon_ads.spend_today      account spend: on pace for over the cap (projected end of day, from this weekday's
                              usual curve), then crossed the cap, then urgent; one ping per level, only upward
  amazon_ads.no_orders_today  a campaign past the spend line today with 0 orders in today's report
  amazon_ads.capped_winner    a campaign at or above the strong-ROAS line (7 days) that has used 90%+ of its budget
                              before 18:00: it will stop serving and lose sales
  amazon_ads.spend_shift      account spend so far vs the same time on the last 4 same weekdays (needs 2+ weeks of
                              this watch's own readings first)
"""
from __future__ import annotations

import gzip
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from .base import Finding, T, emit, load_state, rupees, save_state, skip, why

INSTALL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # this example install (examples/d2c-brand)
SECRETS = os.path.join(INSTALL, "secrets", "amazon_ads_secrets.json")
IST = timezone(timedelta(hours=5, minutes=30))
ENTITY = "amazon_ads:intraday"
# Share of a day's Amazon spend by IST hour, used until this watch has its own history (night is quiet, the day
# carries most of it). Sums to 1.
DEFAULT_CURVE = [0.012] * 7 + [0.03, 0.045, 0.055, 0.06, 0.062, 0.062, 0.062, 0.062, 0.062, 0.062, 0.062, 0.062,
                               0.062, 0.06, 0.055, 0.047]
_S = sum(DEFAULT_CURVE)
DEFAULT_CURVE = [x / _S for x in DEFAULT_CURVE]
LEVELS = {"pace": 1, "crossed": 2, "urgent": 3}


# ---- pace projection (pure; tested) -----------------------------------------------------------------------------
def share_by(curve: list[float], hours: float) -> float:
    """Expected share of the day's spend done by `hours` (IST, 0-24), linear inside the hour."""
    h = max(0.0, min(24.0, hours))
    whole = int(h)
    done = sum(curve[:whole])
    return done + (curve[whole] * (h - whole) if whole < 24 else 0.0)


def history_share(samples: list[tuple[float, float]]) -> float | None:
    """samples: (spend by this time, that day's final spend) for past same weekdays. Median share, if 2+ days."""
    shares = [a / b for a, b in samples if b and b > 0]
    return statistics.median(shares) if len(shares) >= 2 else None


def project(spend_now: float, hours: float, hist: float | None = None, curve: list[float] = DEFAULT_CURVE) -> tuple[float, float, str]:
    """(projected end-of-day spend, share of the day done, basis). Basis is 'history' (this weekday's own curve)
    or 'default curve'."""
    share = hist if hist else share_by(curve, hours)
    basis = "history" if hist else "default curve"
    return (spend_now / share if share > 0 else spend_now), share, basis


def level(spend_now: float, projected: float, share: float, cap: float, red: float) -> str | None:
    """Spend level for the day: urgent > crossed > pace. A projection only counts once 20% of the day's spend is
    expected (or spend is already at 30% of the cap), so a quiet early morning can't trigger it."""
    if spend_now >= red:
        return "urgent"
    if spend_now >= cap:
        return "crossed"
    if projected > cap and (share >= 0.2 or spend_now >= 0.3 * cap):
        return "pace"
    return None


# ---- Amazon Ads API (read-only) -----------------------------------------------------------------------------
class Ads:
    def __init__(self, creds: dict, opener=None):
        self.c, self.opener = creds, opener or urllib.request.urlopen
        self.base = creds.get("region_endpoint", "https://advertising-api-eu.amazon.com")
        self._tok = None

    def _req(self, url, *, data=None, headers=None, method=None, timeout=30, tries=4):
        for i in range(tries):
            try:
                with self.opener(urllib.request.Request(url, data=data, headers=headers or {}, method=method), timeout=timeout) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code == 429 and i < tries - 1:
                    time.sleep(min(2 ** (i + 1), 20))
                    continue
                raise

    def token(self) -> str:
        if not self._tok:
            body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self.c["refresh_token"],
                                           "client_id": self.c["client_id"], "client_secret": self.c["client_secret"]}).encode()
            self._tok = json.loads(self._req("https://api.amazon.com/auth/o2/token", data=body, method="POST",
                                             headers={"Content-Type": "application/x-www-form-urlencoded"}))["access_token"]
        return self._tok

    def _h(self, ctype=None, accept=None) -> dict:
        h = {"Authorization": f"Bearer {self.token()}", "Amazon-Advertising-API-ClientId": self.c["client_id"],
             "Amazon-Advertising-API-Scope": str(self.c["profile_id"])}
        if ctype:
            h["Content-Type"] = ctype
        if accept:
            h["Accept"] = accept
        return h

    def campaigns(self) -> list[dict]:
        out, nxt = [], None
        while True:
            body = {"maxResults": 500, "stateFilter": {"include": ["ENABLED"]}}
            if nxt:
                body["nextToken"] = nxt
            j = json.loads(self._req(f"{self.base}/sp/campaigns/list", data=json.dumps(body).encode(), method="POST",
                                     headers=self._h("application/vnd.spCampaign.v3+json", "application/vnd.spCampaign.v3+json")))
            out += j.get("campaigns", [])
            nxt = j.get("nextToken")
            if not nxt:
                return out

    def budget_usage(self, ids: list[str]) -> list[dict]:
        rows = []
        for i in range(0, len(ids), 100):
            j = json.loads(self._req(f"{self.base}/sp/campaigns/budget/usage", data=json.dumps({"campaignIds": ids[i:i + 100]}).encode(),
                                     method="POST", headers=self._h("application/vnd.spcampaignbudgetusage.v1+json",
                                                                    "application/vnd.spcampaignbudgetusage.v1+json")))
            rows += j.get("success", [])
        return rows

    def request_report(self, day: str) -> str:
        body = {"name": f"intraday {day}", "startDate": day, "endDate": day,
                "configuration": {"adProduct": "SPONSORED_PRODUCTS", "groupBy": ["campaign"],
                                  "columns": ["campaignId", "campaignName", "cost", "sales7d", "purchases7d", "clicks"],
                                  "reportTypeId": "spCampaigns", "timeUnit": "SUMMARY", "format": "GZIP_JSON"}}
        try:
            return json.loads(self._req(f"{self.base}/reporting/reports", data=json.dumps(body).encode(), method="POST",
                                        headers=self._h("application/vnd.createasyncreportrequest.v3+json")))["reportId"]
        except urllib.error.HTTPError as e:
            detail = (e.read() or b"").decode("utf-8", "ignore")
            if e.code == 425 and "duplicate of" in detail:
                return detail.split("duplicate of", 1)[1].strip(" :\"}").split()[0].strip("\"}.")
            raise

    def report(self, report_id: str) -> list | None:
        st = json.loads(self._req(f"{self.base}/reporting/reports/{report_id}", headers=self._h()))
        if st.get("status") != "COMPLETED" or not st.get("url"):
            return None
        return json.loads(gzip.decompress(self._req(st["url"], timeout=60)))


# ---- the checks -------------------------------------------------------------------------------------------------
def _same_weekday_samples(cfg, kq, now_ist: datetime) -> list[tuple[float, float]]:
    """(spend by this time, final spend) on the last 4 same weekdays, from this watch's readings + the daily reports."""
    out = []
    for w in range(1, 5):
        d = now_ist.date() - timedelta(days=7 * w)
        at = (now_ist - timedelta(days=7 * w)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        day_start = datetime.combine(d, datetime.min.time(), IST).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        r = cfg.store.db.execute("SELECT value FROM metrics WHERE entity=? AND metric='spend' AND at<=? AND at>=? ORDER BY at DESC LIMIT 1",
                                 (ENTITY, at, day_start)).fetchone()
        rows = kq._amazon_day(d)
        if r and rows:
            out.append((float(r["value"]), float(kq._sum(rows)["spend"])))
    return out


def account_findings(cfg, spend: float, now_ist: datetime, samples, st: dict, updated: str) -> list[Finding]:
    cap, red = T(cfg, "amazon_ads.spend_cap", "cap"), T(cfg, "amazon_ads.spend_cap", "red")
    hours = now_ist.hour + now_ist.minute / 60
    hist = history_share(samples)
    proj, share, basis = project(spend, hours, hist)
    lv = level(spend, proj, share, cap, red)
    top = max(LEVELS.get(st.get("level_" + now_ist.date().isoformat(), ""), 0), LEVELS.get(lv, 0))
    if not top:
        return []
    lv = {v: k for k, v in LEVELS.items()}[top]  # never step down within the day
    hh = now_ist.strftime("%H:%M")
    if lv == "pace":
        what = f"Amazon Ads is on pace for about {rupees(proj)} today, over your {rupees(cap)} cap; {rupees(spend)} spent by {hh}."
        do = "Trim the budgets of the biggest spenders now so the day lands under the cap"
    elif lv == "crossed":
        what = f"Amazon Ads has spent {rupees(spend)} today by {hh}, past your {rupees(cap)} cap."
        do = "Cut the biggest spenders' budgets for the rest of today"
    else:
        what = f"Amazon Ads has spent {rupees(spend)} today by {hh}, past the {rupees(red)} urgent line."
        do = "Pause or cut the biggest spenders now"
    return [Finding(
        kind="amazon_ads.spend_today", entity=f"amazon_ads:today:{now_ist.date().isoformat()}",
        severity="red" if lv == "urgent" else "amber", band=lv, band_rank=top,
        summary=f"spend {spend:.0f} by {hh}, projected {proj:.0f} ({basis}, {share:.0%} of the day), level {lv}",
        what=what,
        why=why(f"Projected from {share:.0%} of a usual day's spend by now ({basis}); budget data as of {updated}",
                lv != "crossed" and __import__("proactive_harness.learn", fromlist=["x"]).unconfirmed(cfg, "amazon_ads.spend_cap", ["red", "check_every"])),
        do=do, line=f"Amazon Ads: {rupees(spend)} by {hh}, {'on pace for ' + rupees(proj) if lv == 'pace' else 'past the cap'}. {do}.",
        remind=f"Amazon spend {rupees(spend)} by {hh}, {lv if lv != 'pace' else 'on pace to pass'} the cap. Cut budgets?",
        metric="spend", value=spend, direction="up_bad", tv={"cap": spend},
        extra={"through_quiet": lv == "urgent", "level": lv})]


def no_orders_findings(cfg, report: list, kq) -> list[Finding]:
    from .marketing import cname
    line = T(cfg, "amazon_ads.no_orders_today", "spend")
    out = []
    for r in report or []:
        sp, orders = float(r.get("cost") or 0), int(float(r.get("purchases7d") or 0))
        if sp < line or orders > 0:
            continue
        n = cname(r.get("campaignName") or "?")
        out.append(Finding(
            kind="amazon_ads.no_orders_today", entity=f"amazon_campaign_today:{r.get('campaignId')}", severity="amber",
            band="no orders", band_rank=1, summary=f"{r.get('campaignName')}: {sp:.0f} today, 0 orders",
            what=f"The {n} has spent {rupees(sp)} today with 0 orders so far.",
            why=why(f"{int(float(r.get('clicks') or 0)):,} clicks today in Amazon's same-day report (it can lag a few hours)", False),
            do="Pause it for today or cut its bids 20%", line=f"{n}: {rupees(sp)} today, 0 orders. Pause it for today or cut bids 20%.",
            remind=f"{n.removesuffix(' campaign')}, {rupees(sp)} today, 0 orders. Pause it?",
            metric="spend", value=sp, direction="up_bad", extra={"spend": sp}, tv={"spend": sp}))
    out.sort(key=lambda f: -f.extra["spend"])
    return out


def capped_findings(cfg, usage: list, camps: dict, roas7: dict, now_ist: datetime) -> list[Finding]:
    from .marketing import cname
    line, pct = T(cfg, "amazon_ads.winner", "roas"), T(cfg, "amazon_ads.capped_winner", "usage_pct")
    if now_ist.hour >= 18:
        return []
    out = []
    for u in usage:
        cid = str(u.get("campaignId"))
        c = camps.get(cid) or {}
        name = c.get("name") or ""
        r7 = roas7.get(name)
        used = float(u.get("budgetUsagePercent") or 0)
        if r7 is None or r7 < line or used < pct:
            continue
        budget = float(u.get("budget") or (c.get("budget") or {}).get("budget") or 0)
        n = cname(name)
        out.append(Finding(
            kind="amazon_ads.capped_winner", entity=f"amazon_campaign_capped:{cid}", severity="amber", band="capped", band_rank=1,
            summary=f"{name}: ROAS7 {r7:.1f}, budget used {used:.0f}% of {budget:.0f} by {now_ist:%H:%M}",
            what=f"The {n} has used {used:.0f}% of its {rupees(budget)} budget by {now_ist:%H:%M} at {r7:.1f}x ROAS (7 days).",
            why=why("It stops serving when the budget runs out, so the evening's sales go to competitors", False),
            do=f"Raise its daily budget to {rupees(budget * 1.2)} for today",
            line=f"{n}: {used:.0f}% of its {rupees(budget)} budget used by {now_ist:%H:%M} at {r7:.1f}x ROAS. Raise it to {rupees(budget * 1.2)}.",
            remind=f"{n.removesuffix(' campaign')}, {used:.0f}% of its budget used at {r7:.1f}x ROAS. Raise it?",
            metric="usage", value=used, direction="up_bad", extra={"roas": r7}))
    out.sort(key=lambda f: -f.extra["roas"])
    return out


def shift_findings(cfg, spend: float, now_ist: datetime, samples) -> list[Finding]:
    usual = [a for a, _ in samples]
    if len(usual) < 2:
        return []
    med = statistics.median(usual)
    pct_line = T(cfg, "amazon_ads.spend_shift", "pct")
    if not med or abs(spend - med) < 2000 or abs(spend - med) / med * 100 < pct_line:
        return []
    up = spend > med
    pct = abs(spend - med) / med * 100
    return [Finding(
        kind="amazon_ads.spend_shift", entity=f"amazon_ads:shift:{now_ist.date().isoformat()}", severity="amber",
        band="up" if up else "down", band_rank=1, summary=f"spend {spend:.0f} vs usual {med:.0f} at {now_ist:%H:%M}",
        what=f"Amazon Ads spend is {rupees(spend)} by {now_ist:%H:%M}, {pct:.0f}% {'above' if up else 'below'} the usual {rupees(med)} at this time.",
        why=why(f"Median of the same time on the last {len(usual)} {now_ist:%A}s", False),
        do="Check which campaigns moved" + (" and trim the ones without orders" if up else " and whether any stopped serving"),
        line=f"Amazon Ads: {rupees(spend)} by {now_ist:%H:%M}, {pct:.0f}% {'above' if up else 'below'} usual. Check which campaigns moved.",
        metric="spend", value=spend, direction="up_bad")]


def run(cfg, *, state_dir=None, now=None, dry=False, opener=None) -> list[dict]:
    import marketing_q as kq
    from .marketing import amazon_window
    now = now or datetime.now(timezone.utc)
    ist = now.astimezone(IST)
    every = T(cfg, "amazon_ads.spend_cap", "check_every") or 15
    st = load_state("amazon_ads.intraday", state_dir)
    # watched around the clock; night readings feed the pace curves and history, and messages wait for people
    last = st.get("last_check")
    if last and not dry and (now - datetime.fromisoformat(last)).total_seconds() < every * 60 - 30:
        return [skip("amazon_ads.spend_today", f"next check in under {every:g} min")]
    if not os.path.exists(SECRETS):
        return [skip("amazon_ads.spend_today", "Amazon Ads credentials file not found")]
    with open(SECRETS, encoding="utf-8") as f:
        ads = Ads(json.load(f), opener=opener)
    res = []
    try:
        if not st.get("camps") or st.get("camps_at", "")[:13] != now.isoformat()[:13]:
            st["camps"] = {str(c["campaignId"]): {"name": c.get("name"), "budget": c.get("budget")} for c in ads.campaigns()}
            st["camps_at"] = now.isoformat()
        usage = ads.budget_usage(list(st["camps"]))
        rep = None
        if st.get("report_id") and st.get("report_day") == ist.date().isoformat():
            rep = ads.report(st["report_id"]) or st.get("report_rows")
        if not st.get("report_at") or st["report_at"][:13] != now.isoformat()[:13] or st.get("report_day") != ist.date().isoformat():
            st.update(report_id=ads.request_report(ist.date().isoformat()), report_day=ist.date().isoformat(), report_at=now.isoformat())
        if rep:
            st["report_rows"] = rep
    except Exception as e:  # never echo the response or headers
        return [skip("amazon_ads.spend_today", f"Amazon Ads API read failed: {type(e).__name__} {getattr(e, 'code', '')}".strip())]
    spend = sum(float(u.get("budget") or 0) * float(u.get("budgetUsagePercent") or 0) / 100 for u in usage)
    upd = max((u.get("usageUpdatedTimestamp") or "" for u in usage), default="")
    updated = upd[11:16] + " UTC" if len(upd) >= 16 else "unknown"
    if not dry:
        cfg.store.reading(ENTITY, "spend", spend, now=now)
    samples = _same_weekday_samples(cfg, kq, ist)
    acc = account_findings(cfg, spend, ist, samples, st, updated)
    if acc:
        st["level_" + ist.date().isoformat()] = acc[0].extra["level"]
    end, rows, _ = amazon_window(kq)
    roas7 = {c["campaign"]: c["roas"] for c in kq._by_campaign(rows)} if rows else {}
    st["last_check"] = now.isoformat()
    if not dry:
        save_state("amazon_ads.intraday", st, state_dir)
    info = {"spend_now": round(spend), "budget_data_as_of": updated, "campaigns": len(usage), "report_rows": len(st.get("report_rows") or [])}
    res.append(dict(emit(cfg, "marketing", "amazon_ads.spend_today", acc, first_n=1, per_run_n=1, ping_n=1, state_dir=state_dir, now=now, dry=dry), **info))
    res.append(emit(cfg, "marketing", "amazon_ads.no_orders_today", no_orders_findings(cfg, st.get("report_rows"), kq), first_n=2, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    res.append(emit(cfg, "marketing", "amazon_ads.capped_winner", capped_findings(cfg, usage, st["camps"], roas7, ist), first_n=2, per_run_n=2, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    res.append(emit(cfg, "marketing", "amazon_ads.spend_shift", shift_findings(cfg, spend, ist, samples), first_n=1, per_run_n=1, ping_n=1, state_dir=state_dir, now=now, dry=dry))
    return res
