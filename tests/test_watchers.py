"""Watcher plumbing: first-run baseline, dedupe, band changes, resolve, the deterministic judge, the finance parse
and the campaign-to-inventory fuzzy join. Offline; no fast tools or DB needed."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))

from proactive_harness import compose as C  # noqa: E402
from test_core import at  # noqa: E402
from test_shadow import make_cfg  # noqa: E402
from watchers.base import Finding, emit  # noqa: E402
from watchers.finance import ParseError, parse_platforms, recon_gap  # noqa: E402
from watchers.judge import judge  # noqa: E402
from watchers.marketing import match_products  # noqa: E402


def F(ent, band="1-2", rank=1, sev="amber", spend=1000, decision="ping"):
    return Finding(kind="meta.zero_order_spend", entity=ent, severity=sev, band=band, band_rank=rank,
                   summary=f"{ent} spend {spend}", what=f"Meta ad {ent} spent ₹{spend:,} in 7 days with 0 orders.",
                   why="D2C only; the line is ₹2,500 with no orders.", do="Pause the ad", decision=decision,
                   metric="spend", value=float(spend), direction="up_bad")


class Watchers(unittest.TestCase):
    def setUp(self):
        self.cfg, _ = make_cfg()
        self.state = tempfile.mkdtemp()

    def run_(self, fs, n, **kw):
        kw = {"first_n": 2, "per_run_n": 1, "ping_n": 1, **kw}
        return emit(self.cfg, "marketing", "meta.zero_order_spend", fs, state_dir=self.state, now=n, **kw)

    def test_first_run_baseline_then_only_new_or_worse(self):
        n = at(7, 11)
        fs = [F("a", spend=9000), F("b", spend=8000), F("c", spend=7000)]
        r = self.run_(fs, n)
        self.assertEqual((len(r["new"]), r["baseline"]), (2, 1))  # top 2 become events, c is baselined
        r = self.run_(fs, n + timedelta(hours=1))
        self.assertEqual((r["new"], r["same"]), ([], 2))  # re-run: nothing new, no re-ping
        r = self.run_(fs + [F("d", spend=6000)], n + timedelta(hours=2))
        self.assertEqual(len(r["new"]), 1)  # a new one is news
        worse = [F("a", spend=9000), F("b", spend=8000), F("c", band="5-10k", rank=2, spend=7000), F("d", spend=6000)]
        r = self.run_(worse, n + timedelta(hours=3))
        self.assertEqual(len(r["new"]), 1)  # c's band got worse: now an event

    def test_band_change_on_told_event_goes_back_to_judge_and_clear_resolves(self):
        n = at(7, 11)
        r = self.run_([F("a")], n)
        ref = r["new"][0]
        self.assertEqual(judge(self.cfg, "marketing", n)["ping"], 1)
        from proactive_harness.chat.base import ShadowGuard
        from proactive_harness.ops import post_tick
        from test_shadow import RecordingDiscord
        from test_core import H_ID
        post_tick(self.cfg, "marketing", ShadowGuard(RecordingDiscord(), H_ID), n)
        self.assertEqual(self.cfg.store.event(ref)["status"], "posted")
        r = self.run_([F("a", band="5-10k", rank=2, spend=6000)], n + timedelta(hours=1))
        self.assertEqual(r["changed"], [ref])
        out = judge(self.cfg, "marketing", n + timedelta(hours=1))
        self.assertEqual(out["ping"], 1)
        txt = self.cfg.store.db.execute("SELECT text FROM outbox ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn("Changed: ", txt)
        r = self.run_([], n + timedelta(hours=2))
        self.assertEqual(r["resolved"], [ref])

    def test_judge_pings_one_and_digests_the_rest_and_red_always_pings(self):
        n = at(7, 11)
        fs = [F("a", spend=9000), F("b", spend=8000), F("c", sev="red", spend=7000)]
        self.run_(fs, n, first_n=3)
        out = judge(self.cfg, "marketing", n)
        self.assertEqual((out["ping"], out["digest"]), (2, 1))
        for (t,) in self.cfg.store.db.execute("SELECT text FROM outbox"):
            C.check(t, ref=t.rsplit(" ", 1)[-1])

    def test_judge_falls_back_to_digest_when_check_fails(self):
        n = at(7, 11)
        bad = F("a", spend=9000)
        bad.why = "Spent ₹9,000 again."  # the same figure twice: compose.check refuses the ping
        self.run_([bad], n)
        out = judge(self.cfg, "marketing", n)
        self.assertEqual((out["ping"], out["digest"]), (0, 1))
        self.assertTrue(out["problems"])


LINES = [
    "3. OVERALL PLATFORM SALES & SETTLEMENT PERFORMANCE (NOVEMBER 2026)",
    "Platform / Channel | Total Orders | Gross GMV (₹) | Settled Orders | Settled Gross (₹) | Deducted Fees (₹) | Net Cash in Bank (₹) | Receivable Orders | Receivable Value (₹) | Collection %",
    "Gateway C Online (Prepaid API) | 2136 | 6259759.9 | 2034 | 5978070.06 | 494501.03 | 5483569.03 | 102 | 281689.84 | 95.5%",
    "Pay Later B (BNPL / EMI) | 1363 | 4393814.8 | 956 | 2963904.41 | 74468.6 | 2694520.67 | 407 | 1429910.39 | 67.5%",
    "Gateway A Direct | 640 | 1929942.74 | 0 | 0 | 0 | 0 | 640 | 1929942.74 | 0.0%* (Statement Pending)",
    "Courier D COD Remittance | 261 | 688321.47 | 206 | 535549.5 | 15450 | 505399.5 | 55 | 152771.97 | 77.8%",
    "Cancelled / Void / RTO | 93 | 299816.4 | 0 | 0 | 0 | 0 | 0 | 0 | N/A (Zero Cash Due)",
    "TOTAL STORE ECOSYSTEM | 4493 | 13571655.31 | 3196 | 9477523.97 | 584419.63 | 8683489.2 | 1204 | 3794314.94 | 69.8%",
]


class Finance(unittest.TestCase):
    def test_parse_and_compose(self):
        rows, tot = parse_platforms(LINES)
        self.assertEqual((len(rows), tot["recv_orders"]), (5, 1204))
        f = recon_gap({"summary": LINES, "file": "x.xlsx"}, "2026-11")[0]
        self.assertIn("Recent / In-Flight", f.why)
        self.assertNotIn("Unpaid", f.what + f.why + f.do)
        self.assertTrue(f.what.startswith("We should chase the Gateway A Direct November statement"))
        self.assertIn("next is Pay Later B", f.why)
        C.render(owner_id="1", what=f.what, why=f.why, do=f.do, ref="F101")

    def test_totals_must_tie(self):
        broken = LINES[:-1] + [LINES[-1].replace("3794314.94", "3794999.00")]
        with self.assertRaises(ParseError):
            parse_platforms(broken)


class FuzzyJoin(unittest.TestCase):
    def test_prefix_words_and_longest_product_wins(self):
        items = [{"name": "Controller Lite Wired Gaming Controller"}, {"name": "Keyboard H Black"}, {"name": "Keyboard HE White"},
                 {"name": "Blur Keyboard H"}, {"name": "Brand Core Mug"}]
        m = match_products(["Controller Lite", "Keyboard H", "Keyboard HE", "65 Compact Keyboards", "SP"], items)
        self.assertEqual([i["name"] for i in m["Controller Lite"]], ["Controller Lite Wired Gaming Controller"])
        self.assertEqual([i["name"] for i in m["Keyboard H"]], ["Keyboard H Black"])
        self.assertEqual([i["name"] for i in m["Keyboard HE"]], ["Keyboard HE White"])  # 'Blur Keyboard H' doesn't start with it
        self.assertNotIn("65 Compact Keyboards", m)


class TopUp(unittest.TestCase):
    def test_need_reserve_and_cap(self):
        from watchers.supply import topup_qty
        # Lamp L on Marketplace A, 8 Dec: SOH 59, DRR 47.43, WH 856, Shopify DRR 6.29
        t = topup_qty(59, 47.43, 856, 6.29)
        self.assertEqual((t["need"], t["reserve"], t["spare"], t["qty"], t["short"]), (1364, 189, 667, 667, True))
        t = topup_qty(10, 2.0, 500, 1.0)  # enough spare: send the full need
        self.assertEqual((t["need"], t["reserve"], t["qty"], t["short"]), (50, 30, 50, False))
        t = topup_qty(0, 0.1, 25, 0)      # the reserve is never below 20
        self.assertEqual((t["reserve"], t["qty"]), (20, 3))
        t = topup_qty(0, 5, 30, 2)        # nothing spare above a 60-unit reserve
        self.assertEqual((t["spare"], t["qty"], t["short"]), (0, 0, True))
        t = topup_qty(10, 2.0, 500, 1.0, case=12)  # need 50 -> 60 in whole cases
        self.assertEqual(t["qty"], 60)
        t = topup_qty(0, 10, 100, 1.0, case=12)    # spare 70 -> 60 in whole cases
        self.assertEqual((t["spare"], t["qty"]), (70, 60))

    def test_reorder_line_says_why_when_capped(self):
        from watchers.supply import reorder

        class SQ:
            LABELS = {"marketplace_a": "Marketplace A (VC)", "marketplace_b": "Marketplace B"}
        row = {"uc_sku_name": "Lamp L", "canonical_sku": "SL1", "unicommerce": 856, "marketplace_a": 59,
               "marketplace_a_drr": 47.43, "marketplace_b": 0, "marketplace_b_drr": 0, "shopify_drr": 6.29}
        f = reorder([row], SQ)[0]
        self.assertIn("30 days there needs 1,364; WH must keep 189 for D2C", f.why)
        self.assertEqual(f.what, "We should send 667 Lamp L to Marketplace A (VC): 1 day of cover there at 47 a day; WH has 856.")
        self.assertEqual(f.line, "Lamp L on Marketplace A (VC): 1 day of cover. WH has 856. Send 667 (keeps 189 for D2C).")
        row2 = {"uc_sku_name": "Controller X", "canonical_sku": "SXB", "unicommerce": 1830, "marketplace_a": 3,
                "marketplace_a_drr": 24.29, "marketplace_b": 0, "marketplace_b_drr": 0, "shopify_drr": 13.86}
        self.assertEqual(reorder([row2], SQ)[0].line, "Controller X on Marketplace A (VC): 0 days of cover. WH has 1,830. Send 726.")
        C.check(f.line, max_lines=1)
        self.assertEqual(f.do, "Create a WH to Marketplace A (VC) transfer for 667 units")
        C.render(owner_id="1", what=f.what, why=f.why, do=f.do, ref="S104")


if __name__ == "__main__":
    unittest.main()
