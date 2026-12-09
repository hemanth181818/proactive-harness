"""The safe first live test for Meta/Google writes: ask the platform to CHECK one change without making it.

  <fast venv python> watchers\\ads_write_check.py meta.ad.pause <ad id>
  <fast venv python> watchers\\ads_write_check.py google_ads.campaign.budget <campaign id> <new ₹/day>

Meta: execution_options=["validate_only"]; Google: validateOnly=true. Nothing changes on the platform and nothing is
written to the ledger. Prints only "valid" or the plain refusal reason (never a token, id in full or response body).
Run it only with Tara's yes (see SETUP-ADS.md, "First live test").
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proactive_harness import adapters as A  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    typ, oid = argv[0], argv[1]
    env = A.read_env(os.environ.get("PROACTIVE_HARNESS_ADS_ENV") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "secrets", "ads.env"))
    action = {"type": typ, "params": {"id": oid}}
    if len(argv) > 2:
        action["params"]["to"] = float(argv[2])
    if typ.startswith("meta."):
        ad = A.Meta(env.get("META_ACCESS_TOKEN", ""), (env.get("META_ACCOUNT_IDS") or "").split(","), validate_only=True)
    elif typ.startswith("google_ads."):
        ad = A.GoogleAds(env, validate_only=True)
    else:
        print("only meta.* and google_ads.* actions")
        return 2
    try:
        before = ad.read(action)
        ad.write(action)
        print(f"valid: {typ} on {before.get('name')!r} would be accepted (nothing changed)")
        return 0
    except A.AdapterError as e:
        print(f"refused: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
