"""Read-only lookups that let a ping show the thing itself and size its own recommendation. All through the fast
tools' read-only query path (common.q: read-only DB users via the local proxies). No Meta/Amazon API calls.

  meta_zero_order_ads(days, min_spend)  per live ad (one ad id; same-name copies are separate and paused ones are
                                        left out): 7-day totals with 0 purchases, plus creative and links
  meta_account_cpa(days)                the D2C account's spend per order (for "it should have ~N orders by now")
  amazon_campaign(name)                 Amazon campaign id, daily budget and status from the the ads DB DB
  product_info(skus)                    product photo (Unicommerce image_url) and unit price, by canonical SKU
  decision_thresholds()                 the supply DB's live order model (target DOH, lead time, order-now line, weights)
"""
from __future__ import annotations

import json
import re


def _q(db, sql):
    from common import q
    return q(db, sql)


def _lit(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def meta_zero_order_ads(days: int = 7, min_spend: float = 2500) -> list[dict]:
    rows = _q("marketing", f"""
        SELECT a.id AS ad_row, a.name AS ad, ROUND(SUM(m.spend_minor)/100.0) AS spend, SUM(m.clicks) AS clicks,
               SUM(m.impressions) AS impressions, SUM(m.purchases) AS purchases,
               MIN(m.metric_date) AS first_day, MAX(m.metric_date) AS last_day,
               (SELECT MIN(m2.metric_date) FROM ad_daily_metrics m2 WHERE m2.ad_id = a.id) AS live_since
        FROM ad_daily_metrics m JOIN ads a ON m.ad_id = a.id
        WHERE m.metric_date >= CURRENT_DATE - {int(days)} AND a.platform IN ('meta', 'google') AND a.status = 'active'
        GROUP BY a.id, a.name HAVING SUM(m.purchases) = 0 AND SUM(m.spend_minor) > {int(min_spend * 100)}
        ORDER BY spend DESC LIMIT 10""")
    out = []
    for r in rows:
        cr = _q("marketing", f"""
            SELECT a.platform, a.external_ad_id, a.status, a.creative_type, a.thumbnail_url, a.creative::text AS creative,
                   ac.external_account_id
            FROM ads a LEFT JOIN ad_accounts ac ON ac.id = a.account_id
            WHERE a.id = {_lit(r['ad_row'])}""")
        c = cr[0] if cr else {}
        creative = {}
        try:
            creative = json.loads(c.get("creative") or "{}")
        except Exception:
            pass
        link = None
        if c.get("platform") == "meta" and c.get("external_account_id") and c.get("external_ad_id"):
            link = f"https://adsmanager.facebook.com/adsmanager/manage/ads?act={c['external_account_id']}&selected_ad_ids={c['external_ad_id']}"
        out.append(dict(r, platform=c.get("platform"), status=c.get("status"), creative_type=c.get("creative_type"),
                        image_url=creative.get("thumbnail_url") or c.get("thumbnail_url"),
                        instagram=creative.get("instagram_permalink_url"), link=link))
    return out


def meta_account_cpa(days: int = 7) -> float | None:
    r = _q("marketing", f"""SELECT SUM(spend_minor)/100.0 AS spend, SUM(purchases) AS orders FROM ad_daily_metrics
                         WHERE metric_date >= CURRENT_DATE - {int(days)} AND platform = 'meta'""")
    if not r or not r[0]["orders"]:
        return None
    return float(r[0]["spend"]) / float(r[0]["orders"])


def amazon_campaign(name: str) -> dict | None:
    r = _q("marketing", f"""SELECT external_campaign_id, daily_budget_minor, status FROM campaigns
                         WHERE platform = 'amazon' AND name = {_lit(name)} ORDER BY updated_at DESC LIMIT 1""")
    if not r:
        return None
    x = r[0]
    cid = x.get("external_campaign_id")
    return {"id": cid, "budget": float(x["daily_budget_minor"]) / 100 if x.get("daily_budget_minor") else None,
            "status": x.get("status"),
            "link": f"https://advertising.amazon.in/cm/sp/campaigns/{cid}/ad-groups" if cid else None}


def product_info(skus: list[str]) -> dict[str, dict]:
    skus = [s for s in skus if s and re.match(r"^[A-Za-z0-9_\-]+$", s)]
    if not skus:
        return {}
    rows = _q("supply", f"""SELECT canonical_sku, unit_price_inr, source_payload->>'image_url' AS image_url FROM products
                            WHERE canonical_sku IN ({','.join(_lit(s) for s in skus)})""")
    return {r["canonical_sku"]: {"price": float(r["unit_price_inr"]) if r.get("unit_price_inr") else None,
                                 "image_url": r.get("image_url") or None} for r in rows}


def decision_thresholds() -> dict:
    rows = _q("supply", "SELECT key, value_json FROM decision_thresholds WHERE is_active AND scope_type = 'global'")
    return {r["key"]: (r["value_json"] if isinstance(r["value_json"], dict) else json.loads(r["value_json"] or "{}")) for r in rows}
