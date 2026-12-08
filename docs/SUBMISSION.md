# Submission — Long Tail: AI Agents with CoinGecko Data

> **DRAFT — prepared 8 Dec 2026. NOT submitted. Final submission is the
> project owner's decision only.**

- Listing: https://superteam.fun/earn/listing/long-tail-ai-agents-with-coingecko-data/
- Hackathon page: https://superteam.fun/earn/hackathon/long-tail
- Deadline: **15 Dec 2026, 23:59 UTC** (16 Dec 07:59 WITA). Winners: 22 Dec 2026.
- Track: AI Agents.

## Links
- **GitHub repo:** https://github.com/akainuone/long-tail-dd-agent
- **Live demo page:** https://akainuone.github.io/long-tail-dd-agent/
- **Demo video (1:39, ≤3 min limit):**
  https://akainuone.github.io/long-tail-dd-agent/demo.mp4 (embedded on the
  live demo page; source file also at `demo/demo-video.mp4` in the project
  workspace and `~/workspace/long-tail-agent/demo-video.mp4`).
- Example memos: `examples/memo-bonk-20261208-2134.md`,
  `examples/memo-dogwifcoin-20261208-2134.md`

## Draft form answers (English, short)

### Project description
Long Tail DD Agent is an autonomous due-diligence agent for Solana tokens.
Given a ticker, a CoinGecko coin id, or a Solana mint address, it gathers
market, liquidity, holder and security data from the CoinGecko API and
writes a short memo in which every number is cited back to the endpoint it
came from. Deterministic risk flags and an agent-computed risk score make
the output auditable line by line — no invented figures.

### How did you use the CoinGecko API?
The agent's data layer (`ddagent/coingecko.py`) is built entirely on the
CoinGecko API. It resolves a ticker, coin id, or Solana mint address via
`/search` and `/coins/{id}`; pulls price, market cap, FDV, 24h volume and
ATH/ATL from `/coins/markets` and `/coins/{id}`; builds a 30-day price
history and volatility summary from `/coins/{id}/market_chart`; and reads
on-chain data through CoinGecko's Solana endpoints — token info (GT Score,
mint/freeze authority) via `/onchain/networks/solana/tokens/{address}/info`,
top liquidity pools via the same resource with `include=top_pools`, and
holder concentration via
`/onchain/networks/solana/tokens/{address}/top_holders` (Analyst plan).
Same-category comparables come from `/coins/markets?category=...`. Every
figure in the generated memo cites the endpoint it came from, and the memo
closes with a source list including fetch timestamps.

### How does the project use Solana?
Solana is the agent's home chain. A user can paste a raw Solana mint
address and the agent resolves and analyses that exact token. All security
and liquidity analysis is Solana-specific: SPL mint authority and freeze
authority, GT Score, the top-holder distribution of the Solana token, and
its Solana DEX pools (Orca, Meteora, Raydium, …). Resolution is
chain-aware: an ambiguous name such as "dogwifhat" resolves to the Solana
coin (`dogwifcoin`, mint `EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm`)
rather than a same-named token on another chain.

## Requirements checklist (Builder Kit + CoinGecko reminder email)
- [x] Project built during the hackathon window (from 1 Dec 2026).
- [x] CoinGecko API data is a core part of the product.
- [x] Project uses Solana (onchain data via CoinGecko's Solana endpoints).
- [x] Working build (not a reskinned reference recipe).
- [x] README: setup steps, `.env.example`, "How Coingecko API is used",
      "How Solana is used", screenshots (4, in `docs/images/`).
- [x] CoinGecko attribution wherever data is shown.
- [x] Agent-computed scores/labels declared as the agent's own, not
      CoinGecko's (stated in README and in every memo).
- [x] No API key committed anywhere (secret-scanned before every push).
- [x] Public GitHub repo + live demo page (GitHub Pages from `docs/`).
- [x] Demo video (max 3 minutes) — 99.1s, narrated, QC passed (no API key
      in any frame).
- [ ] FINAL SUBMIT — owner's decision only. Do not submit without his word.
