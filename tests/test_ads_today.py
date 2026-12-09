"""All-day Meta and Google Ads watches (2026-12-09), with fake HTTP only: no real API call is ever made in tests."""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import compose as C  # noqa: E402
from test_learn import filled_cfg  # noqa: E402
from watchers import ads_today as AT  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=IST).astimezone(timezone.utc)


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake(routes: dict, seen: list):
    def opener(req, timeout=None):
        seen.append(req.full_url)
        for key, body in routes.items():
            if key in req.full_url:
                return Resp(json.dumps(body).encode())
        raise AssertionError(f"unexpected call {req.full_url}")
    return opener


META_ENV = {"META_ACCESS_TOKEN": "t", "META_ACCOUNT_IDS": "act_111"}
GOOGLE_ENV = {k: "x" for k in AT.GOOGLE_NEED} | {"GOOGLE_ADS_CUSTOMER_IDS": "123-456-7890", "GOOGLE_ADS_LOGIN_CUSTOMER_ID": "999"}


class Waiting(unittest.TestCase):
    def test_one_waiting_item_per_platform_never_repeated(self):
        cfg, st = filled_cfg(), tempfile.mkdtemp()
        a = AT.run_meta(cfg, state_dir=st, now=NOW, env={})
        b = AT.run_meta(cfg, state_dir=st, now=NOW + timedelta(minutes=15), env={})
        self.assertEqual((len(a[0]["new"]), len(b[0]["new"])), (1, 0))
        ev = cfg.store.event(a[0]["new"][0])
        self.assertEqual((ev["owner"], ev["kind"]), ("Tara", "dev.ads_credentials"))
        g = AT.run_google(cfg, state_dir=st, now=NOW, env={"GOOGLE_ADS_DEVELOPER_TOKEN": "x"})
        self.assertEqual(len(g[0]["new"]), 1)  # Google's own item, once


class Meta(unittest.TestCase):
    def routes(self):
        return {
            "insights?level=adset": {"data": [
                {"adset_id": "A1", "adset_name": "Prospecting Keyboards", "spend": "950", "impressions": "40000",
                 "actions": [{"action_type": "omni_purchase", "value": "4"}], "action_values": [{"action_type": "omni_purchase", "value": "8550"}]},
                {"adset_id": "A2", "adset_name": "Retargeting", "spend": "29050", "impressions": "900000",
                 "actions": [{"action_type": "omni_purchase", "value": "30"}], "action_values": [{"action_type": "omni_purchase", "value": "120000"}]}]},
            "insights?level=ad": {"data": [
                {"ad_id": "X1", "ad_name": "UGC Video Controller U", "spend": "3100", "impressions": "50000"},
                {"ad_id": "X2", "ad_name": "Static Keyboard", "spend": "900", "impressions": "20000",
                 "actions": [{"action_type": "omni_purchase", "value": "2"}]}]},
            "/adsets?": {"data": [{"id": "A1", "daily_budget": "100000"}, {"id": "A2", "daily_budget": "5000000"}]},
        }

    def test_checks_from_insights_today(self):
        cfg, st, seen = filled_cfg(), tempfile.mkdtemp(), []
        res = AT.run_meta(cfg, state_dir=st, now=NOW, env=META_ENV, opener=fake(self.routes(), seen), usual=40000, acct_roas=4.7)
        self.assertTrue(all("graph.facebook.com/v21.0/" in u for u in seen))
        kinds = {r["kind"]: r for r in res}
        self.assertEqual(kinds["meta.spend_pace"]["spend_now"], 30000)
        self.assertEqual(len(kinds["meta.spend_pace"]["new"]), 1)     # on pace well over a usual ₹40,000 day
        self.assertEqual(len(kinds["meta.no_orders_today"]["new"]), 1)  # UGC Video: ₹3,100, 0 orders
        self.assertEqual(len(kinds["meta.capped_strong"]["new"]), 1)    # Prospecting: 95% of ₹1,000 at 9.0x
        for r in cfg.store.db.execute("SELECT * FROM events WHERE kind LIKE 'meta.%'"):
            self.assertEqual(r["owner"], "Mina")
            c = json.loads(r["numbers"])["compose"]
            C.render(owner_id="1", what=c["what"], why=c["why"], do=c["do"], ref="K101")
        self.assertEqual(cfg.team.manager_of(cfg.team.people["Mina"])["name"], "Ravi")


class Google(unittest.TestCase):
    def test_gaql_today(self):
        cfg, st, seen = filled_cfg(), tempfile.mkdtemp(), []
        routes = {"oauth2.googleapis.com/token": {"access_token": "a"},
                  "googleAds:searchStream": [{"results": [
                      {"campaign": {"id": "1", "name": "PMax Keyboards"}, "campaignBudget": {"amountMicros": "3000000000"},
                       "metrics": {"costMicros": "2800000000", "conversions": 0, "conversionsValue": 0, "impressions": "12000"}},
                      {"campaign": {"id": "2", "name": "Search Brand"}, "campaignBudget": {"amountMicros": "2000000000"},
                       "metrics": {"costMicros": "1900000000", "conversions": 6, "conversionsValue": 30000, "impressions": "5000"}}]}]}
        res = AT.run_google(cfg, state_dir=st, now=NOW, env=GOOGLE_ENV, opener=fake(routes, seen))
        self.assertTrue(any("customers/1234567890/googleAds:searchStream" in u for u in seen))
        kinds = {r["kind"]: r for r in res}
        self.assertEqual(kinds["google_ads.spend_pace"]["campaigns"], 2)
        self.assertEqual(len(kinds["google_ads.no_orders_today"]["new"]), 1)  # PMax: ₹2,800, 0 orders
        self.assertEqual(len(kinds["google_ads.capped_strong"]["new"]), 1)    # Search Brand: 95% at 15.8x vs 6.4x account


if __name__ == "__main__":
    unittest.main()


class Owners(unittest.TestCase):
    """Mina's manager is Ravi: looped in on unanswered D2C Meta/Google items, and he approves when she can't."""

    def test_manager_and_approvers(self):
        cfg = filled_cfg()
        sam = cfg.team.people["Mina"]
        self.assertEqual(sam["manager"], "Ravi")
        self.assertEqual(cfg.team.manager_of(sam)["name"], "Ravi")
        self.assertEqual(cfg.team.reports_of("Ravi"), ["Cara", "Mina", "Wes"])
        self.assertIsNone(cfg.team.manager_of(cfg.team.people["Owen"]))   # nobody above him
        for kind in ("meta.no_orders_today", "google_ads.spend_pace"):
            self.assertEqual(cfg.team.owner_of(kind)[1]["name"], "Mina")
        acts = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand", "actions.json"), encoding="utf-8"))
        rows = {k: v for k, v in acts.items() if k.startswith(("meta.", "google_ads."))}
        self.assertEqual(len(rows), 12)
        for k, v in rows.items():
            self.assertEqual((v["approvers"], v["escalate_to"], v["via"]), (["Mina", "Ravi"], "Owen", "steps"), k)
        self.assertEqual((rows["meta.adset.budget"]["max_change_pct"], rows["google_ads.adgroup.cpc_bid"]["max_change_pct"]), (20, 40))
        for who in ("Mina", "Ravi"):
            pid = cfg.team.people[who]["discord_id"]
            self.assertIsNotNone(cfg.team.may_approve(pid, "meta.adset.budget"))
            self.assertIsNotNone(cfg.team.may_approve(pid, "google_ads.campaign.budget"))
        self.assertIsNone(cfg.team.may_approve(cfg.team.people["Leo"]["discord_id"], "meta.adset.budget"))


class ActionOnPing(unittest.TestCase):
    def test_no_orders_ping_carries_the_pause_for_the_gateway(self):
        from watchers.judge import judge
        cfg, st = filled_cfg(), tempfile.mkdtemp()
        AT.run_meta(cfg, state_dir=st, now=NOW, env=META_ENV, opener=fake(Meta().routes(), []), usual=40000, acct_roas=4.7)
        judge(cfg, "marketing", now=NOW)
        r = cfg.store.db.execute("SELECT action FROM events WHERE kind='meta.no_orders_today'").fetchone()
        act = json.loads(r["action"])["action"]
        self.assertEqual(act, {"type": "meta.ad.pause", "label": "UGC Video Controller U", "params": {"id": "X1"}})
        self.assertEqual(json.loads(r["action"])["do"], "Pause it")
