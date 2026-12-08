# Long Tail DD Agent

An autonomous **token due-diligence agent** for Solana tokens, built for the
**Long Tail: AI Agents with Coingecko Data** track (Superteam Earn × CoinGecko).

Give it a ticker, a CoinGecko coin id, or a Solana mint address. The agent
gathers price history, market data, liquidity, holder concentration, security
flags and same-category comparables from the CoinGecko API, then writes a short
due-diligence memo in which **every number is cited back to the API endpoint it
came from** — grounded in data, never invented.

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env   # optional: add your CoinGecko API key
python main.py bonk
python main.py DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 --days 30
```

The memo is printed to stdout and saved as a Markdown file under `examples/`.
It runs without any API key (public rate limits apply); an Analyst key unlocks
holder data and higher limits.

## Setup

1. Python 3.10+.
2. `pip install -r requirements.txt`
3. Optional: claim the free CoinGecko Analyst key from the Long Tail hackathon
   access form and put it in `.env` (see `.env.example`). Never commit `.env`.

## How Coingecko API is used

The agent's data layer (`ddagent/coingecko.py`) calls:

| Purpose | Endpoint |
|---|---|
| Resolve ticker / id / mint address | `/search`, `/coins/{id}` |
| Price, market cap, FDV, volume, ATH/ATL | `/coins/markets`, `/coins/{id}` |
| Price history & volatility summary | `/coins/{id}/market_chart` |
| GT Score, mint/freeze authority, holders | `/onchain/networks/solana/tokens/{address}/info` |
| Liquidity (top pools) | `/onchain/networks/solana/tokens/{address}` (`include=top_pools`) |
| Holder concentration | `/onchain/networks/solana/tokens/{address}/top_holders` (Analyst+) |
| Same-category comparables | `/coins/markets?category=...` |

Every figure in the generated memo carries a source citation, and the memo
ends with a source list (endpoint + fetch timestamp).

## How Solana is used

- Input can be a **Solana mint address**; the agent resolves and analyses it
  through CoinGecko's Solana onchain endpoints (`/onchain/networks/solana/...`).
- Security analysis uses Solana-specific signals: mint authority, freeze
  authority, GT Score and holder distribution of the Solana token.
- Liquidity is measured from the token's Solana DEX pools.

## Notes

- Any risk score, label or conclusion in the memo is computed by this agent —
  it is **not** a CoinGecko field, and the memo says so.
- Data: CoinGecko API (attribution per the CoinGecko brand guide).

## Screenshots

Running the agent on **BONK** — identity, Solana mint address and market data,
each figure cited to its CoinGecko endpoint:

![BONK run](docs/images/demo-bonk.png)

Resolving **dogwifhat**: the query resolves to the Solana coin `dogwifcoin`
(not the Ethereum namesake) — GT Score 84, top-10 holders 44.86%, agent risk
score 30/100:

![dogwifhat run](docs/images/demo-dogwifhat.png)

The risk section of a generated memo — deterministic risk flags with the data
basis and source endpoint for each flag:

![Memo risk section](docs/images/memo-excerpt.png)

Independent verification: `tests/verify_data.py` re-fetches raw CoinGecko data
and checks the memo's figures against it — **6/6 matched**:

![Data verification](docs/images/verify-data.png)
