"""Ads that spent over a line today with 0 orders. An any-language watcher: the harness runs this command, writes
one JSON object to its stdin and reads {"findings": [...]} from its stdout. It needs nothing from the harness's
Python package, so the same contract works from Node, Go or a shell script.

stdin:  {"agent": "marketing", "kind": "ads.no_orders", "now": "<ISO time>", "owner": "Mina",
         "thresholds": {"min_spend": 50, "red_spend": 150}}
stdout: {"findings": [{"entity", "severity", "band", "band_rank", "what", "why", "do", ...}]}

It reads data/ads_today.json (a sample). In a real install, read your ads platform or export here instead.
A non-zero exit or invalid JSON makes the harness skip this kind for the run; nothing is resolved by mistake.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)


def currency():
    try:
        with open(os.path.join(BASE, "harness.json"), encoding="utf-8") as f:
            return json.load(f).get("currency") or "$"
    except (OSError, ValueError):
        return "$"


def money(v, cur):
    return f"{cur}{v:,.0f}"


def findings(rows, min_spend, red_spend, cur):
    out = []
    for r in rows:
        if r["orders"] or r["spend"] < min_spend:
            continue
        red = r["spend"] >= red_spend
        system = r["platform"]
        what_is = "ad" if r["level"] == "ad" else "campaign"
        pause = f"{system}.{'ad' if r['level'] == 'ad' else 'campaign'}.pause"
        where = "Meta" if system == "meta" else "Google Ads"
        out.append({
            "entity": f"{system}:{r['id']}",
            "severity": "red" if red else "amber",
            "band": "over_red" if red else "over_line",
            "band_rank": 2 if red else 1,
            "summary": f"{r['name']}: {money(r['spend'], cur)} spent today, {r['clicks']} clicks, 0 orders",
            "what": f"The {where} {what_is} {r['name']} spent {money(r['spend'], cur)} today with 0 orders.",
            "why": f"It got {r['clicks']} clicks; your line is {money(min_spend, cur)} spent with no order.",
            "do": f"Pause the {what_is} for today",
            "metric": "spend_no_orders", "value": r["spend"], "direction": "up_bad",
            "evidence": f"Spend today: {money(r['spend'], cur)}.\nClicks: {r['clicks']}.\nOrders: 0.\nCampaign: {r['campaign']}.",
            "steps": f"Open {where} and find {r['name']}.\nSet it to paused.\nCheck tomorrow whether orders came in late.",
            "line": f"{where} {what_is} {r['name']} spent {money(r['spend'], cur)} today, 0 orders. Pause it.",
            "deadline": True,
            "remind": f"{where} {what_is} {r['name']} is at {money(r['spend'], cur)} today with 0 orders. Pause it?",
            "esc": f"{where} {what_is} {r['name']} keeps spending with 0 orders today.",
            "closed": f"Closed: {where} {what_is} {r['name']} has an order now, or stopped spending.",
            "attach": {"link": r["link"], "title": r["name"]},
            "tv": {"min_spend": r["spend"]},
            "action": {"type": pause, "label": r["name"], "params": {"id": r["id"], "name": r["name"], "status": "PAUSED"}},
        })
    out.sort(key=lambda f: -f["value"])  # most money first
    return out


def main():
    payload = json.loads(sys.stdin.read() or "{}")
    t = payload.get("thresholds") or {}
    with open(os.path.join(BASE, "data", "ads_today.json"), encoding="utf-8") as f:
        rows = json.load(f)["rows"]
    found = findings(rows, float(t.get("min_spend") or 50), float(t.get("red_spend") or 150), currency())
    json.dump({"findings": found}, sys.stdout)


if __name__ == "__main__":
    main()
