"""marketing: Meta and Google Ads watched all day, straight from the platforms (read-only), like amazon_today.

Credentials by NAME from secrets\\ads.env (see SETUP-ADS.md); never printed or logged:
  Meta:   META_ACCESS_TOKEN, META_ACCOUNT_IDS (comma separated; act_ prefix optional); META_APP_ID/META_APP_SECRET
          only for the token check. (The earlier planned names META_SYSTEM_USER_TOKEN/META_AD_ACCOUNT_IDS also work.)
  Google: GOOGLE_ADS_DEVELOPER_TOKEN, GOOGLE_ADS_CLIENT_ID, GOOGLE_ADS_CLIENT_SECRET, GOOGLE_ADS_REFRESH_TOKEN,
          GOOGLE_ADS_LOGIN_CUSTOMER_ID, GOOGLE_ADS_CUSTOMER_IDS
Until the file has them, each platform raises ONE "waiting for credentials" item for Tara (dev.ads_credentials,
kept open, so it isn't repeated), and the daily Meta watchers keep reading the the ads DB DB.

Endpoints (read-only):
  Meta (Graph API, version pinned by "meta_api_version", default v21.0):
    GET /act_<id>/insights?level=adset&date_preset=today   spend, purchases, purchase value, CTR, CPM per ad set
    GET /act_<id>/insights?level=ad&date_preset=today      the same per ad (for ads with spend and no orders)
    GET /act_<id>/adsets?fields=id,name,daily_budget,effective_status   budgets (hourly)
    Meta's same-day insights update through the day with a short delay (typically well under an hour).
  Google (Ads API REST, version pinned by "google_ads_api_version", default v23):
    POST https://oauth2.googleapis.com/token                (refresh -> access token)
    POST /customers/<id>/googleAds:searchStream             GAQL, segments.date DURING TODAY, per campaign
    Google's same-day metrics lag a few hours for conversions; cost is close to real time.

Checks (owner Mina via meta.* / google_ads.*, her manager Ravi):
  <p>.spend_pace       today's spend on pace for 40%+ over (or under) the usual day (same weekday, last 4 weeks)
  <p>.no_orders_today  an ad (Meta) / campaign (Google) past the no-order line today with 0 orders
  <p>.capped_strong    ROAS 1.5x the account's 7-day ROAS or better, and 90%+ of its daily budget spent before 18:00
  <p>.intraday_shift   ROAS or CPM 50%+ off the same time on the last 4 same weekdays (needs 2+ weeks of readings)
"""
from __future__ import annotations

import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .amazon_today import DEFAULT_CURVE, history_share, project
from .base import Finding, T, emit, load_state, rupees, save_state, short, skip, why
from .marketing import cname

INSTALL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # this example install (examples/d2c-brand)
ADS_ENV = os.path.join(INSTALL, "secrets", "ads.env")
IST = timezone(timedelta(hours=5, minutes=30))
META_NEED = ("META_ACCESS_TOKEN", "META_ACCOUNT_IDS")
_ALIASES = {"META_SYSTEM_USER_TOKEN": "META_ACCESS_TOKEN", "META_AD_ACCOUNT_IDS": "META_ACCOUNT_IDS"}
GOOGLE_NEED = ("GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET", "GOOGLE_ADS_REFRESH_TOKEN",
               "GOOGLE_ADS_LOGIN_CUSTOMER_ID", "GOOGLE_ADS_CUSTOMER_IDS")


def read_env(path: str) -> dict:
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    for old, new in _ALIASES.items():
        if out.get(old) and not out.get(new):
            out[new] = out[old]
    return out


def _req(opener, url, *, data=None, headers=None, method=None, tries=4, timeout=30) -> bytes:
    for i in range(tries):
        try:
            with (opener or urllib.request.urlopen)(urllib.request.Request(url, data=data, headers=headers or {}, method=method), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and i < tries - 1:
                time.sleep(min(2 ** (i + 1), 20))
                continue
            raise


# ---- clients (read-only) --------------------------------------------------------------------------------------
class MetaReader:
    def __init__(self, env: dict, version: str = "v21.0", opener=None):
        self.tok, self.v, self.opener = env["META_ACCESS_TOKEN"], version, opener
        self.accounts = [a.strip().removeprefix("act_") for a in env["META_ACCOUNT_IDS"].split(",") if a.strip()]

    def _get(self, path: str, params: dict) -> list:
        url = f"https://graph.facebook.com/{self.v}/{path}?" + urllib.parse.urlencode(params)
        out = []
        while url:
            j = json.loads(_req(self.opener, url, headers={"Authorization": f"Bearer {self.tok}"}))
            out += j.get("data", [])
            url = (j.get("paging") or {}).get("next")
        return out

    def insights(self, level: str) -> list:
        f = f"{level}_id,{level}_name,spend,actions,action_values,ctr,cpm,impressions"
        return [r for a in self.accounts for r in self._get(f"act_{a}/insights", {"level": level, "date_preset": "today", "fields": f, "limit": 500})]

    def adsets(self) -> list:
        return [r for a in self.accounts for r in self._get(f"act_{a}/adsets", {"fields": "id,name,daily_budget,effective_status", "limit": 500})]


def meta_orders(r: dict) -> tuple[float, float]:
    """(purchases, purchase value) from Meta's actions arrays (omni_purchase, else pixel purchase)."""
    def pick(arr):
        d = {a.get("action_type"): float(a.get("value") or 0) for a in arr or []}
        return d.get("omni_purchase", d.get("purchase", d.get("offsite_conversion.fb_pixel_purchase", 0.0)))
    return pick(r.get("actions")), pick(r.get("action_values"))


class GoogleReader:
    def __init__(self, env: dict, version: str = "v21", opener=None):
        self.env, self.v, self.opener = env, version, opener
        self.customers = [c.strip().replace("-", "") for c in env["GOOGLE_ADS_CUSTOMER_IDS"].split(",") if c.strip()]
        self._tok = None

    def token(self) -> str:
        if not self._tok:
            body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self.env["GOOGLE_ADS_REFRESH_TOKEN"],
                                           "client_id": self.env["GOOGLE_ADS_CLIENT_ID"], "client_secret": self.env["GOOGLE_ADS_CLIENT_SECRET"]}).encode()
            self._tok = json.loads(_req(self.opener, "https://oauth2.googleapis.com/token", data=body, method="POST",
                                        headers={"Content-Type": "application/x-www-form-urlencoded"}))["access_token"]
        return self._tok

    def campaigns_today(self) -> list:
        q = ("SELECT campaign.id, campaign.name, campaign_budget.amount_micros, metrics.cost_micros, metrics.conversions, "
             "metrics.conversions_value, metrics.impressions, metrics.clicks FROM campaign "
             "WHERE segments.date DURING TODAY AND campaign.status = 'ENABLED'")
        out = []
        for c in self.customers:
            raw = _req(self.opener, f"https://googleads.googleapis.com/{self.v}/customers/{c}/googleAds:searchStream", method="POST",
                       data=json.dumps({"query": q}).encode(),
                       headers={"Authorization": f"Bearer {self.token()}", "developer-token": self.env["GOOGLE_ADS_DEVELOPER_TOKEN"],
                                "login-customer-id": self.env["GOOGLE_ADS_LOGIN_CUSTOMER_ID"].replace("-", ""), "Content-Type": "application/json"})
            for batch in json.loads(raw or b"[]"):
                for r in batch.get("results", []):
                    m, cp, b = r.get("metrics", {}), r.get("campaign", {}), r.get("campaignBudget", {})
                    out.append({"id": cp.get("id"), "customer_id": c, "name": cp.get("name"), "budget": float(b.get("amountMicros") or 0) / 1e6,
                                "spend": float(m.get("costMicros") or 0) / 1e6, "orders": float(m.get("conversions") or 0),
                                "value": float(m.get("conversionsValue") or 0), "impressions": float(m.get("impressions") or 0)})
        return out


# ---- shared checks ----------------------------------------------------------------------------------------------
def waiting_finding(platform: str, need) -> Finding:
    return Finding(kind="dev.ads_credentials", entity=f"creds:{platform}", severity="info", band="waiting", band_rank=1, decision="digest",
                   summary=f"{platform} all-day watch waiting for credentials ({', '.join(need)})",
                   what=f"The all-day {platform} watch is waiting for credentials in secrets\\ads.env (see SETUP-ADS.md, {len(need)} names).",
                   line=f"All-day {platform} watch: waiting for {len(need)} credential names in ads.env (SETUP-ADS.md).")


def pace_finding(cfg, p: str, label: str, spend: float, usual: float | None, now_ist: datetime, samples) -> list[Finding]:
    """Today's spend on pace for well over (or under) the usual day for this weekday."""
    kind = f"{p}.spend_pace"
    if not usual:
        return []
    pct_line = T(cfg, kind, "pct") or 40
    proj, share, basis = project(spend, now_ist.hour + now_ist.minute / 60, history_share(samples))
    if share < 0.2:
        return []
    off = (proj - usual) / usual * 100
    if abs(off) < pct_line:
        return []
    up = off > 0
    return [Finding(
        kind=kind, entity=f"{p}:pace:{now_ist.date().isoformat()}", severity="amber", band="over" if up else "under", band_rank=1,
        summary=f"{label} spend {spend:.0f} by {now_ist:%H:%M}, projected {proj:.0f} vs usual {usual:.0f} ({basis})",
        what=f"{label} is on pace for about {rupees(proj)} today, {abs(off):.0f}% {'over' if up else 'under'} a usual {now_ist:%A} of {rupees(usual)}.",
        why=why(f"{rupees(spend)} spent by {now_ist:%H:%M}; a usual day has spent {share:.0%} by this time", True),
        do="Check which ad sets are spending fastest and trim the weakest" if up else "Check whether ads stopped serving or budgets were cut",
        line=f"{label}: on pace for {rupees(proj)} today vs a usual {rupees(usual)}. " + ("Trim the fastest spenders." if up else "Check what stopped serving."),
        metric="spend", value=spend, direction="up_bad")]


def no_orders_findings(cfg, p: str, rows: list[dict], line: float, unit: str) -> list[Finding]:
    out = []
    for r in rows:
        if r["spend"] < line or r["orders"] > 0:
            continue
        n = cname(r["name"]) if unit == "campaign" else short(r["name"], 46)
        typ = "meta.ad.pause" if p == "meta" else "google_ads.campaign.pause"
        params = {"id": str(r["id"])} | ({"customer_id": r["customer_id"]} if r.get("customer_id") else {})
        out.append(Finding(
            kind=f"{p}.no_orders_today", entity=f"{p}_{unit}_today:{r['id']}", severity="amber", band="no orders", band_rank=1,
            summary=f"{r['name']}: {r['spend']:.0f} today, 0 orders",
            what=f"The {unit} {n} has spent {rupees(r['spend'])} today with 0 orders so far.",
            why=why(f"{int(r.get('impressions') or 0):,} impressions today; same-day conversions can lag", False),
            do="Pause it" if p == "meta" else "Pause it, then check its search terms", line=f"{n}: {rupees(r['spend'])} today, 0 orders. Pause it.",
            action={"type": typ, "label": n, "params": params},
            remind=f"{n}, {rupees(r['spend'])} today, 0 orders. Pause it?",
            metric="spend", value=r["spend"], direction="up_bad", extra={"spend": r["spend"]}, tv={"spend": r["spend"]}))
    out.sort(key=lambda f: -f.extra["spend"])
    return out


def capped_findings(cfg, p: str, rows: list[dict], acct_roas: float | None, now_ist: datetime, unit: str) -> list[Finding]:
    if now_ist.hour >= 18 or not acct_roas:
        return []
    strong = acct_roas * (T(cfg, f"{p}.capped_strong", "roas_x") or 1.5)
    used_line = T(cfg, f"{p}.capped_strong", "usage_pct") or 90
    out = []
    for r in rows:
        if not r.get("budget") or not r["spend"]:
            continue
        used = r["spend"] / r["budget"] * 100
        roas = r["value"] / r["spend"] if r["spend"] else 0
        if used < used_line or roas < strong:
            continue
        n = cname(r["name"]) if unit == "campaign" else short(r["name"], 46)
        out.append(Finding(
            kind=f"{p}.capped_strong", entity=f"{p}_capped:{r['id']}", severity="amber", band="capped", band_rank=1,
            summary=f"{r['name']}: ROAS {roas:.1f} today, {used:.0f}% of {r['budget']:.0f} by {now_ist:%H:%M}",
            what=f"The {unit} {n} has used {used:.0f}% of its {rupees(r['budget'])} budget by {now_ist:%H:%M} at {roas:.1f}x ROAS today.",
            why=why(f"The account runs at {acct_roas:.1f}x; it stops serving when the budget runs out", False),
            do=f"Raise its daily budget to {rupees(r['budget'] * 1.2)} for today",
            line=f"{n}: {used:.0f}% of its {rupees(r['budget'])} budget used by {now_ist:%H:%M} at {roas:.1f}x ROAS. Raise it to {rupees(r['budget'] * 1.2)}.",
            metric="usage", value=used, direction="up_bad", extra={"roas": roas}))
    out.sort(key=lambda f: -f.extra["roas"])
    return out


def shift_findings(cfg, p: str, label: str, now_ist: datetime, roas: float | None, cpm: float | None, hist: dict) -> list[Finding]:
    """hist: {"roas": [same time, last 4 same weekdays], "cpm": [...]} from this watch's own readings."""
    pct_line = T(cfg, f"{p}.intraday_shift", "pct") or 50
    out = []
    for metric, now_v, name, bad_up in (("roas", roas, "ROAS", False), ("cpm", cpm, "CPM", True)):
        usual = hist.get(metric) or []
        if now_v is None or len(usual) < 2:
            continue
        med = statistics.median(usual)
        if not med:
            continue
        off = (now_v - med) / med * 100
        if abs(off) < pct_line:
            continue
        bad = (off > 0) == bad_up
        out.append(Finding(
            kind=f"{p}.intraday_shift", entity=f"{p}:shift:{metric}:{now_ist.date().isoformat()}", severity="amber" if bad else "green",
            band="up" if off > 0 else "down", band_rank=1, decision="ping" if bad else "digest",
            summary=f"{label} {name} {now_v:.2f} vs usual {med:.2f} at {now_ist:%H:%M}",
            what=f"{label} {name} is {now_v:.1f} by {now_ist:%H:%M}, {abs(off):.0f}% {'above' if off > 0 else 'below'} the usual {med:.1f} at this time.",
            why=why(f"Median of the same time on the last {len(usual)} {now_ist:%A}s", False),
            do=("Check which ad sets moved and pause the worst" if bad else "See what's working and keep budget on it"),
            line=f"{label} {name} {now_v:.1f} by {now_ist:%H:%M} vs a usual {med:.1f}. " + ("Check what moved." if bad else "Keep budget on what's working."),
            metric=metric, value=now_v, direction="down_bad" if metric == "roas" else "up_bad"))
    return out


def _history(cfg, entity: str, metric: str, now_ist: datetime) -> list[float]:
    vals = []
    for w in range(1, 5):
        at = (now_ist - timedelta(days=7 * w)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        start = (now_ist - timedelta(days=7 * w, minutes=20)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        r = cfg.store.db.execute("SELECT value FROM metrics WHERE entity=? AND metric=? AND at<=? AND at>=? ORDER BY at DESC LIMIT 1",
                                 (entity, metric, at, start)).fetchone()
        if r:
            vals.append(float(r["value"]))
    return vals


def _due(cfg, st: dict, now, dry: bool) -> bool:
    every = T(cfg, "amazon_ads.spend_cap", "check_every") or 15
    last = st.get("last_check")
    return dry or not last or (now - datetime.fromisoformat(last)).total_seconds() >= every * 60 - 30


# ---- the two watches ----------------------------------------------------------------------------------------------
def run_meta(cfg, *, state_dir=None, now=None, dry=False, env=None, opener=None, usual=None, acct_roas=None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    ist = now.astimezone(IST)
    # watched around the clock; night readings feed the pace curves and history, and messages wait for people
    env = env if env is not None else read_env(ADS_ENV)
    missing = [k for k in META_NEED if not env.get(k)]
    if missing:
        return [dict(emit(cfg, "marketing", "dev.ads_credentials", [waiting_finding("Meta", missing)], first_n=1, per_run_n=1, ping_n=0,
                          state_dir=state_dir, now=now, dry=dry), note="waiting for credentials")]
    st = load_state("meta.intraday", state_dir)
    if not _due(cfg, st, now, dry):
        return [skip("meta.spend_pace", "next check not due")]
    try:
        m = MetaReader(env, cfg.raw.get("meta_api_version", "v21.0"), opener)
        sets, ads = m.insights("adset"), m.insights("ad")
        if not st.get("budgets") or st.get("budgets_at", "")[:13] != now.isoformat()[:13]:
            st["budgets"] = {a["id"]: float(a.get("daily_budget") or 0) / 100 for a in m.adsets()}
            st["budgets_at"] = now.isoformat()
    except Exception as e:  # never echo the response or headers
        return [skip("meta.spend_pace", f"Meta API read failed: {type(e).__name__} {getattr(e, 'code', '')}".strip())]
    rows = []
    for r in sets:
        o, v = meta_orders(r)
        rows.append({"id": r.get("adset_id"), "name": r.get("adset_name") or "", "spend": float(r.get("spend") or 0), "orders": o, "value": v,
                     "budget": st["budgets"].get(r.get("adset_id")), "impressions": float(r.get("impressions") or 0)})
    ad_rows = []
    for r in ads:
        o, v = meta_orders(r)
        ad_rows.append({"id": r.get("ad_id"), "name": r.get("ad_name") or "", "spend": float(r.get("spend") or 0), "orders": o, "value": v,
                        "impressions": float(r.get("impressions") or 0)})
    spend = sum(r["spend"] for r in rows)
    value = sum(r["value"] for r in rows)
    imps = sum(r["impressions"] for r in rows)
    roas = value / spend if spend else None
    cpm = spend / imps * 1000 if imps else None
    if not dry:
        for metric, v in (("spend", spend), ("roas", roas), ("cpm", cpm)):
            if v is not None:
                cfg.store.reading("meta:intraday", metric, v, now=now)
    if usual is None:
        usual = _usual_meta_day(ist)
    acct7 = acct_roas if acct_roas is not None else _acct_roas_meta()
    st["last_check"] = now.isoformat()
    if not dry:
        save_state("meta.intraday", st, state_dir)
    samples = [(a, usual) for a in _history(cfg, "meta:intraday", "spend", ist)] if usual else []
    k = dict(state_dir=state_dir, now=now, dry=dry)
    return [
        dict(emit(cfg, "marketing", "meta.spend_pace", pace_finding(cfg, "meta", "Meta", spend, usual, ist, samples), first_n=1, per_run_n=1, ping_n=1, **k),
             spend_now=round(spend), ad_sets=len(rows), ads=len(ad_rows)),
        emit(cfg, "marketing", "meta.no_orders_today", no_orders_findings(cfg, "meta", ad_rows, T(cfg, "meta.zero_order_spend", "spend"), "ad"), first_n=2, per_run_n=2, ping_n=1, **k),
        emit(cfg, "marketing", "meta.capped_strong", capped_findings(cfg, "meta", rows, acct7, ist, "ad set"), first_n=2, per_run_n=2, ping_n=1, **k),
        emit(cfg, "marketing", "meta.intraday_shift", shift_findings(cfg, "meta", "Meta", ist, roas, cpm,
             {"roas": _history(cfg, "meta:intraday", "roas", ist), "cpm": _history(cfg, "meta:intraday", "cpm", ist)}), first_n=1, per_run_n=1, ping_n=1, **k),
    ]


def run_google(cfg, *, state_dir=None, now=None, dry=False, env=None, opener=None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    ist = now.astimezone(IST)
    # watched around the clock; night readings feed the pace curves and history, and messages wait for people
    env = env if env is not None else read_env(ADS_ENV)
    missing = [k for k in GOOGLE_NEED if not env.get(k)]
    if missing:
        return [dict(emit(cfg, "marketing", "dev.ads_credentials", [waiting_finding("Google Ads", missing)], first_n=1, per_run_n=1, ping_n=0,
                          state_dir=state_dir, now=now, dry=dry), note="waiting for credentials")]
    st = load_state("google_ads.intraday", state_dir)
    if not _due(cfg, st, now, dry):
        return [skip("google_ads.spend_pace", "next check not due")]
    try:
        rows = GoogleReader(env, cfg.raw.get("google_ads_api_version", "v23"), opener).campaigns_today()
    except Exception as e:
        return [skip("google_ads.spend_pace", f"Google Ads API read failed: {type(e).__name__} {getattr(e, 'code', '')}".strip())]
    spend = sum(r["spend"] for r in rows)
    value = sum(r["value"] for r in rows)
    imps = sum(r["impressions"] for r in rows)
    roas = value / spend if spend else None
    cpm = spend / imps * 1000 if imps else None
    if not dry:
        for metric, v in (("spend", spend), ("roas", roas), ("cpm", cpm)):
            if v is not None:
                cfg.store.reading("google_ads:intraday", metric, v, now=now)
    st["last_check"] = now.isoformat()
    if not dry:
        save_state("google_ads.intraday", st, state_dir)
    hist_spend = _history(cfg, "google_ads:intraday", "spend", ist)
    usual = statistics.median(hist_spend) / max(0.01, project(1, ist.hour + ist.minute / 60)[1]) if len(hist_spend) >= 2 else None
    k = dict(state_dir=state_dir, now=now, dry=dry)
    return [
        dict(emit(cfg, "marketing", "google_ads.spend_pace", pace_finding(cfg, "google_ads", "Google Ads", spend, usual, ist, []), first_n=1, per_run_n=1, ping_n=1, **k),
             spend_now=round(spend), campaigns=len(rows)),
        emit(cfg, "marketing", "google_ads.no_orders_today", no_orders_findings(cfg, "google_ads", rows, T(cfg, "meta.zero_order_spend", "spend"), "campaign"), first_n=2, per_run_n=2, ping_n=1, **k),
        emit(cfg, "marketing", "google_ads.capped_strong", capped_findings(cfg, "google_ads", rows, roas, ist, "campaign"), first_n=2, per_run_n=2, ping_n=1, **k),
        emit(cfg, "marketing", "google_ads.intraday_shift", shift_findings(cfg, "google_ads", "Google Ads", ist, roas, cpm,
             {"roas": _history(cfg, "google_ads:intraday", "roas", ist), "cpm": _history(cfg, "google_ads:intraday", "cpm", ist)}), first_n=1, per_run_n=1, ping_n=1, **k),
    ]


def _usual_meta_day(ist: datetime) -> float | None:
    """The usual full day's Meta spend for this weekday: median of the last 4 same weekdays in the the ads DB DB."""
    try:
        from common import q
        days = ", ".join(f"'{(ist.date() - timedelta(days=7 * w)).isoformat()}'" for w in range(1, 5))
        rows = q("marketing", f"SELECT metric_date, SUM(spend_minor)/100.0 AS spend FROM ad_daily_metrics WHERE platform='meta' AND metric_date IN ({days}) GROUP BY 1")
        vals = [float(r["spend"]) for r in rows if r.get("spend")]
        return statistics.median(vals) if len(vals) >= 2 else None
    except Exception:
        return None


def _acct_roas_meta() -> float | None:
    try:
        from common import q
        r = q("marketing", "SELECT SUM(purchase_value_minor)::float / NULLIF(SUM(spend_minor), 0) AS roas FROM ad_daily_metrics WHERE platform='meta' AND metric_date >= CURRENT_DATE - 7")
        return float(r[0]["roas"]) if r and r[0].get("roas") else None
    except Exception:
        return None
