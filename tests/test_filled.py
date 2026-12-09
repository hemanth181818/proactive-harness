"""The filled/ files load, and Acme's rules from Hermes's answers hold in the gateway."""
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
from proactive_harness import gateway as G  # noqa: E402
from proactive_harness.ops import Config  # noqa: E402

RAVI, ASHA, WES, LEO = "100000000000000003", "100000000000000004", "100000000000000009", "100000000000000007"


class Filled(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        for f in ("team.md", "actions.json"):
            shutil.copy(os.path.join(ROOT, "examples", "d2c-brand", f), d)
        cfg = json.load(open(os.path.join(ROOT, "examples", "d2c-brand", "harness.json"), encoding="utf-8"))
        cfg.update({"db": "ops.db", "team_md": "team.md", "actions": "actions.json"})
        cfg.pop("classifier", None)  # tests never call a real model
        json.dump(cfg, open(os.path.join(d, "proactive-harness.json"), "w"))
        self.cfg = Config(os.path.join(d, "proactive-harness.json"))
        self.cfg.store.set_switch("writes", "on", "test")
        for k in self.cfg.actions:
            if self.cfg.actions[k].get("via") == "steps":
                self.cfg.actions[k]["via"] = "local"

    def chk(self, who, t, p, label=""):
        from datetime import datetime, timezone
        return G.check(self.cfg.store, self.cfg.team, self.cfg.actions, ref="K1", action={"type": t, "label": label, "params": p},
                       approver_chat=who, now=datetime(2026, 12, 8, 7, 0, tzinfo=timezone.utc))

    def test_owners(self):
        t = self.cfg.team
        self.assertEqual(t.owner_of("amazon_ads.bleeder")[1]["name"], "Ravi")
        self.assertEqual(t.owner_of("supply.factory_po")[1]["name"], "Asha")
        self.assertEqual(t.owner_of("supply.wh_dispatch")[1]["name"], "Wes")
        self.assertEqual(t.owner_of("meta.zero_order_spend")[1]["name"], "Mina")
        self.assertEqual(t.owner_of("customs.boe_due")[1]["name"], "Hugo")
        self.assertEqual(t.owner_of("finance.recon_gap")[0], "finance")
        self.assertEqual(t.owner_of("dev.cloud_run_errors"), ("tech", t.people["Tara"]))
        self.assertEqual(t.owner_of("dev.creatorhub_scraper_failed")[1]["name"], "Ray")

    def test_scope_four_agents(self):
        self.assertEqual(sorted(self.cfg.agents), ["finance", "marketing", "supply", "tech"])
        self.assertNotIn("content.render.paid", self.cfg.actions)
        agents = {row["agent"] for row in self.cfg.team.kinds.values()}
        self.assertEqual(agents, {"marketing", "supply", "finance", "tech"})

    def test_tech_agent_ref_and_reply(self):
        from datetime import datetime, timezone
        from proactive_harness.replies import parse
        from proactive_harness.timeutil import Hours
        ref = self.cfg.store.add_event(self.cfg.team, seen_by="tech", kind="dev.cloud_run_errors", entity="run:creatorhub", severity="red", band="5-10%", summary="creatorhub 5xx 7%")["ref"]
        self.assertTrue(ref.startswith("D"))
        self.assertEqual(parse(f"go {ref}", now=datetime(2026, 12, 8, 7, tzinfo=timezone.utc), hours=Hours({})).kind, "go")

    def test_amazon_rules(self):
        self.chk(RAVI, "amazon_ads.keyword.bid", {"id": "kw", "asin": "B0OK", "from": 10, "to": 7, "clicks": 150})
        bad = [
            (RAVI, "amazon_ads.keyword.bid", {"id": "kw", "asin": "B0TEST0003", "from": 5, "to": 6, "clicks": 300, "roas": 20, "doh": 60}, ""),  # never-scale monitor
            (RAVI, "amazon_ads.campaign.budget", {"id": "c", "from": 3000, "to": 3300, "roas": 18, "doh": 25}, ""),  # under 30 DOH
            (RAVI, "amazon_ads.campaign.budget", {"id": "c", "from": 3000, "to": 2700}, "Old Model 1 SP auto"),  # EOL
            (LEO, "amazon_ads.keyword.bid", {"id": "kw", "from": 10, "to": 7, "clicks": 150}, ""),  # not an Amazon Ads approver
        ]
        for who, t, p, label in bad:
            with self.assertRaises(G.GatewayError, msg=f"{t} {p}"):
                self.chk(who, t, p, label)

    def test_never_and_named(self):
        for t in ("shopify.product.price", "finance.payment"):
            with self.assertRaises(G.GatewayError):
                self.chk(RAVI, t, {"id": "x", "amount": 1})
        self.chk(WES, "supply.transfer", {"id": "sku", "qty": 40, "left_after": 25})
        with self.assertRaises(G.GatewayError):
            self.chk(WES, "supply.transfer", {"id": "sku", "qty": 40, "left_after": 10})
        with self.assertRaises(G.GatewayError):
            self.chk(ASHA, "supply.transfer", {"id": "sku", "qty": 40, "left_after": 25})


if __name__ == "__main__":
    unittest.main()
