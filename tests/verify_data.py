#!/usr/bin/env python3
"""Independent data verification for Long Tail DD Agent memos.

Fetches RAW CoinGecko data for a coin id directly (no agent code involved),
then checks that the key figures appear in a generated memo file.
Used by the coordinator (Manyun) to verify Rakit's agent output is grounded.

Usage:
    python tests/verify_data.py --coin bonk --memo examples/memo-bonk-....md
Env: COINGECKO_API_KEY / COINGECKO_API_TIER (same contract as the agent).
"""
import argparse
import json
import os
import re
import sys

import requests

BASES = {
    "pro": ("https://pro-api.coingecko.com/api/v3", "x-cg-pro-api-key"),
    "demo": ("https://api.coingecko.com/api/v3", "x-cg-demo-api-key"),
}


def fetch(coin_id: str) -> dict:
    tier = os.environ.get("COINGECKO_API_TIER", "demo")
    base, header = BASES.get(tier, BASES["demo"])
    key = os.environ.get("COINGECKO_API_KEY", "")
    headers = {header: key} if key else {}
    out = {}
    r = requests.get(
        f"{base}/coins/markets",
        params={"vs_currency": "usd", "ids": coin_id},
        headers=headers, timeout=25,
    )
    r.raise_for_status()
    out["market"] = r.json()[0]
    r = requests.get(
        f"{base}/coins/{coin_id}",
        params={"localization": "false", "tickers": "false",
                "community_data": "false", "developer_data": "false"},
        headers=headers, timeout=25,
    )
    r.raise_for_status()
    out["coin"] = r.json()
    return out


def variants(value) -> list:
    """String variants a memo might use for a raw numeric value."""
    if value is None:
        return []
    v = float(value)
    cands = {
        f"{v:,.2f}", f"{v:.2f}", f"{v:,.4f}", f"{v:.4f}",
        f"{v:,.0f}", f"{v:.0f}", f"{v:g}",
        f"{v*100:.2f}",  # percent forms
    }
    return [c for c in cands if c]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coin", required=True)
    ap.add_argument("--memo", required=True)
    args = ap.parse_args()

    raw = fetch(args.coin)
    memo = open(args.memo, encoding="utf-8").read()
    m = raw["market"]
    checks = {
        "current_price_usd": m.get("current_price"),
        "market_cap_usd": m.get("market_cap"),
        "total_volume_24h_usd": m.get("total_volume"),
        "price_change_24h_pct": m.get("price_change_percentage_24h"),
        "ath_usd": m.get("ath"),
        "atl_usd": m.get("atl"),
    }
    print(f"RAW (independent fetch) for {args.coin}:")
    print(json.dumps(checks, indent=2))
    ok, miss = 0, []
    for label, val in checks.items():
        hit = any(c in memo for c in variants(val))
        print(f"  [{'OK ' if hit else 'MISS'}] {label} = {val}")
        ok += hit
        if not hit:
            miss.append(label)
    print(f"RESULT: {ok}/{len(checks)} figures found in memo")
    if miss:
        print("MISSING:", ", ".join(miss))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
