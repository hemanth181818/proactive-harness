"""System adapters for the gateway. Each has read(action) -> dict, write(action) -> request id,
landed(action, after) -> bool, describe(action, after) -> str.

Built only when the 'writes' switch is on (cli.tick), and used only for actions.json rows with via=local; every row
is via=steps today, so nothing here runs until the owner turns a row on. Credentials are read by NAME from
the file named by harness.json "ads_env" (only this process reads it; agents never do) and never appear in a message, log or error.

Meta (Graph API, pinned META_API_VERSION, default v25.0; budgets and bids in paise):
  meta.ad.pause / meta.ad.enable / meta.adset.pause / meta.adset.enable   status PAUSED / ACTIVE ("resume" = enable)
  meta.adset.budget    the ad set's daily_budget (refused when the budget sits on the campaign)
  meta.adset.bid_cap   the ad set's bid_amount (refused when the ad set has no bid cap or cost cap)
Google Ads (REST, pinned GOOGLE_ADS_API_VERSION, default v23; money in micros):
  google_ads.campaign.pause / .enable, google_ads.adgroup.pause / .enable   status PAUSED / ENABLED
  google_ads.campaign.budget   the campaign's budget amount (refused for a shared budget: it would move other campaigns)
  google_ads.adgroup.cpc_bid   the ad group's max CPC (refused unless the campaign bids Manual CPC)
Amazon Ads (Sponsored Products v3, credentials from the JSON file named by harness.json "amazon_ads_secrets": client_id,
client_secret, refresh_token, profile_id, optional region_endpoint; money in the account currency):
  amazon_ads.keyword.bid / amazon_ads.target.bid           a keyword's / targeting clause's bid
  amazon_ads.campaign.bids                                 every enabled keyword and target bid in a campaign, by the same
                                                           % (params from/to = its top bid; min bid 1); undo puts each back
  amazon_ads.campaign.budget                               the campaign's daily budget
  amazon_ads.campaign.pause/.enable, .keyword.pause/.enable, .target.pause/.enable   state PAUSED / ENABLED
  amazon_ads.negative.add                                  a negative keyword (exact or phrase) on a campaign's ad group;
                                                           its undo archives it
Every write first checks the object belongs to an account/customer listed in ads.env, and refuses anything removed.
validate_only=True asks the platform to check the change without making it (Meta execution_options=validate_only,
Google validateOnly): the safe first live test.
Undo: the gateway writes the read-back "before" values again (status, budget or bid), then reads back.
"""
from __future__ import annotations

from . import compose as C

import json
import os
import urllib.error
import urllib.parse
import urllib.request

META_VERSION = os.environ.get("META_API_VERSION", "v25.0")
GOOGLE_VERSION = os.environ.get("GOOGLE_ADS_API_VERSION", "v23")
ADS_ENV = os.environ.get("PROACTIVE_HARNESS_ADS_ENV", "")


class AdapterError(RuntimeError):
    """A plain reason, safe to show the approver (never a token, URL or response body)."""


def _http(opener, req, what: str):
    try:
        with (opener or urllib.request.urlopen)(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        code = None
        try:
            j = json.loads(e.read())
            err = j.get("error") if isinstance(j, dict) else (j[0].get("error") if isinstance(j, list) and j else None)
            code = (err or {}).get("code") or (err or {}).get("status")
        except Exception:
            pass
        raise AdapterError(f"{what} refused it (HTTP {e.code}{f', {code}' if code else ''})") from None
    except urllib.error.URLError:
        raise AdapterError(f"{what} could not be reached") from None


def _status_target(t: str) -> str | None:
    if t.endswith(".pause"):
        return "PAUSED"
    if t.endswith((".enable", ".resume")):
        return "ENABLED"
    return None


# ---- Meta -----------------------------------------------------------------------------------------------------
class Meta:
    def __init__(self, token: str, accounts: list[str] | None = None, opener=None, validate_only: bool = False):
        self.token, self.opener, self.validate_only = token, opener, validate_only
        self.accounts = {str(a).strip().removeprefix("act_") for a in (accounts or []) if str(a).strip()}

    def _req(self, method: str, path: str, params: dict | None = None):
        params = dict(params or {})
        url = f"https://graph.facebook.com/{META_VERSION}/{path}"
        data = None
        if method == "GET":
            url += "?" + urllib.parse.urlencode(params)
        else:
            data = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": f"Bearer {self.token}"})
        return _http(self.opener, req, "Meta")

    def read(self, action: dict) -> dict:
        p = action["params"]
        level = "adset" if ".adset." in action["type"] else "ad"
        fields = "name,status,effective_status,account_id" + (",daily_budget,bid_amount,bid_strategy" if level == "adset" else "")
        got = self._req("GET", str(p["id"]), {"fields": fields})
        out = {"name": got.get("name"), "status": got.get("status"), "effective_status": got.get("effective_status"),
               "account_id": str(got.get("account_id") or "")}
        if got.get("daily_budget") is not None:
            out["daily_budget"] = int(got["daily_budget"]) / 100
        if got.get("bid_amount") is not None:
            out["bid_amount"] = int(got["bid_amount"]) / 100
        if got.get("bid_strategy"):
            out["bid_strategy"] = got["bid_strategy"]
        return out

    def write(self, action: dict) -> str:
        t, p = action["type"], action["params"]
        now = self.read(action)
        if self.accounts and now["account_id"] not in self.accounts:
            raise AdapterError("that ad isn't in a ad account listed for Proactive Harness")
        if now.get("status") in ("DELETED", "ARCHIVED"):
            raise AdapterError(f"it is {now['status'].lower()} on Meta")
        status = _status_target(t)
        if status:
            if action.get("restore"):
                status = action["restore"].get("status") or status
            body = {"status": "ACTIVE" if status == "ENABLED" else status}
        elif t == "meta.adset.budget":
            if now.get("daily_budget") is None:
                raise AdapterError("this ad set's budget is set on its campaign; change it there")
            body = {"daily_budget": str(int(round(float(p["to"]) * 100)))}
        elif t == "meta.adset.bid_cap":
            if now.get("bid_strategy") not in ("LOWEST_COST_WITH_BID_CAP", "COST_CAP"):
                raise AdapterError("this ad set has no bid cap or cost cap to change")
            body = {"bid_amount": str(int(round(float(p["to"]) * 100)))}
        else:
            raise AdapterError(f"{t} is not a Meta change Proactive Harness runs")
        if self.validate_only:
            body["execution_options"] = json.dumps(["validate_only"])
        res = self._req("POST", str(p["id"]), body)
        if res.get("success") is False:
            raise AdapterError("Meta did not accept the change")
        return str(res.get("id") or p["id"])

    def landed(self, action: dict, after: dict) -> bool:
        t, p = action["type"], action["params"]
        status = _status_target(t)
        if status:
            want = (action.get("restore") or {}).get("status") or ("ACTIVE" if status == "ENABLED" else status)
            return after.get("status") == want
        key = {"meta.adset.budget": "daily_budget", "meta.adset.bid_cap": "bid_amount"}.get(t)
        return key is not None and abs(float(after.get(key) or 0) - float(p["to"])) < 0.01 * max(1.0, float(p["to"]))

    def describe(self, action: dict, after: dict) -> str:
        name = after.get("name") or "the ad set"
        if action["type"] == "meta.adset.budget":
            return f"Meta shows {name} at {C.CUR}{float(after.get('daily_budget') or 0):,.0f}/day."
        if action["type"] == "meta.adset.bid_cap":
            return f"Meta shows {name} with a {C.CUR}{float(after.get('bid_amount') or 0):,.2f} bid cap."
        return f"Meta shows {name} as {'paused' if after.get('status') == 'PAUSED' else 'active'}."


# ---- Google Ads ---------------------------------------------------------------------------------------------------
class GoogleAds:
    def __init__(self, env: dict, opener=None, validate_only: bool = False):
        self.env, self.opener, self.validate_only = env, opener, validate_only
        self.customers = {c.strip().replace("-", "") for c in env.get("GOOGLE_ADS_CUSTOMER_IDS", "").split(",") if c.strip()}
        self._tok = None

    def _token(self) -> str:
        if not self._tok:
            body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self.env["GOOGLE_ADS_REFRESH_TOKEN"],
                                           "client_id": self.env["GOOGLE_ADS_CLIENT_ID"], "client_secret": self.env["GOOGLE_ADS_CLIENT_SECRET"]}).encode()
            req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            self._tok = _http(self.opener, req, "Google sign-in")["access_token"]
        return self._tok

    def _post(self, cid: str, path: str, body: dict):
        h = {"Authorization": f"Bearer {self._token()}", "developer-token": self.env["GOOGLE_ADS_DEVELOPER_TOKEN"], "Content-Type": "application/json"}
        if self.env.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID"):
            h["login-customer-id"] = self.env["GOOGLE_ADS_LOGIN_CUSTOMER_ID"].replace("-", "")
        req = urllib.request.Request(f"https://googleads.googleapis.com/{GOOGLE_VERSION}/customers/{cid}/{path}",
                                     data=json.dumps(body).encode(), method="POST", headers=h)
        return _http(self.opener, req, "Google Ads")

    def _cid(self, p: dict) -> str:
        cid = str(p.get("customer_id") or "").replace("-", "")
        if not cid and len(self.customers) == 1:
            cid = next(iter(self.customers))
        if not cid or (self.customers and cid not in self.customers):
            raise AdapterError("that account isn't a Google Ads account listed for Proactive Harness")
        return cid

    def read(self, action: dict) -> dict:
        t, p = action["type"], action["params"]
        cid, oid = self._cid(p), int(p["id"])
        if ".campaign." in t:
            q = ("SELECT campaign.name, campaign.status, campaign.bidding_strategy_type, campaign_budget.resource_name, "
                 f"campaign_budget.amount_micros, campaign_budget.explicitly_shared FROM campaign WHERE campaign.id = {oid}")
        else:
            q = ("SELECT ad_group.name, ad_group.status, ad_group.cpc_bid_micros, campaign.bidding_strategy_type "
                 f"FROM ad_group WHERE ad_group.id = {oid}")
        rows = self._post(cid, "googleAds:search", {"query": q}).get("results") or []
        if not rows:
            raise AdapterError("Google Ads has no such campaign or ad group in that account")
        r = rows[0]
        obj = r.get("campaign" if ".campaign." in t else "adGroup", {})
        out = {"name": obj.get("name"), "status": obj.get("status"), "bidding": (r.get("campaign") or {}).get("biddingStrategyType")}
        b = r.get("campaignBudget")
        if b:
            out.update(budget=float(b.get("amountMicros") or 0) / 1e6, budget_resource=b.get("resourceName"), shared=bool(b.get("explicitlyShared")))
        if ".adgroup." in t:
            out["cpc_bid"] = float(obj.get("cpcBidMicros") or 0) / 1e6
        return out

    def write(self, action: dict) -> str:
        t, p = action["type"], action["params"]
        cid, oid = self._cid(p), int(p["id"])
        now = self.read(action)
        if now.get("status") == "REMOVED":
            raise AdapterError("it is removed in Google Ads")
        status = _status_target(t)
        if status:
            if action.get("restore"):
                status = action["restore"].get("status") or status
            kind = "campaigns" if ".campaign." in t else "adGroups"
            op = {"update": {"resourceName": f"customers/{cid}/{kind}/{oid}", "status": status}, "updateMask": "status"}
            path = f"{kind}:mutate"
        elif t == "google_ads.campaign.budget":
            if now.get("shared"):
                raise AdapterError("this campaign uses a shared budget; changing it would move other campaigns too")
            op = {"update": {"resourceName": now["budget_resource"], "amountMicros": str(int(round(float(p["to"]) * 1e6)))}, "updateMask": "amount_micros"}
            path = "campaignBudgets:mutate"
        elif t == "google_ads.adgroup.cpc_bid":
            if now.get("bidding") != "MANUAL_CPC":
                raise AdapterError("this campaign uses automated bidding, so an ad group CPC bid has no effect")
            op = {"update": {"resourceName": f"customers/{cid}/adGroups/{oid}", "cpcBidMicros": str(int(round(float(p["to"]) * 1e6)))}, "updateMask": "cpc_bid_micros"}
            path = "adGroups:mutate"
        else:
            raise AdapterError(f"{t} is not a Google Ads change Proactive Harness runs")
        res = self._post(cid, path, {"operations": [op], "validateOnly": self.validate_only})
        got = (res.get("results") or [{}])[0].get("resourceName")
        return str(got or ("validated" if self.validate_only else ""))

    def landed(self, action: dict, after: dict) -> bool:
        t, p = action["type"], action["params"]
        status = _status_target(t)
        if status:
            return after.get("status") == ((action.get("restore") or {}).get("status") or status)
        key = {"google_ads.campaign.budget": "budget", "google_ads.adgroup.cpc_bid": "cpc_bid"}.get(t)
        return key is not None and abs(float(after.get(key) or 0) - float(p["to"])) < 0.01 * max(1.0, float(p["to"]))

    def describe(self, action: dict, after: dict) -> str:
        name = after.get("name") or "it"
        if action["type"] == "google_ads.campaign.budget":
            return f"Google Ads shows {name} at {C.CUR}{float(after.get('budget') or 0):,.0f}/day."
        if action["type"] == "google_ads.adgroup.cpc_bid":
            return f"Google Ads shows {name} with a {C.CUR}{float(after.get('cpc_bid') or 0):,.2f} max CPC."
        return f"Google Ads shows {name} as {'paused' if after.get('status') == 'PAUSED' else 'enabled'}."


# ---- Amazon Ads ---------------------------------------------------------------------------------------------------
AMAZON_SECRETS = os.environ.get("PROACTIVE_HARNESS_AMAZON_ADS_SECRETS", "")
_AMZ = {  # entity -> (path, content type, list key, id field, id filter)
    "campaign": ("/sp/campaigns", "application/vnd.spCampaign.v3+json", "campaigns", "campaignId", "campaignIdFilter"),
    "keyword": ("/sp/keywords", "application/vnd.spKeyword.v3+json", "keywords", "keywordId", "keywordIdFilter"),
    "target": ("/sp/targets", "application/vnd.spTargetingClause.v3+json", "targetingClauses", "targetId", "targetIdFilter"),
    "adgroup": ("/sp/adGroups", "application/vnd.spAdGroup.v3+json", "adGroups", "adGroupId", "adGroupIdFilter"),
    "negative": ("/sp/negativeKeywords", "application/vnd.spNegativeKeyword.v3+json", "negativeKeywords", "keywordId", "negativeKeywordIdFilter"),
}


class AmazonAds:
    """Profile and region come from the credential file; it is read by path and never echoed."""

    def __init__(self, creds: dict, opener=None):
        self.c, self.opener = creds, opener
        self.base = creds.get("region_endpoint", "https://advertising-api-eu.amazon.com")
        self._tok = None

    def _token(self) -> str:
        if not self._tok:
            body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self.c["refresh_token"],
                                           "client_id": self.c["client_id"], "client_secret": self.c["client_secret"]}).encode()
            req = urllib.request.Request("https://api.amazon.com/auth/o2/token", data=body, method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            self._tok = _http(self.opener, req, "Amazon sign-in")["access_token"]
        return self._tok

    def _call(self, entity: str, suffix: str, method: str, body: dict):
        path, ctype = _AMZ[entity][0], _AMZ[entity][1]
        h = {"Authorization": f"Bearer {self._token()}", "Amazon-Advertising-API-ClientId": self.c["client_id"],
             "Amazon-Advertising-API-Scope": str(self.c["profile_id"]), "Content-Type": ctype, "Accept": ctype}
        req = urllib.request.Request(f"{self.base}{path}{suffix}", data=json.dumps(body).encode(), method=method, headers=h)
        return _http(self.opener, req, "Amazon Ads")

    @staticmethod
    def _entity(t: str) -> str:
        return "negative" if t == "amazon_ads.negative.add" else t.split(".")[1]

    def _find_negative(self, p: dict) -> dict | None:
        j = self._call("negative", "/list", "POST", {"campaignIdFilter": {"include": [str(p["campaign_id"])]},
                                                     "adGroupIdFilter": {"include": [str(p["ad_group_id"])]},
                                                     "stateFilter": {"include": ["ENABLED"]}})
        want = (p["text"].strip().lower(), p.get("match", "NEGATIVE_EXACT"))
        return next((n for n in j.get("negativeKeywords", []) if (n.get("keywordText", "").strip().lower(), n.get("matchType")) == want), None)

    def _list_all(self, e: str, body: dict) -> list[dict]:
        key, out, nxt = _AMZ[e][2], [], None
        while True:
            j = self._call(e, "/list", "POST", {**body, "maxResults": 500, **({"nextToken": nxt} if nxt else {})})
            out += j.get(key) or []
            nxt = j.get("nextToken")
            if not nxt:
                return out

    def campaign_ids(self) -> dict[str, str]:
        """Enabled and paused SP campaigns: name -> id (read-only; the watcher uses it to name the action)."""
        return {c.get("name"): str(c.get("campaignId")) for c in self._list_all("campaign", {"stateFilter": {"include": ["ENABLED", "PAUSED"]}})}

    def bids(self, campaign_id: str) -> list[dict]:
        """Every bid that prices the campaign's clicks: [{entity, id, bid}]. A keyword or target with its own bid
        counts itself; one without (e.g. auto-campaign targets) uses its ad group's default bid, which counts instead."""
        out, groups = [], set()
        flt = {"campaignIdFilter": {"include": [str(campaign_id)]}, "stateFilter": {"include": ["ENABLED"]}}
        for e, idf in (("keyword", "keywordId"), ("target", "targetId")):
            for r in self._list_all(e, flt):
                if r.get("bid") is not None:
                    out.append({"entity": e, "id": str(r[idf]), "bid": float(r["bid"])})
                elif r.get("adGroupId"):
                    groups.add(str(r["adGroupId"]))
        if groups:
            for g in self._list_all("adgroup", flt):
                if str(g.get("adGroupId")) in groups and g.get("defaultBid") is not None:
                    out.append({"entity": "adgroup", "id": str(g["adGroupId"]), "bid": float(g["defaultBid"])})
        return out

    def read(self, action: dict) -> dict:
        t, p = action["type"], action["params"]
        e = self._entity(t)
        if t == "amazon_ads.campaign.bids":
            items = self.bids(p["id"])
            return {"name": p.get("name") or str(p["id"]), "items": items, "bid": max((i["bid"] for i in items), default=0.0)}
        if e == "negative":
            n = self._find_negative(p)
            return {"exists": bool(n), "negative_id": (n or {}).get("keywordId"), "name": p.get("name") or p["text"]}
        _path, _ct, key, idf, filt = _AMZ[e]
        j = self._call(e, "/list", "POST", {filt: {"include": [str(p["id"])]}})
        rows = j.get(key) or []
        if not rows:
            raise AdapterError(f"Amazon Ads has no such {e} in this profile")
        r = rows[0]
        out = {"name": p.get("name") or r.get("name") or r.get("keywordText") or str(p["id"]), "status": r.get("state")}
        if e == "campaign":
            out["budget"] = float((r.get("budget") or {}).get("budget") or 0)
        if "bid" in r:
            out["bid"] = float(r.get("bid") or 0)
        return out

    def write(self, action: dict) -> str:
        t, p = action["type"], action["params"]
        e = self._entity(t)
        restore = action.get("restore")
        if e == "negative":
            if restore is not None and not restore.get("exists"):  # undo: archive the negative we added
                n = self._find_negative(p)
                if not n:
                    return "gone"
                res = self._call("negative", "/delete", "POST", {"negativeKeywordIdFilter": {"include": [n["keywordId"]]}})
                self._check(res, "negativeKeywords")
                return str(n["keywordId"])
            if self._find_negative(p):
                return "already"
            res = self._call("negative", "", "POST", {"negativeKeywords": [{
                "campaignId": str(p["campaign_id"]), "adGroupId": str(p["ad_group_id"]), "keywordText": p["text"],
                "matchType": p.get("match", "NEGATIVE_EXACT"), "state": "ENABLED"}]})
            return self._check(res, "negativeKeywords")
        if t == "amazon_ads.campaign.bids":
            if restore is not None:  # undo: each bid back to what it was
                new = {i["id"]: (i["entity"], i["bid"]) for i in restore.get("items", [])}
            else:
                f, to = float(p["from"]), float(p["to"])
                items = self.read(action)["items"]
                if not items:
                    raise AdapterError("that campaign has no enabled keyword or target bids")
                new = {i["id"]: (i["entity"], max(1.0, round(i["bid"] * to / f, 2))) for i in items}
            for e2, key2, idf2 in (("keyword", "keywords", "keywordId"), ("target", "targetingClauses", "targetId"), ("adgroup", "adGroups", "adGroupId")):
                field = "defaultBid" if e2 == "adgroup" else "bid"
                batch = [{idf2: i, field: b} for i, (ent, b) in new.items() if ent == e2]
                for k in range(0, len(batch), 100):
                    self._check(self._call(e2, "", "PUT", {key2: batch[k:k + 100]}), key2)
            return f"{len(new)} bids"
        now = self.read(action)
        if now.get("status") == "ARCHIVED":
            raise AdapterError(f"that {e} is archived on Amazon")
        _path, _ct, key, idf, _f = _AMZ[e]
        item = {idf: str(p["id"])}
        status = _status_target(t)
        if status:
            item["state"] = (restore or {}).get("status") or status
        elif t == "amazon_ads.campaign.budget":
            item["budget"] = {"budget": round(float(p["to"]), 2), "budgetType": "DAILY"}
        elif t in ("amazon_ads.keyword.bid", "amazon_ads.target.bid"):
            item["bid"] = round(float(p["to"]), 2)
        else:
            raise AdapterError(f"{t} is not an Amazon Ads change Proactive Harness runs")
        return self._check(self._call(e, "", "PUT", {key: [item]}), key)

    @staticmethod
    def _check(res: dict, key: str) -> str:
        part = res.get(key) or {}
        if part.get("error"):
            errs = [x.get("errorType") or x.get("reason") for x in (part["error"][0].get("errors") or [])]
            raise AdapterError("Amazon refused it" + (f" ({', '.join(str(x) for x in errs if x)})" if errs else ""))
        ok = part.get("success") or [{}]
        return str(next(iter(v for k, v in ok[0].items() if k.endswith("Id")), "ok"))

    def landed(self, action: dict, after: dict) -> bool:
        t, p = action["type"], action["params"]
        if t == "amazon_ads.negative.add":
            want = not (action.get("restore") is not None and not action["restore"].get("exists"))
            return after.get("exists") == want
        status = _status_target(t)
        if status:
            return after.get("status") == ((action.get("restore") or {}).get("status") or status)
        if t == "amazon_ads.campaign.bids":
            if action.get("restore") is not None:
                want = {i["id"]: i["bid"] for i in action["restore"].get("items", [])}
            else:
                return abs(float(after.get("bid") or 0) - float(p["to"])) < 0.02 + 0.01 * float(p["to"])
            got = {i["id"]: i["bid"] for i in after.get("items", [])}
            return all(abs(got.get(i, -1) - b) < 0.01 for i, b in want.items())
        key = "budget" if t == "amazon_ads.campaign.budget" else "bid"
        return abs(float(after.get(key) or 0) - float(p["to"])) < 0.005 + 0.001 * float(p["to"])

    def describe(self, action: dict, after: dict) -> str:
        t, p, name = action["type"], action["params"], after.get("name") or "it"
        if t.endswith(".bid") or t == "amazon_ads.campaign.bids":
            return f"bids {C.CUR}{float(p['from']):,.2f} → {C.CUR}{float(after.get('bid') or 0):,.2f} on {name}."
        if t == "amazon_ads.campaign.budget":
            return f"daily budget {C.CUR}{float(p['from']):,.0f} → {C.CUR}{float(after.get('budget') or 0):,.0f} on {name}."
        if t == "amazon_ads.negative.add":
            return f"\"{p['text']}\" is {'a negative keyword' if after.get('exists') else 'no longer a negative keyword'} on {name}."
        return f"{name} is {'paused' if after.get('status') == 'PAUSED' else 'enabled'} on Amazon."


def read_env(path: str) -> dict:
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def build(secrets: dict, ads_env: str | None = ADS_ENV, amazon_secrets: str | None = AMAZON_SECRETS, validate_only: bool = False) -> dict:
    """The live adapters. Meta: META_ACCESS_TOKEN + META_ACCOUNT_IDS (older name PROACTIVE_HARNESS_OPS_META_WRITE_TOKEN also read).
    Google: the GOOGLE_ADS_* names. A platform with missing names gets no adapter (its rows fall back to steps)."""
    env = {**(read_env(ads_env) if ads_env else {}), **{k: v for k, v in secrets.items() if v}}
    out = {}
    tok = env.get("META_ACCESS_TOKEN") or env.get("PROACTIVE_HARNESS_OPS_META_WRITE_TOKEN")
    if tok:
        out["meta"] = Meta(tok, (env.get("META_ACCOUNT_IDS") or "").split(","), validate_only=validate_only)
    if all(env.get(k) for k in ("GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET",
                                "GOOGLE_ADS_REFRESH_TOKEN", "GOOGLE_ADS_CUSTOMER_IDS")):
        out["google_ads"] = GoogleAds(env, validate_only=validate_only)
    if amazon_secrets and os.path.exists(amazon_secrets):
        try:
            c = json.load(open(amazon_secrets, encoding="utf-8"))
            if not validate_only and all(c.get(k) for k in ("client_id", "client_secret", "refresh_token", "profile_id")):
                out["amazon_ads"] = AmazonAds(c)
        except (OSError, ValueError):
            pass
    return out
