"""The Amazon Ads write gateway (2026-12-09), against a fake Amazon Ads API only: no real write is ever made.
Production stays off: switch 'writes' off and every amazon_ads.* row via=steps until Tara's first live test."""
import io
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import adapters as A  # noqa: E402
from proactive_harness import gateway as G  # noqa: E402
from proactive_harness.ops import dm_reply, post_tick, submit  # noqa: E402
from test_learn import RAVI, DMDiscord, filled_cfg  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
NOON = datetime(2026, 12, 9, 12, 0, tzinfo=IST).astimezone(timezone.utc)
NAME = "Monitor P catch-all campaign"


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeAmazon:
    def __init__(self):
        self.camps = {"C1": {"campaignId": "C1", "name": "SP/Monitor P/Catchall/Auto", "state": "ENABLED", "budget": {"budget": 1500.0, "budgetType": "DAILY"}}}
        self.kw = {"K1": {"keywordId": "K1", "campaignId": "C1", "keywordText": "portable monitor", "state": "ENABLED", "bid": 8.0}}
        self.tg = {"T1": {"targetId": "T1", "campaignId": "C1", "state": "ENABLED", "bid": 8.0},
                   "T2": {"targetId": "T2", "campaignId": "C1", "state": "ENABLED", "bid": 8.0}}
        self.groups = {"G9": {"adGroupId": "G9", "campaignId": "C2", "state": "ENABLED", "defaultBid": 5.0}}
        self.tg["T9"] = {"targetId": "T9", "campaignId": "C2", "adGroupId": "G9", "state": "ENABLED", "bid": None}
        self.camps["C2"] = {"campaignId": "C2", "name": "SP_Monitor P_Auto_CatchAll", "state": "ENABLED", "budget": {"budget": 900.0}}
        self.neg = {}
        self.puts, self.ignore_writes, self.calls = [], False, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append(url)
        if "auth/o2/token" in url:
            return Resp(b'{"access_token": "a"}')
        assert req.headers.get("Amazon-advertising-api-scope") == "P1"
        path = url.split(".com", 1)[1]
        body = json.loads(req.data or b"{}")
        m = req.get_method()
        stores = {"/sp/campaigns": (self.camps, "campaigns", "campaignId", "campaignIdFilter"),
                  "/sp/keywords": (self.kw, "keywords", "keywordId", "keywordIdFilter"),
                  "/sp/targets": (self.tg, "targetingClauses", "targetId", "targetIdFilter"),
                  "/sp/adGroups": (self.groups, "adGroups", "adGroupId", "adGroupIdFilter")}
        if path.endswith("/list") and path[:-5] in stores:
            st, key, idf, filt = stores[path[:-5]]
            rows = list(st.values())
            if filt in body:
                rows = [r for r in rows if r[idf] in body[filt]["include"]]
            if "campaignIdFilter" in body and key != "campaigns":
                rows = [r for r in rows if r["campaignId"] in body["campaignIdFilter"]["include"]]
            if "stateFilter" in body:
                rows = [r for r in rows if r["state"] in body["stateFilter"]["include"]]
            return Resp(json.dumps({key: rows}).encode())
        if m == "PUT" and path in stores:
            st, key, idf, _ = stores[path]
            self.puts.append((path, body[key]))
            for it in body[key]:
                if not self.ignore_writes:
                    st[it[idf]].update({k: v for k, v in it.items() if k != idf})
            return Resp(json.dumps({key: {"success": [{idf: it[idf], "index": i} for i, it in enumerate(body[key])], "error": []}}).encode())
        if path == "/sp/negativeKeywords/list":
            rows = [n for n in self.neg.values() if n["state"] == "ENABLED"]
            return Resp(json.dumps({"negativeKeywords": rows}).encode())
        if path == "/sp/negativeKeywords" and m == "POST":
            n = dict(body["negativeKeywords"][0], keywordId=f"N{len(self.neg) + 1}")
            self.neg[n["keywordId"]] = n
            self.puts.append((path, body))
            return Resp(json.dumps({"negativeKeywords": {"success": [{"negativeKeywordId": n["keywordId"]}], "error": []}}).encode())
        if path == "/sp/negativeKeywords/delete":
            for i in body["negativeKeywordIdFilter"]["include"]:
                self.neg[i]["state"] = "ARCHIVED"
            return Resp(json.dumps({"negativeKeywords": {"success": [{"negativeKeywordId": i} for i in body["negativeKeywordIdFilter"]["include"]], "error": []}}).encode())
        raise AssertionError(f"unexpected {m} {path}")


CREDS = {"client_id": "c", "client_secret": "s", "refresh_token": "r", "profile_id": "P1"}


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = filled_cfg()
        self.s = self.cfg.store
        self.s.set_switch("writes", "on", "test")
        self.table = {k: {**v, "via": "local"} for k, v in self.cfg.actions.items() if k.startswith("amazon_ads.")}
        self.fake = FakeAmazon()
        self.amz = A.AmazonAds(CREDS, opener=self.fake)
        self.ravi = self.cfg.team.people["Ravi"]["discord_id"]

    def go(self, ref, action, who=None, now=NOON):
        row = G.check(self.s, self.cfg.team, self.table, ref=ref, action=action, approver_chat=who or self.ravi, now=now)
        return G.execute(self.s, {"amazon_ads": self.amz}, row, ref=ref, action=action, approver="Ravi", approver_chat=who or self.ravi)

    def cut(self, **extra):
        return {"type": "amazon_ads.campaign.bids", "label": NAME,
                "params": {"id": "C1", "from": 8.0, "to": 6.4, "name": NAME, "clicks": 240, "roas": 1.1, "catch_all": True, **extra}}


class Writes(Base):
    def test_preview_done_and_undo_wording(self):
        a = self.cut()
        self.assertEqual(G.preview(a), f"Will cut bids on {NAME} from ₹8.00 to ₹6.40 (20%).")
        r = self.go("A1", a)
        self.assertEqual(r["line"], f"Done: bids ₹8.00 → ₹6.40 on {NAME}.")
        self.assertEqual({k: v["bid"] for k, v in {**self.fake.kw, **self.fake.tg}.items() if v["campaignId"] == "C1"}, {"K1": 6.4, "T1": 6.4, "T2": 6.4})
        u = G.undo(self.s, {"amazon_ads": self.amz}, self.table, ref="A1", approver="Ravi")
        self.assertEqual(u["line"], f"Undone: bids ₹6.40 → ₹8.00 on {NAME}.")
        self.assertEqual({k: v["bid"] for k, v in {**self.fake.kw, **self.fake.tg}.items() if v["campaignId"] == "C1"}, {"K1": 8.0, "T1": 8.0, "T2": 8.0})

    def test_double_yes_runs_once(self):
        self.go("A2", self.cut())
        n = len(self.fake.puts)
        self.assertEqual(self.go("A2", self.cut())["status"], "already")
        self.assertEqual(len(self.fake.puts), n)

    def test_limits(self):
        with self.assertRaisesRegex(G.GatewayError, "over the 40% limit"):
            self.go("A3", self.cut(to=4.0))
        with self.assertRaisesRegex(G.GatewayError, "over the 20% limit"):
            self.go("A4", {"type": "amazon_ads.campaign.budget", "params": {"id": "C1", "from": 1500, "to": 1000, "clicks": 300}})
        with self.assertRaisesRegex(G.GatewayError, "only runs 07:00-23:30"):
            self.go("A5", self.cut(), now=NOON + timedelta(hours=12))
        with self.assertRaisesRegex(G.GatewayError, "never raised"):
            self.go("A6", {"type": "amazon_ads.campaign.budget", "params": {"id": "C1", "from": 1500, "to": 1700, "roas": 20, "doh": 60, "monitor": True}})
        with self.assertRaisesRegex(G.GatewayError, "under 30"):
            self.go("A7", {"type": "amazon_ads.campaign.budget", "params": {"id": "C1", "from": 1500, "to": 1700, "roas": 20, "doh": 12}})
        with self.assertRaisesRegex(G.GatewayError, "catch-all CPC is capped"):
            self.go("A8", self.cut(**{"from": 2.0, "to": 2.5, "roas": 20, "doh": 60}))
        with self.assertRaisesRegex(G.GatewayError, "end of life"):
            self.go("A9", self.cut(eol=True, name="Mouse H catch-all campaign"))
        self.assertEqual(self.fake.puts, [])

    def test_wrong_approver_and_kill_switch(self):
        sam = self.cfg.team.people["Mina"]["discord_id"]
        with self.assertRaisesRegex(G.GatewayError, "needs a go"):
            self.go("A10", self.cut(), who=sam)
        owen = self.cfg.team.people["Owen"]["discord_id"]
        self.assertEqual(self.go("A11", self.cut(), who=owen)["status"], "done")  # Owen is the other approver
        self.s.set_switch("system:amazon_ads", "off", "test")
        with self.assertRaisesRegex(G.GatewayError, "switched off"):
            self.go("A12", self.cut(**{"from": 6.4, "to": 5.2}))

    def test_read_back_failure_is_reported(self):
        self.fake.ignore_writes = True
        r = self.go("A13", self.cut())
        self.assertEqual(r["status"], "not_landed")
        self.assertTrue(r["line"].startswith(f"Didn't land: bids ₹8.00 → ₹8.00 on {NAME}."))

    def test_pause_budget_negative_and_their_undo(self):
        self.assertEqual(self.go("A14", {"type": "amazon_ads.campaign.pause", "params": {"id": "C1", "name": NAME, "clicks": 300}})["line"],
                         f"Done: {NAME} is paused on Amazon.")
        self.assertEqual(G.undo(self.s, {"amazon_ads": self.amz}, self.table, ref="A14", approver="Ravi")["line"], f"Undone: {NAME} is enabled on Amazon.")
        self.assertEqual(self.go("A15", {"type": "amazon_ads.campaign.budget", "params": {"id": "C1", "from": 1500, "to": 1200, "name": NAME}})["line"],
                         f"Done: daily budget ₹1,500 → ₹1,200 on {NAME}.")
        neg = {"type": "amazon_ads.negative.add", "params": {"campaign_id": "C1", "ad_group_id": "G1", "text": "monitor stand", "name": NAME, "clicks": 150}}
        self.assertEqual(self.go("A16", neg)["line"], f'Done: "monitor stand" is a negative keyword on {NAME}.')
        self.assertEqual(G.undo(self.s, {"amazon_ads": self.amz}, self.table, ref="A16", approver="Ravi")["line"],
                         f'Undone: "monitor stand" is no longer a negative keyword on {NAME}.')


class AutoCampaign(Base):
    def test_auto_targets_without_bids_change_the_ad_group_default_bid(self):
        self.assertEqual(self.amz.bids("C2"), [{"entity": "adgroup", "id": "G9", "bid": 5.0}])
        a = {"type": "amazon_ads.campaign.bids", "params": {"id": "C2", "from": 5.0, "to": 4.0, "name": "Auto", "clicks": 300, "roas": 1.0}}
        self.assertEqual(self.go("B1", a)["status"], "done")
        self.assertEqual(self.fake.groups["G9"]["defaultBid"], 4.0)
        G.undo(self.s, {"amazon_ads": self.amz}, self.table, ref="B1", approver="Ravi")
        self.assertEqual(self.fake.groups["G9"]["defaultBid"], 5.0)


class PingFlow(Base):
    def test_ping_do_line_then_yes_runs_it_once_with_the_undo_hint(self):
        from watchers.marketing import bleeders

        class KQ:
            @staticmethod
            def _sum(rows):
                return {"roas": 4.2}

            @staticmethod
            def _by_campaign(rows):
                return [{"campaign": "SP/Monitor P/Catchall/Auto", "spend": 4200.0, "orders": 2, "roas": 1.1, "clicks": 240}]

        class LK:
            pass
        import watchers.marketing as WK
        orig = WK._campaign_attach
        WK._campaign_attach = lambda lk, name: (None, None)
        self.addCleanup(setattr, WK, "_campaign_attach", orig)
        f = bleeders(self.cfg, KQ, LK, datetime(2026, 12, 8).date(), [], self.amz)[0]
        self.assertEqual(f.do, "Cut its bids 20% (₹8.00 → ₹6.40)")
        self.assertEqual(f.action["params"]["id"], "C1")
        self.s.db.execute("UPDATE switches SET value='on' WHERE name='writes'")
        ref = self.s.add_event(self.cfg.team, seen_by="marketing", kind=f.kind, entity=f.entity, severity="amber", band=f.band, summary=f.summary,
                               metric="roas", value=1.1, direction="down_bad", now=NOON)["ref"]
        self.cfg.actions["amazon_ads.campaign.bids"]["via"] = "local"
        self.assertTrue(submit(self.cfg, ref=ref, decision="ping", what=f.what, why=f.why, do=f.do, action=f.action, now=NOON)["ok"])
        d = DMDiscord()
        post_tick(self.cfg, "marketing", d, NOON)
        ping = [t for ch, t, *_ in d.sent if ch == "DM" + RAVI][-1]
        self.assertTrue(ping.endswith("\nCut its bids 20% (₹8.00 → ₹6.40)."), ping)  # clean: no "Do:" label
        d.say("DM" + RAVI, RAVI, "haan kar do")
        out = dm_reply(self.cfg, "marketing", "Ravi", d, {"amazon_ads": self.amz}, NOON + timedelta(minutes=2))["say"]
        self.assertEqual(out, f"Done: bids ₹8.00 → ₹6.40 on {NAME}. Reply undo to revert.")


class Production(unittest.TestCase):
    def test_off(self):
        cfg = filled_cfg()
        rows = {k: v for k, v in cfg.actions.items() if k.startswith("amazon_ads.")}
        self.assertTrue(all(v["via"] == "steps" for v in rows.values()))
        self.assertTrue(all(v["approvers"] == ["Ravi", "Owen"] for v in rows.values()))
        self.assertEqual(cfg.store.switch("writes", "off"), "off")


if __name__ == "__main__":
    unittest.main()
