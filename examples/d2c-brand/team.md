# team map (worked example)

**In scope: 4 agents (marketing, supply, tech "the tech agent", finance).** other profiles are not in use.

A worked example of a 13-person consumer brand. The chat ids are placeholders; hours are examples, in IST.
Share a file like this with the team once for corrections (hours, managers, who approves what) before going live.

| Person | Role | Owns (kinds below) | Approves | Manager (looped in after 3 unanswered reminders) |
|---|---|---|---|---|
| Owen | Founder & CEO | escalation; final sign-off | everything except money out | none: escalation stops at him; his unanswered items stay in his own daily summary |
| Tara | Lead Software/AI Engineer | apps, Cloud Run, pipelines, credentials (the tech agent's pings) | deploys, DB writes | Owen |
| Ravi | Marketplace Ops & Amazon Ads Lead | Amazon Ads; marketplace replenishment (WH→channel top-ups) | Amazon Ads; WH→FC transfers | Owen |
| Asha | Supply Chain & Finance Lead | ordering and demand: factory orders, order quantities, demand planning, China inbound; finance recon | factory POs; finance claims | Owen |
| Paul | Finance/Accounts Controller | month-end receivables | finance claims | Asha |
| Cara | Catalog, Amazon VC & Marketplace B Ads Lead | VC listings, Buy Box, Marketplace B Ads | Marketplace B Ads (no write path yet) | Ravi |
| Leo | D2C Growth, Perf Ads & CRO Lead | Shopify funnel, site speed, D2C Meta/Google (with Mina) | Shopify storefront | Owen |
| Mina | D2C Performance Marketing | D2C Meta/Google ads | D2C Meta/Google ad changes | Ravi |
| Wes | Warehouse & Fulfillment Lead | WH dispatch, gatepasses, STOs | WH→FC transfers | Ravi |
| Hugo | Finance Lead (customs, working capital) | customs/BOE | none coded | Asha |
| Pia | Customer Support & QA Lead | CSAT, defects, replacements | none | Owen |
| Ray | Influencer & Creator Partnerships | the creator DB and its Apify scraper (the tech agent's pings) | none | Tara |
| Cole | Content, Social & Video Lead | content (no agent for it yet) | none | Owen |

How follow-ups work: a ping with a deadline that nobody answers gets reminder 1 five working hours later, reminder 2
at the next working-day start (or 5 working hours after reminder 1 if that was the day's first touch), reminder 3 five
working hours after that. Still unanswered and still open, the person's manager is looped in ("Owen, Asha hasn't
picked this up after 3 reminders: ... Can you take it or nudge Asha?") and the person hears "I've looped in Owen."
Then one line a day in both daily summaries until it closes. Urgent items: reminders every 2 hours on the clock, the
manager after 1 reminder. Owen has no manager, so his unanswered items stay in his own daily summary. A manager's
line ("If Asha, Cole, Leo, Pia, Ravi or Tara haven't picked something up after a few reminders, I'll let you know.")
goes in one intro only, from the agent covering most of their people's areas. Each kinds row's "type" opens every
line about it ("Product Tripod Y ...", "Marketplace A PO: ...").

```json team
{
  "people": [
    {"name": "Owen", "discord_id": "100000000000000001", "tz": "+05:30", "working_hours": "10:00-02:00", "working_days": "mon-sun", "quiet_hours": "02:00-09:30", "daily_cap": 4,
     "approves": {"amazon_ads.*": {}, "shopify.*": {}, "supply.*": {}, "dev.*": {}, "sheets.*": {}, "finance.claim.raise": {}}},
    {"name": "Tara", "discord_id": "100000000000000002", "tz": "+05:30", "working_hours": "11:00-23:30", "working_days": "mon-sun", "quiet_hours": "23:30-09:00", "daily_cap": 3, "manager": "Owen",
     "approves": {"dev.*": {}, "sheets.*": {}}},
    {"name": "Ravi", "discord_id": "100000000000000003", "tz": "+05:30", "working_hours": "10:00-20:00", "working_days": "mon-sat", "quiet_hours": "22:00-09:00", "daily_cap": 4, "manager": "Owen",
     "approves": {"amazon_ads.*": {}, "supply.transfer": {}, "meta.*": {}, "google_ads.*": {}}},
    {"name": "Asha", "discord_id": "100000000000000004", "tz": "+05:30", "working_hours": "10:00-19:30", "working_days": "mon-sat", "quiet_hours": "21:30-09:00", "daily_cap": 5, "manager": "Owen",
     "approves": {"supply.po.draft": {}, "finance.claim.raise": {}}},
    {"name": "Paul", "discord_id": "100000000000000005", "tz": "+05:30", "working_hours": "10:30-20:00", "working_days": "mon-sat", "quiet_hours": "22:00-09:00", "daily_cap": 3, "manager": "Asha",
     "approves": {"finance.claim.raise": {}}},
    {"name": "Cara", "discord_id": "100000000000000006", "tz": "+05:30", "working_hours": "10:00-19:30", "working_days": "mon-sat", "quiet_hours": "21:30-09:00", "daily_cap": 3, "manager": "Ravi",
     "approves": {"marketplace-b_ads.*": {}}},
    {"name": "Leo", "discord_id": "100000000000000007", "tz": "+05:30", "working_hours": "11:30-02:00", "working_days": "mon-sat", "quiet_hours": "02:00-10:30", "daily_cap": 3, "manager": "Owen",
     "approves": {"shopify.*": {}}},
    {"name": "Mina", "discord_id": "100000000000000008", "tz": "+05:30", "working_hours": "11:00-19:30", "working_days": "mon-sat", "quiet_hours": "21:30-09:30", "daily_cap": 3, "manager": "Ravi",
     "approves": {"meta.*": {}, "google_ads.*": {}}},
    {"name": "Wes", "discord_id": "100000000000000009", "tz": "+05:30", "working_hours": "10:00-19:00", "working_days": "mon-sat", "quiet_hours": "21:00-08:30", "daily_cap": 3, "manager": "Ravi",
     "approves": {"supply.transfer": {}}},
    {"name": "Hugo", "discord_id": "100000000000000010", "tz": "+05:30", "working_hours": "10:00-19:00", "working_days": "mon-sat", "quiet_hours": "21:00-09:00", "daily_cap": 3, "manager": "Asha",
     "approves": {}},
    {"name": "Pia", "discord_id": "100000000000000011", "tz": "+05:30", "working_hours": "11:00-19:00", "working_days": "mon-sat", "quiet_hours": "21:00-09:30", "daily_cap": 3, "manager": "Owen",
     "approves": {}},
    {"name": "Ray", "discord_id": "100000000000000012", "tz": "+05:30", "working_hours": "11:30-19:30", "working_days": "mon-sat", "quiet_hours": "21:30-10:00", "daily_cap": 3, "manager": "Tara", "approves": {}},
    {"name": "Cole", "discord_id": "100000000000000013", "tz": "+05:30", "working_hours": "11:00-19:30", "working_days": "mon-sat", "quiet_hours": "21:30-09:30", "daily_cap": 3, "manager": "Owen",
     "approves": {}}
  ],
  "kinds": {
    "amazon_ads.*": {"agent": "marketing", "owner": "Ravi", "type": ["Amazon campaign", "Amazon Ads", "Amazon ads"]},
    "meta.*": {"agent": "marketing", "owner": "Mina", "type": ["Meta ad", "Meta"]},
    "google_ads.*": {"agent": "marketing", "owner": "Mina", "type": ["Google Ads", "Google"]},
    "shop.*": {"agent": "marketing", "owner": "Leo", "type": ["Store", "D2C"]},
    "site.*": {"agent": "marketing", "owner": "Leo", "type": "Website"},
    "marketplace-b_ads.*": {"agent": "marketing", "owner": "Cara", "type": ["Marketplace B ads", "Marketplace B campaign"]},
    "amazon.*": {"agent": "supply", "owner": "Cara", "type": ["Product", "Amazon"]},
    "amazon.slot_booked": {"agent": "supply", "owner": "Wes", "type": "Amazon dock slot"},
    "stock.*": {"agent": "supply", "owner": "Ravi", "type": "Product"},
    "supply.*": {"agent": "supply", "owner": "Ravi", "type": "Product"},
    "supply.factory_po": {"agent": "supply", "owner": "Asha", "type": "Factory PO"},
    "supply.order_now": {"agent": "supply", "owner": "Asha", "type": "Product", "type_join": "Product"},
    "supply.drr_below_bau": {"agent": "supply", "owner": "Asha", "type": "Product"},
    "supply.china_inbound": {"agent": "supply", "owner": "Asha", "type": "Container", "type_join": "Container for"},
    "supply.reorder": {"agent": "supply", "owner": "Ravi", "type": "Product", "type_join": "Product"},
    "supply.po_shortfall": {"agent": "supply", "owner": "Asha", "type": "Marketplace A PO"},
    "supply.drr_vs_bau": {"agent": "supply", "owner": "Asha", "readers": ["Owen"], "type": "Product"},
    "ops.carryover": {"agent": "supply", "owner": "Owen", "type": ["Still open", "Carried-over item"]},
    "supply.wh_dispatch": {"agent": "supply", "owner": "Wes", "type": "Marketplace A PO"},
    "supply.po_appointment": {"agent": "supply", "owner": "Ravi", "type": "Marketplace B PO"},
    "quality.*": {"agent": "supply", "owner": "Pia", "type": ["Product", "Quality"]},
    "csat.*": {"agent": "supply", "owner": "Pia", "type": ["Support", "Customer rating"]},
    "amazon_ads.spend_on_oos": {"agent": "marketing", "owner": "Ravi", "angle_of": "stock.out"},
    "meta.spend_on_oos": {"agent": "marketing", "owner": "Mina", "angle_of": "stock.out"},
    "finance.*": {"agent": "finance", "owner": "Asha", "type": ["Payment statement", "Invoice", "Finance"]},
    "finance.receivables_monthend": {"agent": "finance", "owner": "Paul", "type": ["Invoice", "Receivables"]},
    "customs.*": {"agent": "finance", "owner": "Hugo", "type": "Customs"},
    "dev.*": {"agent": "tech", "owner": "Tara", "type": ["Data feed", "Data check"]},
    "dev.creatorhub_*": {"agent": "tech", "owner": "Ray", "type": "Data feed"},
    "dev.apify_*": {"agent": "tech", "owner": "Ray", "type": "Data feed"}
  },
  "escalate_to": "Owen",
  "unanswered_red_hours": 2
}
```
