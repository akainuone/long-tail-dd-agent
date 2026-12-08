"""CoinGecko API client covering standard market data and Solana onchain endpoints."""

from __future__ import annotations

import math
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

import requests

PRO_BASE_URL = "https://pro-api.coingecko.com/api/v3"
DEMO_BASE_URL = "https://api.coingecko.com/api/v3"

# Base58 Solana mint address pattern (32-44 chars, excludes 0, O, I, l).
_SOLANA_ADDR_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


class CoinGeckoAPIError(Exception):
    """Raised when a CoinGecko API request fails."""

    def __init__(self, message: str, status_code: Optional[int] = None, endpoint: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint


class TierLockedError(CoinGeckoAPIError):
    """Raised when an endpoint requires an API key or higher CoinGecko tier (401/403)."""


def _to_float(val: Any) -> Optional[float]:
    """Safely parse numeric strings/values to float, returning None if invalid."""
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _to_int(val: Any) -> Optional[int]:
    """Safely parse integer-like values, returning None if invalid."""
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def is_solana_address(value: str) -> bool:
    """Return True if value looks like a Solana Base58 mint/contract address."""
    return bool(_SOLANA_ADDR_RE.match(value.strip()))


class CoinGeckoClient:
    """Thin structured client for CoinGecko v3 + Solana onchain endpoints.

    All methods return structured raw data (never pre-formatted prose).
    Supports Pro/Analyst tier, Demo tier, and keyless public mode.
    """

    def __init__(self, api_key: Optional[str] = None, tier: str = "demo", timeout: int = 20):
        """Initialize the client with optional API key and tier ('pro' or 'demo')."""
        self.api_key = (api_key or "").strip() or None
        normalized_tier = (tier or "demo").strip().lower()
        self.tier = normalized_tier if normalized_tier in ("pro", "demo") else "demo"
        self.timeout = timeout

        if self.tier == "pro" and self.api_key:
            self.base_url = PRO_BASE_URL
            self._headers = {
                "accept": "application/json",
                "x-cg-pro-api-key": self.api_key,
            }
            self.effective_mode = "pro"
        elif self.api_key:
            self.base_url = DEMO_BASE_URL
            self._headers = {
                "accept": "application/json",
                "x-cg-demo-api-key": self.api_key,
            }
            self.effective_mode = "demo"
        else:
            self.base_url = DEMO_BASE_URL
            self._headers = {"accept": "application/json"}
            self.effective_mode = "public"

        self._session = requests.Session()
        self._session.headers.update(self._headers)
        self._coin_cache: dict[str, dict[str, Any]] = {}
        self._categories_cache: Optional[list[dict[str, Any]]] = None
        self.last_top_holders_note: Optional[str] = None
        self.last_top_holders_updated_at: Optional[str] = None
        self.last_token_total_reserve_usd: Optional[float] = None

    def _get(self, path: str, params: Optional[dict[str, Any]] = None) -> Any:
        """Perform HTTP GET with 20s timeout and one retry on 429/5xx or transient errors."""
        url = f"{self.base_url}{path}"
        last_exc: Optional[Exception] = None

        for attempt in range(2):
            try:
                resp = self._session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                raise CoinGeckoAPIError(
                    f"Network error calling {path}: {exc}",
                    status_code=None,
                    endpoint=path,
                ) from exc

            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError as exc:
                    raise CoinGeckoAPIError(
                        f"Invalid JSON from {path}",
                        status_code=resp.status_code,
                        endpoint=path,
                    ) from exc

            if resp.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                retry_after = resp.headers.get("Retry-After")
                delay = 3.0 if resp.status_code == 429 else 2.0
                if retry_after:
                    try:
                        delay = min(max(float(retry_after), 1.0), 10.0)
                    except ValueError:
                        pass
                time.sleep(delay)
                continue

            err_msg = self._extract_error_message(resp)
            if resp.status_code in (401, 403):
                raise TierLockedError(
                    f"HTTP {resp.status_code} on {path}: {err_msg}",
                    status_code=resp.status_code,
                    endpoint=path,
                )
            raise CoinGeckoAPIError(
                f"HTTP {resp.status_code} on {path}: {err_msg}",
                status_code=resp.status_code,
                endpoint=path,
            )

        raise CoinGeckoAPIError(
            f"Request failed for {path}: {last_exc}",
            status_code=None,
            endpoint=path,
        )

    @staticmethod
    def _extract_error_message(resp: requests.Response) -> str:
        """Extract concise API error message from a non-200 response."""
        try:
            body = resp.json()
            if isinstance(body, dict):
                status = body.get("status")
                if isinstance(status, dict) and status.get("error_message"):
                    return str(status["error_message"])
                if body.get("error"):
                    return str(body["error"])
                errors = body.get("errors")
                if isinstance(errors, list) and errors:
                    first = errors[0]
                    if isinstance(first, dict):
                        return str(first.get("title") or first.get("detail") or first)
                    return str(first)
        except ValueError:
            pass
        return (resp.text or resp.reason or "Unknown error").strip()[:200]

    def _fetch_coin_detail(self, coin_id: str) -> dict[str, Any]:
        """Fetch /coins/{id} with minimal bloat and cache within the client instance."""
        if coin_id in self._coin_cache:
            return self._coin_cache[coin_id]
        data = self._get(
            f"/coins/{coin_id}",
            params={
                "localization": "false",
                "tickers": "false",
                "community_data": "false",
                "developer_data": "false",
            },
        )
        self._coin_cache[coin_id] = data
        return data

    @staticmethod
    def _extract_solana_address(coin_detail: dict[str, Any]) -> Optional[str]:
        """Extract Solana contract/mint address from a /coins/{id} payload."""
        if coin_detail.get("asset_platform_id") == "solana" and coin_detail.get("contract_address"):
            return str(coin_detail["contract_address"]).strip()
        platforms = coin_detail.get("platforms") or {}
        if isinstance(platforms, dict) and platforms.get("solana"):
            return str(platforms["solana"]).strip()
        detail_platforms = coin_detail.get("detail_platforms") or {}
        if isinstance(detail_platforms, dict):
            sol_info = detail_platforms.get("solana")
            if isinstance(sol_info, dict) and sol_info.get("contract_address"):
                return str(sol_info["contract_address"]).strip()
        return None

    def resolve(self, query: str) -> dict[str, Any]:
        """Resolve a ticker, CoinGecko coin_id, or Solana mint address to token identity."""
        q = query.strip()
        if not q:
            raise ValueError("Query must not be empty.")

        # Case 1: Solana mint address
        if is_solana_address(q):
            return self._resolve_solana_address(q)

        # Case 2: Ticker, name, or coin_id via /search with comparative candidate selection
        search_res = self._get("/search", params={"query": q})
        coins = search_res.get("coins") or []
        chosen, detail, endpoints_used = self._select_best_search_candidate(q, coins)

        if chosen is None:
            # Fallback: try direct /coins/{id}
            try:
                detail = self._fetch_coin_detail(q.lower())
                return {
                    "coin_id": detail.get("id"),
                    "symbol": (detail.get("symbol") or "").upper(),
                    "name": detail.get("name"),
                    "solana_address": self._extract_solana_address(detail),
                    "asset_platform_id": detail.get("asset_platform_id"),
                    "categories": detail.get("categories") or [],
                    "resolved_via": f"/coins/{q.lower()}",
                }
            except CoinGeckoAPIError as exc:
                raise ValueError(f"Token '{q}' tidak ditemukan di CoinGecko.") from exc

        coin_id = chosen["id"]
        solana_address: Optional[str] = None
        asset_platform_id: Optional[str] = None
        categories: list[str] = []
        if detail is not None:
            solana_address = self._extract_solana_address(detail)
            asset_platform_id = detail.get("asset_platform_id")
            categories = detail.get("categories") or []

        return {
            "coin_id": coin_id,
            "symbol": (chosen.get("symbol") or (detail or {}).get("symbol") or "").upper(),
            "name": chosen.get("name") or (detail or {}).get("name"),
            "solana_address": solana_address,
            "asset_platform_id": asset_platform_id,
            "categories": categories,
            "resolved_via": ", ".join(endpoints_used),
        }

    def _resolve_solana_address(self, address: str) -> dict[str, Any]:
        """Resolve a Solana mint address via onchain token info and/or /coins/solana/contract."""
        onchain_attrs: Optional[dict[str, Any]] = None
        resolved_endpoints: list[str] = []

        try:
            onchain_raw = self._get(f"/onchain/networks/solana/tokens/{address}/info")
            onchain_attrs = (onchain_raw.get("data") or {}).get("attributes") or {}
            resolved_endpoints.append(f"/onchain/networks/solana/tokens/{address}/info")
        except CoinGeckoAPIError:
            onchain_attrs = None

        coin_id = (onchain_attrs or {}).get("coingecko_coin_id")
        symbol = (onchain_attrs or {}).get("symbol")
        name = (onchain_attrs or {}).get("name")
        categories: list[str] = []
        asset_platform_id: Optional[str] = "solana"

        # Enrich or fallback via /coins/solana/contract/{address}
        if not coin_id:
            try:
                contract_detail = self._get(
                    f"/coins/solana/contract/{address}",
                    params={
                        "localization": "false",
                        "tickers": "false",
                        "community_data": "false",
                        "developer_data": "false",
                    },
                )
                coin_id = contract_detail.get("id")
                symbol = symbol or contract_detail.get("symbol")
                name = name or contract_detail.get("name")
                categories = contract_detail.get("categories") or []
                asset_platform_id = contract_detail.get("asset_platform_id") or "solana"
                if coin_id:
                    self._coin_cache[coin_id] = contract_detail
                resolved_endpoints.append(f"/coins/solana/contract/{address}")
            except CoinGeckoAPIError:
                pass
        else:
            try:
                detail = self._fetch_coin_detail(coin_id)
                categories = detail.get("categories") or []
                asset_platform_id = detail.get("asset_platform_id") or "solana"
                symbol = detail.get("symbol") or symbol
                name = detail.get("name") or name
                resolved_endpoints.append(f"/coins/{coin_id}")
            except CoinGeckoAPIError:
                pass

        if not coin_id and not onchain_attrs:
            raise ValueError(
                f"Alamat Solana '{address}' tidak dapat di-resolve (onchain & contract endpoint gagal)."
            )

        return {
            "coin_id": coin_id,
            "symbol": (symbol or "").upper() or None,
            "name": name,
            "solana_address": address,
            "asset_platform_id": asset_platform_id,
            "categories": categories,
            "resolved_via": ", ".join(resolved_endpoints),
        }

    @staticmethod
    def _collect_search_candidates(
        query: str,
        coins: list[dict[str, Any]],
        max_candidates: int = 6,
    ) -> list[dict[str, Any]]:
        """Collect matching /search candidates (exact id/symbol/name match, else all), ranked."""
        if not coins:
            return []
        q_low = query.strip().lower()

        def rank_key(pair: tuple[int, dict[str, Any]]) -> tuple[int, int]:
            idx, item = pair
            rank = _to_int(item.get("market_cap_rank"))
            return (rank if rank and rank > 0 else 10**9, idx)

        seen_ids: set[str] = set()
        exact_matches: list[dict[str, Any]] = []
        unique_coins: list[dict[str, Any]] = []

        for coin in coins:
            cid = str(coin.get("id") or "").strip()
            if not cid or cid in seen_ids:
                continue
            seen_ids.add(cid)
            unique_coins.append(coin)

            cid_low = cid.lower()
            sym_low = str(coin.get("symbol") or "").strip().lower()
            name_low = str(coin.get("name") or "").strip().lower()
            if cid_low == q_low or sym_low == q_low or name_low == q_low:
                exact_matches.append(coin)

        pool = exact_matches if exact_matches else unique_coins
        ranked = [c for _, c in sorted(enumerate(pool), key=rank_key)]
        return ranked[:max_candidates]

    def _select_best_search_candidate(
        self,
        query: str,
        coins: list[dict[str, Any]],
    ) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]], list[str]]:
        """Compare /search candidates and pick by: (1) Solana contract address, (2) largest market cap / best rank."""
        max_cands = 4 if self.effective_mode == "public" else 6
        candidates = self._collect_search_candidates(query, coins, max_candidates=max_cands)
        if not candidates:
            return (None, None, [])

        endpoints_used: list[str] = ["/search"]

        # Single candidate: fetch /coins/{id} directly without extra comparison calls.
        if len(candidates) == 1:
            chosen = candidates[0]
            cid = chosen["id"]
            detail: Optional[dict[str, Any]] = None
            try:
                detail = self._fetch_coin_detail(cid)
                endpoints_used.append(f"/coins/{cid}")
            except CoinGeckoAPIError:
                detail = None
            return (chosen, detail, endpoints_used)

        # Multiple candidates: fetch comparative market caps via one /coins/markets batch call.
        markets_by_id: dict[str, dict[str, Any]] = {}
        ids_param = ",".join(c["id"] for c in candidates if c.get("id"))
        if ids_param:
            try:
                market_items = self._get(
                    "/coins/markets",
                    params={"vs_currency": "usd", "ids": ids_param},
                )
                if isinstance(market_items, list):
                    for item in market_items:
                        if isinstance(item, dict) and item.get("id"):
                            markets_by_id[str(item["id"])] = item
                    endpoints_used.append("/coins/markets")
            except CoinGeckoAPIError:
                markets_by_id = {}

        def _pre_sort_key(pair: tuple[int, dict[str, Any]]) -> tuple[int, float, int, int]:
            idx, cand = pair
            cid = str(cand.get("id") or "")
            m = markets_by_id.get(cid) or {}
            mcap = _to_float(m.get("market_cap"))
            rank = _to_int(m.get("market_cap_rank")) or _to_int(cand.get("market_cap_rank"))
            has_pos_mcap = 0 if (mcap is not None and mcap > 0) else 1
            return (
                has_pos_mcap,
                -(mcap or 0.0),
                rank if (rank and rank > 0) else 10**9,
                idx,
            )

        ordered = [c for _, c in sorted(enumerate(candidates), key=_pre_sort_key)]

        # Evaluate Solana platform/contract status via /coins/{id}.
        # Priority: (1) Native Solana contract address (asset_platform_id == 'solana' with address),
        #           (2) Largest market cap, then best (lowest positive) market_cap_rank.
        best_tuple: Optional[
            tuple[tuple[int, int, float, int, int], dict[str, Any], Optional[dict[str, Any]]]
        ] = None

        for idx, cand in enumerate(ordered):
            cid = str(cand.get("id") or "")
            m = markets_by_id.get(cid) or {}
            mcap = _to_float(m.get("market_cap"))
            rank = _to_int(m.get("market_cap_rank")) or _to_int(cand.get("market_cap_rank"))

            detail = None
            try:
                if idx > 0 and self.effective_mode == "public":
                    time.sleep(0.5)
                detail = self._fetch_coin_detail(cid)
            except CoinGeckoAPIError:
                detail = None

            sol_addr = self._extract_solana_address(detail) if detail else None
            platform_id = str((detail or {}).get("asset_platform_id") or "").strip().lower()
            if detail:
                if mcap is None:
                    mcap = _to_float(
                        ((detail.get("market_data") or {}).get("market_cap") or {}).get("usd")
                    )
                if not rank:
                    rank = _to_int(detail.get("market_cap_rank"))

            # Priority (1): Native Solana token (asset_platform_id == 'solana' with Solana contract address).
            # Priority (2): Largest market cap, then best (lowest positive) market_cap_rank.
            is_solana_candidate = platform_id == "solana" and bool(sol_addr)
            has_pos_mcap = 0 if (mcap is not None and mcap > 0) else 1
            score_key = (
                0 if is_solana_candidate else 1,
                has_pos_mcap,
                -(mcap or 0.0),
                rank if (rank and rank > 0) else 10**9,
                idx,
            )

            if best_tuple is None or score_key < best_tuple[0]:
                best_tuple = (score_key, cand, detail)

            # Safe early-stop: native Solana with positive market cap from batch /coins/markets
            # cannot be beaten by any remaining lower-market-cap candidate in `ordered`.
            if is_solana_candidate and cid in markets_by_id and mcap is not None and mcap > 0:
                break

        assert best_tuple is not None
        _, chosen, chosen_detail = best_tuple
        if chosen_detail is not None:
            endpoints_used.append(f"/coins/{chosen['id']}")
        return (chosen, chosen_detail, endpoints_used)

    def market_data(self, coin_id: str) -> dict[str, Any]:
        """Fetch full market snapshot from /coins/markets and /coins/{id}."""
        markets_list = self._get(
            "/coins/markets",
            params={"vs_currency": "usd", "ids": coin_id},
        )
        m = markets_list[0] if isinstance(markets_list, list) and markets_list else {}

        detail: dict[str, Any] = {}
        try:
            detail = self._fetch_coin_detail(coin_id)
        except CoinGeckoAPIError:
            detail = {}

        md = detail.get("market_data") or {}
        links = detail.get("links") or {}
        homepages = [h for h in (links.get("homepage") or []) if h]

        current_price = _to_float(m.get("current_price"))
        if current_price is None:
            current_price = _to_float((md.get("current_price") or {}).get("usd"))

        market_cap = _to_float(m.get("market_cap"))
        if market_cap is None:
            market_cap = _to_float((md.get("market_cap") or {}).get("usd"))

        fdv = _to_float(m.get("fully_diluted_valuation"))
        if fdv is None:
            fdv = _to_float((md.get("fully_diluted_valuation") or {}).get("usd"))

        total_volume = _to_float(m.get("total_volume"))
        if total_volume is None:
            total_volume = _to_float((md.get("total_volume") or {}).get("usd"))

        ath = _to_float(m.get("ath"))
        if ath is None:
            ath = _to_float((md.get("ath") or {}).get("usd"))

        atl = _to_float(m.get("atl"))
        if atl is None:
            atl = _to_float((md.get("atl") or {}).get("usd"))

        return {
            "coin_id": m.get("id") or detail.get("id") or coin_id,
            "symbol": (m.get("symbol") or detail.get("symbol") or "").upper(),
            "name": m.get("name") or detail.get("name"),
            "current_price_usd": current_price,
            "market_cap_usd": market_cap,
            "market_cap_rank": _to_int(m.get("market_cap_rank") or detail.get("market_cap_rank")),
            "fully_diluted_valuation_usd": fdv,
            "total_volume_24h_usd": total_volume,
            "high_24h_usd": _to_float(m.get("high_24h")),
            "low_24h_usd": _to_float(m.get("low_24h")),
            "price_change_percentage_24h": _to_float(
                m.get("price_change_percentage_24h")
                if m.get("price_change_percentage_24h") is not None
                else md.get("price_change_percentage_24h")
            ),
            "price_change_percentage_7d": _to_float(md.get("price_change_percentage_7d")),
            "price_change_percentage_30d": _to_float(md.get("price_change_percentage_30d")),
            "ath_usd": ath,
            "ath_change_percentage": _to_float(
                m.get("ath_change_percentage")
                if m.get("ath_change_percentage") is not None
                else (md.get("ath_change_percentage") or {}).get("usd")
            ),
            "ath_date": m.get("ath_date") or (md.get("ath_date") or {}).get("usd"),
            "atl_usd": atl,
            "atl_change_percentage": _to_float(
                m.get("atl_change_percentage")
                if m.get("atl_change_percentage") is not None
                else (md.get("atl_change_percentage") or {}).get("usd")
            ),
            "atl_date": m.get("atl_date") or (md.get("atl_date") or {}).get("usd"),
            "circulating_supply": _to_float(
                m.get("circulating_supply")
                if m.get("circulating_supply") is not None
                else md.get("circulating_supply")
            ),
            "total_supply": _to_float(
                m.get("total_supply")
                if m.get("total_supply") is not None
                else md.get("total_supply")
            ),
            "max_supply": _to_float(
                m.get("max_supply")
                if m.get("max_supply") is not None
                else md.get("max_supply")
            ),
            "categories": detail.get("categories") or [],
            "genesis_date": detail.get("genesis_date"),
            "homepage": homepages[0] if homepages else None,
            "last_updated": m.get("last_updated") or detail.get("last_updated"),
        }

    def price_history(self, coin_id: str, days: int = 30) -> dict[str, Any]:
        """Fetch /coins/{id}/market_chart and compute raw return/volatility summary."""
        raw = self._get(
            f"/coins/{coin_id}/market_chart",
            params={"vs_currency": "usd", "days": days},
        )
        prices = raw.get("prices") or []
        volumes = raw.get("total_volumes") or []

        valid_prices = [
            (int(ts), float(p))
            for ts, p in prices
            if ts is not None and p is not None and float(p) > 0
        ]
        if not valid_prices:
            return {
                "days": days,
                "data_points": 0,
                "start_price_usd": None,
                "end_price_usd": None,
                "change_pct": None,
                "high_usd": None,
                "low_usd": None,
                "drawdown_from_high_pct": None,
                "daily_volatility_pct": None,
                "avg_volume_usd": None,
            }

        start_ts, start_price = valid_prices[0]
        end_ts, end_price = valid_prices[-1]
        price_vals = [p for _, p in valid_prices]
        high_val = max(price_vals)
        low_val = min(price_vals)
        change_pct = ((end_price - start_price) / start_price) * 100.0
        drawdown_pct = ((end_price - high_val) / high_val) * 100.0 if high_val > 0 else None

        # Resample to daily closes (last price per UTC day) for clean daily volatility.
        daily_close: dict[str, float] = {}
        for ts_ms, price in valid_prices:
            day_key = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            daily_close[day_key] = price
        daily_series = list(daily_close.values())

        daily_vol_pct: Optional[float] = None
        if len(daily_series) >= 3:
            rets = [
                (daily_series[i] - daily_series[i - 1]) / daily_series[i - 1]
                for i in range(1, len(daily_series))
                if daily_series[i - 1] > 0
            ]
            if len(rets) >= 2:
                mean_r = sum(rets) / len(rets)
                var_r = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
                daily_vol_pct = math.sqrt(var_r) * 100.0

        vol_vals = [float(v) for _, v in volumes if v is not None and float(v) >= 0]
        avg_vol = (sum(vol_vals) / len(vol_vals)) if vol_vals else None

        return {
            "days": days,
            "data_points": len(valid_prices),
            "daily_points": len(daily_series),
            "start_date": datetime.fromtimestamp(start_ts / 1000.0, tz=timezone.utc).isoformat(),
            "end_date": datetime.fromtimestamp(end_ts / 1000.0, tz=timezone.utc).isoformat(),
            "start_price_usd": start_price,
            "end_price_usd": end_price,
            "change_pct": change_pct,
            "high_usd": high_val,
            "low_usd": low_val,
            "drawdown_from_high_pct": drawdown_pct,
            "daily_volatility_pct": daily_vol_pct,
            "avg_volume_usd": avg_vol,
        }

    def token_info_onchain(self, address: str) -> dict[str, Any]:
        """Fetch Solana onchain token metadata, GT Score, authorities, and holder summary."""
        raw = self._get(f"/onchain/networks/solana/tokens/{address}/info")
        attrs = (raw.get("data") or {}).get("attributes") or {}
        holders_obj = attrs.get("holders") or {}
        dist_raw = holders_obj.get("distribution_percentage") or {}
        distribution = {k: _to_float(v) for k, v in dist_raw.items()} if isinstance(dist_raw, dict) else {}

        return {
            "address": attrs.get("address") or address,
            "name": attrs.get("name"),
            "symbol": attrs.get("symbol"),
            "decimals": _to_int(attrs.get("decimals")),
            "coingecko_coin_id": attrs.get("coingecko_coin_id"),
            "gt_score": _to_float(attrs.get("gt_score")),
            "gt_score_details": attrs.get("gt_score_details") or {},
            "gt_verified": attrs.get("gt_verified"),
            "mint_authority": attrs.get("mint_authority"),
            "freeze_authority": attrs.get("freeze_authority"),
            "is_honeypot": attrs.get("is_honeypot"),
            "is_nsfw": attrs.get("is_nsfw"),
            "holders_count": _to_int(holders_obj.get("count")),
            "holders_distribution_pct": distribution,
            "holders_last_updated": holders_obj.get("last_updated"),
            "developer_address": attrs.get("developer_address"),
            "developer_holding_percentage": _to_float(attrs.get("developer_holding_percentage")),
            "websites": attrs.get("websites") or [],
            "twitter_handle": attrs.get("twitter_handle"),
            "discord_url": attrs.get("discord_url"),
            "telegram_handle": attrs.get("telegram_handle"),
        }

    def top_pools(self, address: str) -> list[dict[str, Any]]:
        """Fetch top Solana DEX pools for a token via /onchain/networks/solana/tokens/{address}."""
        raw = self._get(
            f"/onchain/networks/solana/tokens/{address}",
            params={"include": "top_pools"},
        )
        token_attrs = (raw.get("data") or {}).get("attributes") or {}
        self.last_token_total_reserve_usd = _to_float(token_attrs.get("total_reserve_in_usd"))

        included = raw.get("included") or []
        pools: list[dict[str, Any]] = []
        for item in included:
            if item.get("type") != "pool":
                continue
            attrs = item.get("attributes") or {}
            rels = item.get("relationships") or {}
            dex_id = ((rels.get("dex") or {}).get("data") or {}).get("id")
            vol_obj = attrs.get("volume_usd") or {}
            txns_h24 = (attrs.get("transactions") or {}).get("h24") or {}
            pct_obj = attrs.get("price_change_percentage") or {}

            pools.append(
                {
                    "pool_address": attrs.get("address"),
                    "name": attrs.get("name"),
                    "dex": dex_id,
                    "reserve_in_usd": _to_float(attrs.get("reserve_in_usd")),
                    "volume_24h_usd": _to_float(vol_obj.get("h24")),
                    "price_usd": _to_float(attrs.get("token_price_usd") or attrs.get("base_token_price_usd")),
                    "price_change_24h_pct": _to_float(pct_obj.get("h24")),
                    "txns_24h_buys": _to_int(txns_h24.get("buys")),
                    "txns_24h_sells": _to_int(txns_h24.get("sells")),
                    "unique_traders_24h": _to_int(txns_h24.get("unique_traders")),
                    "pool_created_at": attrs.get("pool_created_at"),
                }
            )

        pools.sort(key=lambda p: p.get("reserve_in_usd") or 0.0, reverse=True)
        return pools

    def top_holders(self, address: str) -> Optional[list[dict[str, Any]]]:
        """Fetch Solana token top holders (Analyst+ tier). Returns None with note on 401/403."""
        self.last_top_holders_note = None
        self.last_top_holders_updated_at = None
        try:
            raw = self._get(f"/onchain/networks/solana/tokens/{address}/top_holders")
        except TierLockedError as exc:
            self.last_top_holders_note = (
                f"Endpoint top_holders terkunci pada tier '{self.effective_mode}' "
                f"(HTTP {exc.status_code}); memerlukan CoinGecko Analyst/Pro API key."
            )
            return None

        attrs = (raw.get("data") or {}).get("attributes") or {}
        self.last_top_holders_updated_at = attrs.get("last_updated_at")
        raw_holders = attrs.get("holders") or []

        holders: list[dict[str, Any]] = []
        for idx, h in enumerate(raw_holders, start=1):
            holders.append(
                {
                    "rank": _to_int(h.get("rank")) or idx,
                    "address": h.get("address"),
                    "label": h.get("label"),
                    "amount": _to_float(h.get("amount")),
                    "percentage": _to_float(h.get("percentage")),
                    "value_usd": _to_float(h.get("value")),
                }
            )
        return holders

    def _resolve_category_id(self, category: Optional[str]) -> tuple[str, str]:
        """Map a category display name or slug to (category_id, category_name)."""
        if not category:
            return ("solana-ecosystem", "Solana Ecosystem")

        target = category.strip()
        target_low = target.lower()

        if self._categories_cache is None:
            try:
                cats = self._get("/coins/categories/list")
                if isinstance(cats, list):
                    self._categories_cache = cats
            except CoinGeckoAPIError:
                self._categories_cache = []

        for item in self._categories_cache or []:
            cid = str(item.get("category_id") or "")
            cname = str(item.get("name") or "")
            if cid.lower() == target_low or cname.lower() == target_low:
                return (cid, cname)

        # Fallback: convert name to slug format
        slug = re.sub(r"[^a-z0-9]+", "-", target_low).strip("-")
        return (slug or "solana-ecosystem", target)

    def category_peers(self, coin_id: str, category: Optional[str] = None) -> list[dict[str, Any]]:
        """Fetch top 5 same-category comparable tokens via /coins/markets?category=..."""
        cat_id, cat_name = self._resolve_category_id(category)
        items = self._get(
            "/coins/markets",
            params={
                "vs_currency": "usd",
                "category": cat_id,
                "order": "market_cap_desc",
                "per_page": 10,
                "page": 1,
            },
        )
        if not isinstance(items, list):
            return []

        peers: list[dict[str, Any]] = []
        for item in items:
            if item.get("id") == coin_id:
                continue
            peers.append(
                {
                    "coin_id": item.get("id"),
                    "symbol": (item.get("symbol") or "").upper(),
                    "name": item.get("name"),
                    "current_price_usd": _to_float(item.get("current_price")),
                    "market_cap_usd": _to_float(item.get("market_cap")),
                    "market_cap_rank": _to_int(item.get("market_cap_rank")),
                    "fully_diluted_valuation_usd": _to_float(item.get("fully_diluted_valuation")),
                    "total_volume_24h_usd": _to_float(item.get("total_volume")),
                    "price_change_percentage_24h": _to_float(item.get("price_change_percentage_24h")),
                    "category_id": cat_id,
                    "category_name": cat_name,
                }
            )
            if len(peers) >= 5:
                break
        return peers
