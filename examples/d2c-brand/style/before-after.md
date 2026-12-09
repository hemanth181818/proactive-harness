# 10 before/after examples

These are illustrative. Each "before" paraphrases the shape of today's agent messages (headers, bullets, `---` dividers, preamble, the data said twice), going by the shared screenshot of the "the ads DB" bot. The numbers and names are made up.

**For your agent:** once the harness is live, rewrite your own 10 longest messages from the last month in the "after" style, and post them to Tara for a style check (IMPLEMENT.md, stage 1 acceptance).

`<@Asha>` stands for the owner's real tag, `<@id>`.

---

**1. ROAS drop (bad)**

Before:
> ## 📉 Performance Update: Mouse A Campaign
> Hi team! I hope you're doing well. I wanted to flag something important regarding our Mouse A campaign.
> **Key Metrics:**
> • ROAS: 1.9 (down from 3.1)
> • Spend: ₹12,000/day (unchanged)
> • CTR: 1.4%
> ---
> **Analysis:** The ROAS has dropped from 3.1 to 1.9, which is a significant decline...
> **Recommendations:** 1) Consider reducing budget 2) Review the landing page 3) Test new creatives
> Let me know if you'd like me to dig deeper!

After:
```
<@Asha> Mouse A ROAS fell 3.1 → 1.9 since Fri; spend flat at ₹12k/day.
Why: CTR held at 1.4%, add-to-cart rate halved right after Thursday's price change.
Do: Move ₹4k/day from Mouse A to Keyboard H until the price is fixed. go / later / why
```

**2. Winner (good)**

Before:
> 🎉 Great news! Keyboard H HE is performing exceptionally well this week! Here's a breakdown: ROAS 4.1 vs account average 2.6, spend ₹6,000/day... I recommend scaling...

After:
```
<@Asha> Keyboard H HE ROAS 4.1 for 7 days (account 2.6) and it's budget-capped by 2 pm daily.
Why: Same audience and creative all week; CPA ₹410 vs ₹690 account.
Do: Raise Keyboard H ad set ₹6,000 → ₹7,200/day (+20%). go / later / why
```

**3. Ad rejected**

Before:
> ⚠️ ALERT: Ad Disapproval Detected
> One of our ads has been disapproved by Meta. Details below:
> - Ad name: Controller U Story 3
> - Reason: ...
> Next steps: you may want to review...

After:
```
<@Asha> Controller U Story 3 rejected 11:40; it was spending ₹3,100/day at 2.8 ROAS.
Why: Meta flags "before/after" wording in the first frame.
Do: Swap frame 1 text to the spec line and resubmit; budget moves to Story 2 meanwhile. go / later / why
```

**4. Spend running, orders stopped**

Before:
> Hey team, quick update on today's numbers. Orders seem lower than usual. We've spent ₹9,000 so far today. Let me look into it further and get back to you.

After:
```
<@Asha> No orders for 2h 40m (usual gap 35m) while ads spent ₹4,800 since 1 pm.
Why: Checkout page returns 502 since 12:58; product pages load fine.
Do: Pause the 6 live ad sets until checkout is back. go / later / why
```

**5. Stock-out on an advertised product (supply chain owns it; marketing angle attached)**

Before (two agents, two messages):
> [the supply DB] 🚨 STOCKOUT ALERT: Mic K White is out of stock on Shopify! Current DOH: 0. Please reorder.
> [the ads DB] FYI the Mic K White ads are still running and spending money.

After (one ping):
```
<@Bala> Mic K White out of stock on Shopify since 09:10; ads still spend ₹2,700/day on it.
Why: Last 40 units sold Sat; PO 118 lands 16 Dec (6 days).
Do: Hide Mic K White from the ads collection and pause its 2 ads until 16 Dec. go / later / why
```

**6. Reorder (supply chain)**

Before:
> 📦 ORDER NOW Recommendations (3 SKUs)
> | SKU | DRR | DOH | Recommended Qty |
> |---|---|---|---|
> ...
> Please review and place orders accordingly.

After:
```
<@Bala> Cooler A has 21 days of cover against a 90-day lead time; selling up to 14 a day.
Why: The 7-day rate is 1.4x the 30-day rate since the price drop on 1 Dec.
Do: Draft PO for 1,200 units (model says 1,150; MOQ 1,000). go / later / why
```

**7. Payout mismatch (finance)**

Before:
> Hi! I was reconciling the marketplace payouts and noticed a few discrepancies. Here is a detailed summary...

After:
```
<@Tara> Marketplace B payout for 25 Nov is ₹38,200 short of the orders settled.
Why: 14 orders marked returned in the payout file have no return scan in Unicommerce.
Do: Raise a claim for the 14 orders (list ready). go / later / why
```

**8. Overdue invoice (finance, money out: named go)**

After:
```
<@Tara> Vendor X invoice ₹42,000 is 8 days overdue; they've paused dispatch.
Why: Invoice INV-77 was approved 30 Nov; no payment in the bank feed since.
Do: Pay Vendor X ₹42,000 (needs your exact reply: go). go / later / why
```

**9. Daily digest (minor items, ends)**

Before:
> 📊 Daily Marketing Summary
> ### Overview ... ### Top Performers ... ### Areas of Concern ... ### Recommendations ...

After:
```
<@Asha> Today, 3 small things:
1. Keyboard H CPA ₹410, best in 30 days
2. Headset B story ads CTR down 30% over 14 days, fatigue starting
3. AOV ₹2,180 this week, up from ₹1,990
Reply with a number, e.g. later 2. That's all for today.
```

**10. Follow-up in the same thread**

Before (a new message, days later):
> Hi team! Following up on the budget change we made last week. Let me share how it went...

After (in the Keyboard H ping's own thread):
```
7 days after this: roas 4.1 → 3.8, about the same; spend up ₹8,400 for 46 more orders.
```
