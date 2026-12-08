#!/usr/bin/env python3
"""CLI entrypoint for Long Tail DD Agent.

Usage:
    python main.py <ticker|coin_id|solana_mint_address> [--days 30] [--out examples/]
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

from ddagent.agent import run_due_diligence
from ddagent.memo import write_memo


def _slugify(value: str) -> str:
    """Convert token identifier into a safe lowercase filename slug."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:40] or "token"


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Long Tail DD Agent — Autonomous Solana token due-diligence memo generator."
    )
    parser.add_argument(
        "query",
        help="Token ticker, CoinGecko coin_id, or Solana mint address (e.g. bonk or DezXAZ8z...)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Price history window in days (default: 30)",
    )
    parser.add_argument(
        "--out",
        default="examples",
        help="Output directory for saved Markdown memo (default: examples/)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run due diligence, print Markdown memo to stdout, and save it to --out."""
    if load_dotenv is not None:
        load_dotenv(override=False)

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.days <= 0:
        print("Error: --days harus lebih besar dari 0.", file=sys.stderr)
        return 2

    try:
        bundle = run_due_diligence(args.query, days=args.days)
        memo = write_memo(bundle)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    token = bundle.get("token") or {}
    slug_base = token.get("coin_id") or token.get("symbol") or args.query
    slug = _slugify(str(slug_base))
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out_path = out_dir / f"memo-{slug}-{stamp}.md"
    out_path.write_text(memo, encoding="utf-8")

    print(memo)
    print(f"[ddagent] Memo tersimpan ke: {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
