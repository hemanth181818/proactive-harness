# The action gateway

Every change the harness makes goes through one gateway. A model never writes to a live system directly.

## The flow

1. A watcher's finding (or an agent's `propose_action`) carries an action: `{"type", "label", "params"}`, for example `{"type": "meta.ad.pause", "label": "Gift Guide Video 2", "params": {"id": "23851000000000001", "status": "PAUSED"}}`.
2. The ping goes to the owner. The action is kept with it only if its type is in `actions.json`.
3. The owner says yes. The gateway checks, in order: the type is in `actions.json`; the row is filled in; the system's and the agent's kill switches; the `writes` switch; `only_ref`; the person may approve this type (their `approves` in the team file) and is in the row's `approvers`; every limit on the row; the allowed hours.
4. If a check fails, the person gets the preview, the reason, and the steps: "Will set Gift Guide Video 2 to PAUSED. I can't run it (...). Steps: ...".
5. Money out (`finance.payment`, `finance.refund`, `finance.payout`, `finance.vendor_payment`, or any row with `mode: named_go`) is asked back once. Money out reads "Money out: ... Confirm? yes / no".
6. With `via: steps`, the person gets the preview and the steps (or `approve_link` from the action, if it has one). Nothing is written.
7. With `via: local` and an adapter for the system, the gateway runs it once per idempotency key (a hash of the ref, type and params), reads the value before, writes, reads it back, and checks it landed. Every step goes to the audit log. A repeat of the same yes says "Already done ... nothing run twice."
8. The person gets "Done: Meta shows Gift Guide Video 2 as paused. Reply undo to revert." or "Didn't land: ..." The harness checks the result again a day and a week later.

A "yes but 10%" re-sizes the proposed change before the checks. "cut it to 6" sets the value, "send 500" sets the quantity. The limits are checked on the changed action.

## Two locks

A write needs both:

1. **The global switch**, off by default:

   ```
   proactive-harness switch writes on
   proactive-harness switch writes off
   ```

2. **The row's `via`**, `steps` by default. Change one row at a time to `"via": "local"` after you have tested it.

The adapters themselves are built only while `writes` is on, and only for platforms whose credentials are present. A row at `via: local` with no adapter falls back to steps.

## actions.json

```json
{
  "meta.ad.pause": {"system": "meta", "mode": "go", "via": "steps", "undo": true,
                    "hours": "06:00-23:30", "approvers": ["Mina", "Sam"]},
  "google_ads.campaign.budget": {"system": "google_ads", "mode": "go", "via": "steps", "undo": true,
                                 "max_change_pct": 20, "approvers": ["Mina"]}
}
```

Every key, including the limits, is in [config.md](config.md#actionsjson). The limits that apply to most rows:

| Limit | Refuses |
|---|---|
| `max_change_pct` | a change from `params.from` to `params.to` larger than this percent |
| `max_amount` | a `params.amount` over this |
| `min_price` | a `params.to` under this |
| `hours` | anything outside the window, unless the action is marked `stops_a_loss` |
| `approvers` | a yes from anyone else |
| `via: never` | always: a person does it |
| `exclude_ids`, `exclude_name_words`, `exclude_flags` | these targets |
| `never_scale_ids`, `never_scale_flags`, `min_doh_to_scale`, `scale_min_roas` | raising spend (or switching back on) where these say not to |

When a person's `approves` terms carry `max_change_pct` or `max_amount` and the row does not, the person's terms apply.

## Adapters

Credentials are read by name. Put them in `secrets.env`, or in a separate file named by `ads_env` in `harness.json` (Amazon Ads uses a JSON file named by `amazon_ads_secrets`).

### Meta (Graph API, `META_API_VERSION`, default v25.0)

Names: `META_ACCESS_TOKEN`, `META_ACCOUNT_IDS` (comma separated). A write to an object outside those accounts is refused.

| Type | Changes |
|---|---|
| `meta.ad.pause`, `meta.ad.enable` | the ad's status |
| `meta.adset.pause`, `meta.adset.enable` | the ad set's status |
| `meta.adset.budget` | the ad set's daily budget, `params.to` in the account currency. Refused when the budget sits on the campaign. |
| `meta.adset.bid_cap` | the ad set's bid amount. Refused unless it uses a bid cap or cost cap. |

Meta amounts are converted with two decimals (cents), so these two types suit currencies with two decimals.

### Google Ads (REST, `GOOGLE_ADS_API_VERSION`, default v23)

Names: `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN`, `GOOGLE_ADS_CUSTOMER_IDS`, optional `GOOGLE_ADS_LOGIN_CUSTOMER_ID`. `params.customer_id` picks the account when there is more than one.

| Type | Changes |
|---|---|
| `google_ads.campaign.pause`, `.enable` | the campaign's status |
| `google_ads.adgroup.pause`, `.enable` | the ad group's status |
| `google_ads.campaign.budget` | the campaign budget. Refused for a shared budget, which would move other campaigns. |
| `google_ads.adgroup.cpc_bid` | the ad group's max CPC. Refused unless the campaign bids Manual CPC. |

### Amazon Ads (Sponsored Products v3)

A JSON file named by `amazon_ads_secrets` with `client_id`, `client_secret`, `refresh_token`, `profile_id`, and optionally `region_endpoint`.

| Type | Changes |
|---|---|
| `amazon_ads.keyword.bid`, `amazon_ads.target.bid` | one bid |
| `amazon_ads.campaign.bids` | every enabled keyword and target bid in a campaign, by the same percent (`params.from`, `params.to` describe the top bid; minimum bid 1). Undo puts each one back. |
| `amazon_ads.campaign.budget` | the campaign's daily budget |
| `amazon_ads.campaign.pause`, `.enable`, `amazon_ads.keyword.pause`, `.enable`, `amazon_ads.target.pause`, `.enable` | state |
| `amazon_ads.negative.add` | a negative keyword on a campaign's ad group; its undo archives it |

Adapters refuse objects that were removed or archived. Errors are plain reasons that never include a token, URL or response body.

Other systems (`supply`, `tech`, your own) have no adapter: their rows stay `via: steps`.

## A safe first live test

1. **Validate only.** The platform checks the change without making it (Meta `execution_options=validate_only`, Google `validateOnly`). It works with `writes` off:

   ```
   proactive-harness validate meta.ad.pause <ad id>
   proactive-harness validate google_ads.campaign.budget <campaign id> 2500 --customer-id <customer id>
   ```

   It prints `valid: ... would be accepted (nothing changed)` or the reason it was refused. Amazon Ads has no validate-only mode.

2. **One item only.** Set the row to `via: local` with `"only_ref": "<ref of one open item>"`. The row runs for that item and refuses every other. Turn `writes` on, say yes to that item, check the read-back, then say undo.
3. Remove `only_ref` when you are satisfied.

## Undo

"undo" (or "revert", "put it back") on a message whose change ran puts the read-back "before" value back through the same adapter, then reads it back: "Undone: ...". It works only for rows with `"undo": true`, and only for changes the harness made. For a change it handed over as steps, it says to put the old value back by hand.

## Kill switches

| Command | Stops |
|---|---|
| `proactive-harness switch writes off` | every write (the global lock) |
| "stop all" in a DM, from someone in `stop_all_by` | the same: turns `writes` off and records who did it |
| `proactive-harness kill system:meta` | writes to one system |
| `proactive-harness kill agent:marketing` | that agent's messages and its writes |
| `proactive-harness kill pings` | every agent's messages |
| `proactive-harness kill all` | every message and every write |

Add `--on` to undo a kill: `proactive-harness kill all --on`. Every switch change is audited.
