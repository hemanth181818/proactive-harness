"""Every line a person reads says what the thing is and when it is from: reminders open with when the first message
went ("From this morning (10:05 am): ..."), summaries with the day, dates carry the weekday, data that isn't live
says "as of ..." in the Why line, and a kinds row's "type" (or the watcher's type_prefix) opens every line."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import compose as C  # noqa: E402
from proactive_harness.sdk.findings import (Finding, as_of_text, day, emit, stamp, type_prefix, typed,  # noqa: E402
                                            with_type)
from proactive_harness.sdk.runtime import run_spec  # noqa: E402
from proactive_harness.timeutil import Hours, ago, clock, day_name, when_words  # noqa: E402
from test_learn import filled_cfg  # noqa: E402

NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)  # Wed 9 Dec, 11:30 am in the example's Asia/Kolkata


def finding(kind="supply.order_now", **kw):
    base = dict(kind=kind, entity="sku:z", severity="amber", band="x", band_rank=1, summary="s",
                what="We should order 100 of Z now; it runs out around Sat 19 Dec.", why="3 days of cover at 16 a day.",
                do="Raise the PO")
    base.update(kw)
    return Finding(**base)


class Words(unittest.TestCase):
    def test_clock_day_and_when_in_the_readers_own_time_zone(self):
        self.assertEqual(clock(datetime(2026, 12, 9, 16, 30)), "4:30 pm")
        self.assertEqual(clock(datetime(2026, 12, 9, 0, 5)), "12:05 am")
        self.assertEqual(day_name(date(2026, 12, 8)), "Tue 8 Dec")
        h = Hours({"tz": "-05:00"})
        now = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)          # 10:00 am in -05:00
        self.assertEqual(when_words(h, now - timedelta(minutes=55), now), "this morning (9:05 am)")
        self.assertEqual(when_words(h, now + timedelta(hours=4), now + timedelta(hours=5)), "this afternoon (2:00 pm)")
        self.assertEqual(when_words(h, now - timedelta(hours=18), now), "yesterday 4:00 pm")
        self.assertEqual(when_words(h, now - timedelta(days=2, hours=1), now), "Tue 8 Dec, 9:00 am")
        self.assertEqual(ago(now - timedelta(minutes=12), now), "12 minutes ago")
        self.assertEqual(ago(now - timedelta(hours=5), now), "5 hours ago")
        self.assertEqual(ago(now - timedelta(days=3), now), "3 days ago")

    def test_dates_carry_the_weekday(self):
        self.assertEqual(day(date(2026, 12, 19), date(2026, 12, 9)), "Sat 19 Dec")
        self.assertEqual(day("2029-04-04", date(2026, 12, 9)), "Wed 4 Apr 2029")

    def test_a_summary_opens_with_the_day(self):
        t = C.digest("1", [("Product Z: 3 days of cover. Order 100?", "S1")], day_label="Wed 10 Dec")
        self.assertTrue(t.startswith("<@1> Wed 10 Dec, 1 small thing:"), t)
        self.assertTrue(C.digest("1", [], extra=["x."], day_label="Mon 7 Dec").startswith("<@1> Mon 7 Dec: what I learned this week:"))


class AsOf(unittest.TestCase):
    def test_as_of_uses_the_install_time_zone_and_lands_in_the_why_line(self):
        cfg = filled_cfg()                                                 # tz Asia/Kolkata
        self.assertEqual(as_of_text(NOW - timedelta(hours=2), NOW), "as of 9:30 am today")
        self.assertEqual(as_of_text(NOW - timedelta(days=1), NOW), "as of yesterday 11:30 am")
        self.assertEqual(as_of_text(NOW - timedelta(days=3), NOW), "as of Sun 6 Dec, 11:30 am")
        f = finding(as_of="stock as of 9:30 am today")
        r = emit(cfg, "supply", "supply.order_now", [f], now=NOW, dry=True, state_dir=tempfile.mkdtemp())
        self.assertEqual(r["new"][0]["why"], "3 days of cover at 16 a day (stock as of 9:30 am today).")
        C.render(owner_id="1", what=f.what, why=f.why, do=f.do, ref="S101")  # still passes the composer's checks

    def test_too_long_keeps_the_short_form_and_the_detail_goes_to_the_why_reply(self):
        cfg = filled_cfg()
        long_why = "Cover is 3 days at 16 a day over the last 7 days and the factory needs 21 days to make more, plus 6 in transit"
        f = finding(why=long_why + ".", as_of="stock as of 9:30 am today; sales up to Tue 8 Dec")
        emit(cfg, "supply", "supply.order_now", [f], now=NOW, dry=True, state_dir=tempfile.mkdtemp())
        self.assertEqual(f.why, long_why + " (stock as of 9:30 am today).")
        self.assertLessEqual(len(f.why), 160)
        self.assertIn("Data: stock as of 9:30 am today; sales up to Tue 8 Dec.", f.evidence)

    def test_stamp_fills_only_the_missing_ones(self):
        a, b = finding(), finding(as_of="as of noon")
        stamp([a, b], "as of 9:30 am today")
        self.assertEqual((a.as_of, b.as_of), ("as of 9:30 am today", "as of noon"))


class TypePrefix(unittest.TestCase):
    def test_every_example_kind_has_a_type_and_emit_enforces_it(self):
        cfg = filled_cfg()
        missing = [k for k, row in cfg.team.kinds.items() if not row.get("angle_of") and not type_prefix(cfg, k)]
        self.assertEqual(missing, [])
        f = finding(kind="supply.wh_dispatch", entity="po:1", what="PO 1 is ready to pack.", why="All in the WH.", do="Pack it")
        r = emit(cfg, "supply", "supply.wh_dispatch", [f], now=NOW, dry=True, state_dir=tempfile.mkdtemp())
        self.assertEqual(r["new"][0]["what"], "Marketplace A PO: PO 1 is ready to pack.")   # fixed, and logged
        self.assertEqual(r["type_problems"], ["po:1: line 1 doesn't start with 'Marketplace A PO'"])
        ok = finding(kind="supply.wh_dispatch", entity="po:2", what="Marketplace A PO 2 is ready to pack.", why="All in the WH.", do="Pack it")
        r = emit(cfg, "supply", "supply.wh_dispatch", [ok], now=NOW, dry=True, state_dir=tempfile.mkdtemp())
        self.assertNotIn("type_problems", r)

    def test_the_watcher_declares_it_when_the_row_has_none_and_the_row_wins(self):
        cfg = filled_cfg()
        cfg.team.kinds["billing.overdue"] = {"agent": "finance", "owner": "Paul"}
        f = finding(kind="billing.overdue", entity="inv:7", what="INV-7 from Acme is 12 days overdue.", why="Due Mon 30 Nov.", do="Chase it")
        emit(cfg, "finance", "billing.overdue", [f], now=NOW, dry=True, state_dir=tempfile.mkdtemp(), type_prefix="Invoice")
        self.assertEqual(f.what, "Invoice: INV-7 from Acme is 12 days overdue.")
        cfg.team.kinds["billing.overdue"]["type"] = "Bill"
        g = finding(kind="billing.overdue", entity="inv:8", what="INV-8 is 3 days overdue.", why="Due Sun 6 Dec.", do="Chase it")
        emit(cfg, "finance", "billing.overdue", [g], now=NOW, dry=True, state_dir=tempfile.mkdtemp(), type_prefix="Invoice")
        self.assertEqual(g.what, "Bill: INV-8 is 3 days overdue.")
        cfg.team.kinds["billing.overdue"].pop("type")
        spec = {"agent": "finance", "kind": "billing.overdue", "type_prefix": "Invoice",
                "fn": lambda ctx: [finding(kind="billing.overdue", entity="inv:9", what="INV-9 is 2 days overdue.", why="Due.", do="Chase it")]}
        r = run_spec(cfg, spec, NOW, tempfile.mkdtemp(), dry=True)        # @watcher(type_prefix=...) reaches emit
        self.assertEqual(r["new"][0]["what"], "Invoice: INV-9 is 2 days overdue.")

    def test_no_type_means_nothing_is_enforced(self):
        cfg = filled_cfg()
        cfg.team.kinds["misc.thing"] = {"agent": "supply", "owner": "Ravi"}
        f = finding(kind="misc.thing", entity="m:1", what="Something moved.", why="Because.", do="Look")
        r = emit(cfg, "supply", "misc.thing", [f], now=NOW, dry=True, state_dir=tempfile.mkdtemp())
        self.assertEqual(f.what, "Something moved.")
        self.assertNotIn("type_problems", r)


class TypeOnEveryLine(unittest.TestCase):
    def test_with_type_shapes(self):
        self.assertEqual(with_type(("Container",), "Lynx: 3 days late. Get a new ETA.", "Container for"),
                         "Container for Lynx: 3 days late. Get a new ETA.")
        self.assertEqual(with_type(("Amazon campaign",), "Cooler A catch-all campaign: 27.4x ROAS."),
                         "Amazon campaign Cooler A catch-all: 27.4x ROAS.")       # not "campaign" twice
        self.assertEqual(with_type(("Support",), "956 tickets open vs 600 usually."), "Support: 956 tickets open vs 600 usually.")
        self.assertEqual(with_type(("Product",), "1.6m Tripod: order 10,873."), "Product 1.6m Tripod: order 10,873.")
        self.assertEqual(with_type(("Container",), "Closed: Lynx has landed.", "Container for"), "Closed: Container for Lynx has landed.")
        self.assertEqual(with_type(("Ad",), "Closed: the Summer sale ad is paused."), "Closed: Ad: the Summer sale ad is paused.")
        self.assertEqual(with_type(("Ad",), "Ad Summer sale: 0 orders."), "Ad Summer sale: 0 orders.")   # already typed
        self.assertTrue(typed(("Meta ad",), "The Meta ad Summer sale has spent $40."))
        self.assertTrue(typed((), "Anything at all."))

    def test_summary_reminder_manager_and_closing_lines_open_with_the_type(self):
        cfg = filled_cfg()
        f = finding(kind="supply.china_inbound", entity="shipment:x", what="Lynx (2,000 units) is 3 days late.", why="1,794 in stock.",
                    do="Get a new ETA", line="Lynx: 3 days late. Get a new ETA.", remind="Lynx ETA. Got a new one?",
                    esc="Lynx is 3 days late.", closed="Closed: Lynx has landed.")
        emit(cfg, "supply", "supply.china_inbound", [f], now=NOW, dry=True, state_dir=tempfile.mkdtemp())
        self.assertEqual(f.what, "Container: Lynx (2,000 units) is 3 days late.")  # line 1 is a sentence: the type, a colon
        self.assertEqual(f.line, "Container for Lynx: 3 days late. Get a new ETA.")
        self.assertEqual(f.closed, "Closed: Container for Lynx has landed.")
        types = type_prefix(cfg, "supply.china_inbound")
        for v in (f.what, f.line, f.remind, f.esc, f.closed):
            self.assertTrue(typed(types, v, "Container for"), v)


if __name__ == "__main__":
    unittest.main()
