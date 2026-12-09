"""The watchers that replace the old alert jobs (2026-12-09): pace projection, the daily-proactive replacements,
the DRR parity check, readers, urgent through quiet hours, and the September carry-overs."""
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import compose as C  # noqa: E402
from proactive_harness.ops import digest_tick, submit  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import filled_cfg  # noqa: E402
from watchers import amazon_today as A  # noqa: E402
from watchers import supply_po as P  # noqa: E402
from watchers.dev import parity_findings  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Pace(unittest.TestCase):
    def test_default_curve_and_projection(self):
        self.assertAlmostEqual(sum(A.DEFAULT_CURVE), 1.0)
        self.assertAlmostEqual(A.share_by(A.DEFAULT_CURVE, 24), 1.0)
        self.assertAlmostEqual(A.share_by(A.DEFAULT_CURVE, 0), 0.0)
        s14 = A.share_by(A.DEFAULT_CURVE, 14)
        proj, share, basis = A.project(20000, 14)
        self.assertEqual(basis, "default curve")
        self.assertAlmostEqual(proj, 20000 / s14)
        self.assertGreater(proj, 40000)  # ₹20k by 2 pm on the default curve is on pace past ₹40k

    def test_history_beats_the_default_curve(self):
        hist = A.history_share([(15000, 30000), (16000, 32000), (14000, 35000)])
        self.assertAlmostEqual(hist, 0.5)
        proj, share, basis = A.project(18000, 14, hist)
        self.assertEqual((round(proj), basis), (36000, "history"))
        self.assertIsNone(A.history_share([(15000, 30000)]))  # one day isn't a curve

    def test_levels_only_go_up_and_early_mornings_dont_trip(self):
        self.assertIsNone(A.level(3000, 60000, 0.05, 40000, 50000))   # 8 am noise: too early to call
        self.assertEqual(A.level(13000, 52000, 0.25, 40000, 50000), "pace")
        self.assertEqual(A.level(41000, 60000, 0.7, 40000, 50000), "crossed")
        self.assertEqual(A.level(51000, 60000, 0.8, 40000, 50000), "urgent")
        cfg = filled_cfg()
        now = datetime(2026, 12, 9, 15, 0, tzinfo=IST)
        f = A.account_findings(cfg, 26000, now, [], {}, "09:20 UTC")[0]
        self.assertEqual(f.band, "pace")
        self.assertTrue(f.what.startswith("Amazon Ads is on pace for about ₹"))
        C.render(owner_id="1", what=f.what, why=f.why, do=f.do, ref="K101")
        later = A.account_findings(cfg, 24000, now + timedelta(hours=1), [], {"level_2026-12-09": "crossed"}, "x")[0]
        self.assertEqual(later.band, "crossed")  # a quieter hour never steps the day's level down
        urgent = A.account_findings(cfg, 52000, now, [], {}, "x")[0]
        self.assertEqual((urgent.severity, urgent.extra["through_quiet"]), ("red", True))

    def test_urgent_goes_through_quiet_hours(self):
        cfg = filled_cfg()
        night = at(9, 23, 45)  # Ravi's quiet hours start 22:00
        ref = cfg.store.add_event(cfg.team, seen_by="marketing", kind="amazon_ads.spend_today", entity="t", severity="red", band="urgent",
                                  summary="x", numbers={"through_quiet": True}, now=night)["ref"]
        r = submit(cfg, ref=ref, decision="ping", what="Amazon Ads has spent ₹51,000 today by 23:45.", now=night)
        from proactive_harness.timeutil import iso
        self.assertEqual(r["posts_at"], iso(night))  # not held to the morning

    def test_capped_strong_campaign(self):
        cfg = filled_cfg()
        usage = [{"campaignId": "1", "budgetUsagePercent": 92, "budget": 2500}, {"campaignId": "2", "budgetUsagePercent": 95, "budget": 1000}]
        camps = {"1": {"name": "SP/Cooler A/Non-Branded/Auto/Catch All"}, "2": {"name": "SP/Weak/Auto"}}
        f = A.capped_findings(cfg, usage, camps, {"SP/Cooler A/Non-Branded/Auto/Catch All": 27.4, "SP/Weak/Auto": 3.0},
                              datetime(2026, 12, 9, 15, 10, tzinfo=IST))
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0].what, "The Cooler A catch-all campaign has used 92% of its ₹2,500 budget by 15:10 at 27.4x ROAS (7 days).")
        self.assertEqual(A.capped_findings(cfg, usage, camps, {"SP/Cooler A/Non-Branded/Auto/Catch All": 27.4}, datetime(2026, 12, 9, 18, 5, tzinfo=IST)), [])


class SupplyPO(unittest.TestCase):
    LINES = [{"po": "454CPBCS", "po_date": date(2026, 11, 19), "sku": "A1", "title": "Mouse R", "rem": 200, "wh": 900},
             {"po": "454CPBCS", "po_date": date(2026, 11, 19), "sku": "A2", "title": "Webcam W", "rem": 86, "wh": 400},
             {"po": "5RUERFQW", "po_date": date(2026, 11, 18), "sku": "A3", "title": "Tripod Y", "rem": 500, "wh": 120}]

    def test_ready_to_pack_and_shortfall_split(self):
        cfg = filled_cfg()
        d = P.wh_dispatch(cfg, self.LINES, date(2026, 12, 9))
        self.assertEqual([f.entity for f in d], ["vcpo:454CPBCS"])
        self.assertEqual(d[0].what, "Marketplace A PO 454CPBCS is ready to pack: 286 units over 2 SKUs, all in the WH.")
        s = P.po_shortfall(cfg, self.LINES)
        self.assertEqual([f.entity for f in s], ["vcpo_short:5RUERFQW"])
        self.assertEqual(s[0].what, "Marketplace A PO 5RUERFQW is short 380 units: it needs 500 and the WH has 120.")
        for f in d + s:
            C.render(owner_id="1", what=f.what, why=f.why, do=f.do, ref="S101")
            C.check(f.line, max_lines=1)


class Parity(unittest.TestCase):
    def test_sheet_zero_where_db_sells(self):
        row = [""] * 47
        row[1], row[2], row[33], row[35] = "SKU1", "Keyboard H", "Active", "SKU"
        row[43], row[44], row[45], row[46] = "3.0", "0", "2.0", "0"
        db = {"SKU1": {"fk_7d": 1.2, "fk_30d": 1.5, "quick_commerce_c_7d": 0.4, "vc_7d": 3.1, "shopify_30d": 2.0}}
        f = parity_findings([row], db)
        self.assertEqual([x.entity for x in f], ["drr_parity:marketplaceb"])
        self.assertEqual(f[0].what, "The inventory master shows 0 Marketplace B sales for 1 SKU the DB says are selling.")
        C.render(owner_id="1", what=f[0].what, why=f[0].why, do=f[0].do, ref="D101")


class Readers(unittest.TestCase):
    def test_reader_gets_it_for_information_once(self):
        cfg = filled_cfg()
        n = at(9, 10)
        ref = cfg.store.add_event(cfg.team, seen_by="supply", kind="supply.drr_vs_bau", entity="sku:1", severity="amber", band="down",
                                  summary="x", now=n)["ref"]
        submit(cfg, ref=ref, decision="digest", what="Keyboard H sells 6.1 a day this week, 45% under its September normal of 11.2.",
               line="Keyboard H: 6.1 a day vs 11.2 in September (-45%). Check ad caps and the Buy Box.", now=n)
        digest_tick(cfg, "supply", at(9, 10, 5))
        rows = {r["owner"]: r["text"] for r in cfg.store.db.execute("SELECT owner, text FROM outbox WHERE kind='digest'")}
        self.assertIn("1. Keyboard H: 6.1 a day vs 11.2 in September (-45%).", rows["Asha"])
        self.assertIn("1. For your information: Keyboard H: 6.1 a day vs 11.2 in September (-45%). Check ad caps and the Buy Box.", rows["Owen"])
        digest_tick(cfg, "supply", at(10, 10, 5))
        self.assertEqual(cfg.store.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='digest' AND owner='Owen'").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
