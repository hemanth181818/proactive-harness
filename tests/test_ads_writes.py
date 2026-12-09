"""Meta and Google Ads write adapters (2026-12-09), against fake HTTP only: no real write is ever made in tests.
Writes stay off in production (switch 'writes' off, every row via=steps) until Tara's first live test."""
import io
import json
import os
import sys
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import adapters as A  # noqa: E402
from proactive_harness import gateway as G  # noqa: E402
from test_learn import filled_cfg  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
NOON = datetime(2026, 12, 9, 12, 0, tzinfo=IST).astimezone(timezone.utc)
NIGHT = datetime(2026, 12, 9, 23, 45, tzinfo=IST).astimezone(timezone.utc)


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeMetaHTTP:
    def __init__(self):
        self.objs = {"AS1": {"name": "Prospecting Keyboards", "status": "ACTIVE", "effective_status": "ACTIVE", "account_id": "111",
                             "daily_budget": "1200000", "bid_strategy": "LOWEST_COST_WITHOUT_CAP"},
                     "AS2": {"name": "Retargeting", "status": "ACTIVE", "account_id": "111", "bid_strategy": "LOWEST_COST_WITH_BID_CAP",
                             "bid_amount": "25000"},
                     "AS9": {"name": "Other brand", "status": "ACTIVE", "account_id": "999", "daily_budget": "500000"},
                     "AD1": {"name": "UGC Video", "status": "ACTIVE", "account_id": "111"}}
        self.posts, self.drop_writes = [], False

    def __call__(self, req, timeout=None):
        u = urllib.parse.urlparse(req.full_url)
        assert u.path.startswith("/v25.0/"), u.path
        oid = u.path.split("/")[2]
        if req.get_method() == "POST":
            body = dict(urllib.parse.parse_qsl(req.data.decode()))
            self.posts.append(body)
            if "execution_options" not in body and not self.drop_writes:
                self.objs[oid].update({k: v for k, v in body.items()})
            return Resp(json.dumps({"success": True}).encode())
        return Resp(json.dumps(self.objs[oid]).encode())


class FakeGoogleHTTP:
    def __init__(self):
        self.camps = {"11": {"name": "PMax Keyboards", "status": "ENABLED", "bidding": "MAXIMIZE_CONVERSION_VALUE", "budget": "3000000000", "shared": False},
                      "12": {"name": "Search Shared", "status": "ENABLED", "bidding": "MANUAL_CPC", "budget": "1000000000", "shared": True}}
        self.groups = {"21": {"name": "Brand terms", "status": "ENABLED", "cpc": "8000000", "bidding": "MANUAL_CPC"},
                       "22": {"name": "Auto group", "status": "ENABLED", "cpc": "5000000", "bidding": "TARGET_ROAS"}}
        self.mutates = []

    def __call__(self, req, timeout=None):
        url = req.full_url
        if "oauth2" in url:
            return Resp(b'{"access_token": "a"}')
        assert "/v23/customers/1234567890/" in url, url
        body = json.loads(req.data)
        if url.endswith("googleAds:search"):
            q = body["query"]
            oid = q.rsplit("=", 1)[1].strip()
            if "FROM campaign" in q:
                c = self.camps[oid]
                r = {"campaign": {"name": c["name"], "status": c["status"], "biddingStrategyType": c["bidding"]},
                     "campaignBudget": {"resourceName": f"customers/1234567890/campaignBudgets/9{oid}", "amountMicros": c["budget"], "explicitlyShared": c["shared"]}}
            else:
                g = self.groups[oid]
                r = {"adGroup": {"name": g["name"], "status": g["status"], "cpcBidMicros": g["cpc"]}, "campaign": {"biddingStrategyType": g["bidding"]}}
            return Resp(json.dumps({"results": [r]}).encode())
        self.mutates.append(body)
        op = body["operations"][0]["update"]
        if not body.get("validateOnly"):
            rid = op["resourceName"].rsplit("/", 1)[1]
            if "campaigns/" in op["resourceName"]:
                self.camps[rid]["status"] = op["status"]
            elif "campaignBudgets/" in op["resourceName"]:
                self.camps[rid[1:]]["budget"] = op["amountMicros"]
            else:
                self.groups[rid].update({k2: op[k1] for k1, k2 in (("status", "status"), ("cpcBidMicros", "cpc")) if k1 in op})
        return Resp(json.dumps({"results": [{"resourceName": op["resourceName"]}]}).encode())


GENV = {"GOOGLE_ADS_DEVELOPER_TOKEN": "d", "GOOGLE_ADS_CLIENT_ID": "c", "GOOGLE_ADS_CLIENT_SECRET": "s", "GOOGLE_ADS_REFRESH_TOKEN": "r",
        "GOOGLE_ADS_LOGIN_CUSTOMER_ID": "999-000-1111", "GOOGLE_ADS_CUSTOMER_IDS": "123-456-7890"}


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = filled_cfg()
        self.s = self.cfg.store
        self.s.set_switch("writes", "on", "test")
        self.table = {k: {**v, "via": "local"} for k, v in self.cfg.actions.items() if k.startswith(("meta.", "google_ads."))}
        self.mh, self.gh = FakeMetaHTTP(), FakeGoogleHTTP()
        self.adapters = {"meta": A.Meta("t", ["act_111"], opener=self.mh), "google_ads": A.GoogleAds(GENV, opener=self.gh)}
        self.sam = self.cfg.team.people["Mina"]["discord_id"]

    def go(self, ref, action, who=None, now=NOON):
        row = G.check(self.s, self.cfg.team, self.table, ref=ref, action=action, approver_chat=who or self.sam, now=now)
        return G.execute(self.s, self.adapters, row, ref=ref, action=action, approver="Mina", approver_chat=who or self.sam)


class MetaWrites(Base):
    def test_budget_cut_runs_once_reads_back_and_undoes(self):
        a = {"type": "meta.adset.budget", "label": "Prospecting Keyboards daily budget", "params": {"id": "AS1", "from": 12000, "to": 10000}}
        self.assertEqual(G.preview(a), "Will set Prospecting Keyboards daily budget: ₹12,000 → ₹10,000.")
        r = self.go("K1", a)
        self.assertEqual((r["status"], r["line"]), ("done", "Done: Meta shows Prospecting Keyboards at ₹10,000/day."))
        self.assertEqual(self.mh.posts[-1], {"daily_budget": "1000000"})
        self.assertEqual(self.go("K1", a)["status"], "already")  # a double yes never writes twice
        self.assertEqual(len(self.mh.posts), 1)
        u = G.undo(self.s, self.adapters, self.table, ref="K1", approver="Mina")
        self.assertEqual(u["line"], "Undone: Meta shows Prospecting Keyboards at ₹12,000/day.")

    def test_pause_and_undo_restores_active(self):
        r = self.go("K2", {"type": "meta.ad.pause", "label": "UGC Video", "params": {"id": "AD1"}})
        self.assertEqual(r["line"], "Done: Meta shows UGC Video as paused.")
        self.assertEqual(G.undo(self.s, self.adapters, self.table, ref="K2", approver="Mina")["line"], "Undone: Meta shows UGC Video as active.")

    def test_bid_cap(self):
        r = self.go("K3", {"type": "meta.adset.bid_cap", "params": {"id": "AS2", "from": 250, "to": 200}})
        self.assertEqual(r["line"], "Done: Meta shows Retargeting with a ₹200.00 bid cap.")
        r = self.go("K4", {"type": "meta.adset.bid_cap", "params": {"id": "AS1", "from": 250, "to": 200}})
        self.assertEqual(r["status"], "failed")
        self.assertIn("no bid cap", r["line"])

    def test_limits_hours_approver_stock_and_kill_switch(self):
        cut50 = {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 6000}}
        with self.assertRaisesRegex(G.GatewayError, "over the 20% limit"):
            self.go("K5", cut50)
        with self.assertRaisesRegex(G.GatewayError, "only runs 07:00-23:30"):
            self.go("K6", {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 11000}}, now=NIGHT)
        leo = self.cfg.team.people["Leo"]["discord_id"]
        with self.assertRaisesRegex(G.GatewayError, "needs a go"):
            self.go("K7", {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 11000}}, who=leo)
        ravi = self.cfg.team.people["Ravi"]["discord_id"]  # Mina's manager approves too
        self.assertEqual(self.go("K8", {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 11000}}, who=ravi)["status"], "done")
        with self.assertRaisesRegex(G.GatewayError, "stock cover"):
            self.go("K9", {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 11000, "to": 12000}})  # raising blind
        with self.assertRaisesRegex(G.GatewayError, "under 30"):
            self.go("K10", {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 11000, "to": 12000, "doh": 21}})
        with self.assertRaisesRegex(G.GatewayError, "stock cover"):
            self.go("K11", {"type": "meta.ad.enable", "params": {"id": "AD1"}})  # switching back on is scaling too
        self.s.set_switch("writes", "off", "test")
        with self.assertRaisesRegex(G.GatewayError, "changes are switched off"):
            self.go("K12", {"type": "meta.ad.pause", "params": {"id": "AD1"}})
        self.assertEqual(len(self.mh.posts), 1)

    def test_not_acme_account_and_readback_failure(self):
        r = self.go("K13", {"type": "meta.adset.budget", "params": {"id": "AS9", "from": 5000, "to": 4500}})
        self.assertEqual(r["status"], "failed")
        self.assertIn("isn't in a ad account", r["line"])
        self.mh.drop_writes = True
        r = self.go("K14", {"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 11000}})
        self.assertEqual(r["status"], "not_landed")
        self.assertTrue(r["line"].startswith("Didn't land: Meta shows Prospecting Keyboards at ₹12,000/day."))

    def test_validate_only_changes_nothing(self):
        m = A.Meta("t", ["111"], opener=self.mh, validate_only=True)
        m.write({"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 11000}})
        self.assertEqual(self.mh.posts[-1]["execution_options"], '["validate_only"]')
        self.assertEqual(self.mh.objs["AS1"]["daily_budget"], "1200000")


class GoogleWrites(Base):
    def test_campaign_budget_and_undo(self):
        r = self.go("G1", {"type": "google_ads.campaign.budget", "params": {"id": "11", "from": 3000, "to": 2500}})
        self.assertEqual(r["line"], "Done: Google Ads shows PMax Keyboards at ₹2,500/day.")
        self.assertEqual(self.gh.mutates[-1]["operations"][0], {"update": {"resourceName": "customers/1234567890/campaignBudgets/911", "amountMicros": "2500000000"},
                                                                 "updateMask": "amount_micros"})
        self.assertEqual(G.undo(self.s, self.adapters, self.table, ref="G1", approver="Mina")["line"], "Undone: Google Ads shows PMax Keyboards at ₹3,000/day.")

    def test_pause_campaign_and_adgroup_cpc(self):
        self.assertEqual(self.go("G2", {"type": "google_ads.campaign.pause", "params": {"id": "11"}})["line"], "Done: Google Ads shows PMax Keyboards as paused.")
        self.assertEqual(self.go("G3", {"type": "google_ads.adgroup.cpc_bid", "params": {"id": "21", "from": 8, "to": 6.4}})["line"],
                         "Done: Google Ads shows Brand terms with a ₹6.40 max CPC.")

    def test_refusals(self):
        r = self.go("G4", {"type": "google_ads.campaign.budget", "params": {"id": "12", "from": 1000, "to": 900}})
        self.assertIn("shared budget", r["line"])
        r = self.go("G5", {"type": "google_ads.adgroup.cpc_bid", "params": {"id": "22", "from": 5, "to": 4}})
        self.assertIn("automated bidding", r["line"])
        r = self.go("G6", {"type": "google_ads.campaign.pause", "params": {"id": "11", "customer_id": "555-555-5555"}})
        self.assertIn("isn't a Google Ads account", r["line"])
        with self.assertRaisesRegex(G.GatewayError, "over the 40% limit"):
            self.go("G7", {"type": "google_ads.adgroup.cpc_bid", "params": {"id": "21", "from": 8, "to": 4}})
        self.assertEqual(self.gh.mutates, [])

    def test_validate_only(self):
        g = A.GoogleAds(GENV, opener=self.gh, validate_only=True)
        g.write({"type": "google_ads.campaign.pause", "params": {"id": "11"}})
        self.assertTrue(self.gh.mutates[-1]["validateOnly"])
        self.assertEqual(self.gh.camps["11"]["status"], "ENABLED")


class Production(unittest.TestCase):
    def test_off_until_tara_turns_it_on(self):
        cfg = filled_cfg()
        rows = {k: v for k, v in cfg.actions.items() if k.startswith(("meta.", "google_ads."))}
        self.assertTrue(rows and all(v["via"] == "steps" for v in rows.values()))
        self.assertEqual(cfg.store.switch("writes", "off"), "off")

    def test_build_reads_names_only(self):
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "ads.env")
        open(p, "w").write("META_ACCESS_TOKEN=x\nMETA_ACCOUNT_IDS=act_1\n" + "\n".join(f"{k}={v}" for k, v in GENV.items()))
        self.assertEqual(sorted(A.build({}, ads_env=p, amazon_secrets=None)), ["google_ads", "meta"])
        self.assertEqual(A.build({}, ads_env=os.path.join(os.path.dirname(p), "missing.env"), amazon_secrets=None), {})


if __name__ == "__main__":
    unittest.main()
