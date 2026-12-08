"""Autonomous due-diligence orchestrator built on CoinGeckoClient."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any, Optional

from .coingecko import CoinGeckoAPIError, CoinGeckoClient, TierLockedError


def _now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _select_peer_category(categories: list[str]) -> Optional[str]:
    """Choose the most informative same-category peer group for a Solana token."""
    if not categories:
        return "solana-ecosystem"

    ignore_substrings = ("index", "made in", "portfolio", "ftx", "alameda", "ecosystem")

    # 1. Prefer Solana-specific thematic categories (e.g., "Solana Meme", "Solana DeFi")
    for cat in categories:
        low = cat.lower()
        if "solana" in low and "ecosystem" not in low:
            return cat

    # 2. Prefer non-ecosystem thematic categories (e.g., "Meme", "Decentralized Finance (DeFi)")
    for cat in categories:
        low = cat.lower()
        if not any(tok in low for tok in ignore_substrings):
            return cat

    # 3. Prefer Solana Ecosystem if present
    for cat in categories:
        if cat.lower() == "solana ecosystem":
            return "solana-ecosystem"

    return categories[0]


def _compute_holder_concentration(holders: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute top-1, top-5, top-10, and top-20 holder share percentages from raw holders."""
    pcts = [h["percentage"] for h in holders if h.get("percentage") is not None]
    return {
        "holders_returned": len(holders),
        "top_1_pct": pcts[0] if len(pcts) >= 1 else None,
        "top_5_pct": round(sum(pcts[:5]), 4) if pcts else None,
        "top_10_pct": round(sum(pcts[:10]), 4) if pcts else None,
        "top_20_pct": round(sum(pcts[:20]), 4) if pcts else None,
    }


def _compute_risk_assessment(bundle: dict[str, Any]) -> dict[str, Any]:
    """Deterministically compute agent risk flags and a 0-100 risk score from grounded data.

    Higher score = higher risk. Every flag references its exact CoinGecko source endpoint.
    """
    score = 20  # Baseline risk for any volatile crypto asset
    flags: list[dict[str, Any]] = []

    token = bundle.get("token") or {}
    market_sec = bundle.get("market") or {}
    hist_sec = bundle.get("history_summary") or {}
    info_sec = bundle.get("onchain_info") or {}
    pools_sec = bundle.get("top_pools") or {}
    holders_sec = bundle.get("top_holders") or {}

    m = market_sec.get("data") if market_sec.get("available") else None
    h = hist_sec.get("data") if hist_sec.get("available") else None
    info = info_sec.get("data") if info_sec.get("available") else None
    pools = pools_sec.get("data") if pools_sec.get("available") else None
    holders = holders_sec.get("data") if holders_sec.get("available") else None
    holder_conc = holders_sec.get("concentration") if holders_sec.get("available") else None

    solana_addr = token.get("solana_address")
    info_ep = info_sec.get("endpoint") or (
        f"/onchain/networks/solana/tokens/{solana_addr}/info" if solana_addr else "/onchain/info"
    )
    pools_ep = pools_sec.get("endpoint") or (
        f"/onchain/networks/solana/tokens/{solana_addr}?include=top_pools"
        if solana_addr
        else "/onchain/top_pools"
    )
    holders_ep = holders_sec.get("endpoint") or (
        f"/onchain/networks/solana/tokens/{solana_addr}/top_holders"
        if solana_addr
        else "/onchain/top_holders"
    )

    # 1. Solana authority & honeypot checks
    if info:
        mint_auth = str(info.get("mint_authority") or "").lower()
        freeze_auth = str(info.get("freeze_authority") or "").lower()
        honeypot = str(info.get("is_honeypot") or "").lower()

        if mint_auth in ("yes", "true", "enabled"):
            score += 22
            flags.append(
                {
                    "severity": "HIGH",
                    "title": "Mint authority masih aktif",
                    "detail": f"mint_authority = '{info.get('mint_authority')}' — penerbit dapat mencetak suplai baru.",
                    "source": info_ep,
                }
            )
        elif mint_auth in ("no", "false", "revoked"):
            score -= 5
            flags.append(
                {
                    "severity": "LOW",
                    "title": "Mint authority tidak aktif",
                    "detail": f"mint_authority = '{info.get('mint_authority')}' (risiko inflasi sepihak rendah).",
                    "source": info_ep,
                }
            )

        if freeze_auth in ("yes", "true", "enabled"):
            score += 18
            flags.append(
                {
                    "severity": "HIGH",
                    "title": "Freeze authority masih aktif",
                    "detail": f"freeze_authority = '{info.get('freeze_authority')}' — akun holder dapat dibekukan.",
                    "source": info_ep,
                }
            )
        elif freeze_auth in ("no", "false", "revoked"):
            score -= 4
            flags.append(
                {
                    "severity": "LOW",
                    "title": "Freeze authority tidak aktif",
                    "detail": f"freeze_authority = '{info.get('freeze_authority')}' (akun holder tidak dapat dibekukan).",
                    "source": info_ep,
                }
            )

        if honeypot in ("yes", "true"):
            score += 35
            flags.append(
                {
                    "severity": "CRITICAL",
                    "title": "Terindikasi honeypot",
                    "detail": f"is_honeypot = '{info.get('is_honeypot')}'.",
                    "source": info_ep,
                }
            )

        gt_score = info.get("gt_score")
        if gt_score is not None:
            if gt_score < 40:
                score += 15
                flags.append(
                    {
                        "severity": "HIGH",
                        "title": "GT Score onchain rendah",
                        "detail": f"gt_score = {gt_score:.2f}/100 (di bawah ambang 40).",
                        "source": info_ep,
                    }
                )
            elif gt_score < 60:
                score += 6
                flags.append(
                    {
                        "severity": "MEDIUM",
                        "title": "GT Score onchain moderat",
                        "detail": f"gt_score = {gt_score:.2f}/100 (rentang 40-60).",
                        "source": info_ep,
                    }
                )
            else:
                score -= 4
    else:
        score += 10
        flags.append(
            {
                "severity": "MEDIUM",
                "title": "Data keamanan onchain tidak tersedia",
                "detail": info_sec.get("reason") or "Mint/freeze authority dan GT Score tidak dapat diverifikasi.",
                "source": info_ep,
            }
        )

    # 2. Holder concentration checks
    top_10_pct: Optional[float] = None
    top_10_source = holders_ep
    if holder_conc and holder_conc.get("top_10_pct") is not None:
        top_10_pct = holder_conc["top_10_pct"]
        top_1_pct = holder_conc.get("top_1_pct")
        if top_1_pct is not None and top_1_pct >= 20.0:
            score += 12
            flags.append(
                {
                    "severity": "HIGH",
                    "title": "Konsentrasi holder #1 sangat tinggi",
                    "detail": f"Holder terbesar memegang {top_1_pct:.2f}% dari suplai.",
                    "source": holders_ep,
                }
            )
    elif info and isinstance(info.get("holders_distribution_pct"), dict):
        top_10_pct = info["holders_distribution_pct"].get("top_10")
        top_10_source = info_ep

    if top_10_pct is not None:
        if top_10_pct >= 50.0:
            score += 18
            flags.append(
                {
                    "severity": "HIGH",
                    "title": "Konsentrasi Top-10 holder tinggi",
                    "detail": f"Top-10 holder menguasai {top_10_pct:.2f}% suplai (>= 50%).",
                    "source": top_10_source,
                }
            )
        elif top_10_pct >= 30.0:
            score += 10
            flags.append(
                {
                    "severity": "MEDIUM",
                    "title": "Konsentrasi Top-10 holder cukup tinggi",
                    "detail": f"Top-10 holder menguasai {top_10_pct:.2f}% suplai (30%-50%); perlu cek apakah wallet CEX/DAO.",
                    "source": top_10_source,
                }
            )
    elif not holders:
        score += 5
        flags.append(
            {
                "severity": "INFO",
                "title": "Data daftar top holder tidak tersedia",
                "detail": holders_sec.get("reason") or "Konsentrasi top holder belum terverifikasi.",
                "source": holders_ep,
            }
        )

    # 3. DEX Liquidity checks
    if pools is not None:
        summary = pools_sec.get("summary") or {}
        total_res = summary.get("token_total_reserve_usd") or summary.get("top_pools_reserve_usd")
        if total_res is not None:
            if total_res < 50_000:
                score += 20
                flags.append(
                    {
                        "severity": "HIGH",
                        "title": "Likuiditas DEX sangat tipis",
                        "detail": f"Total likuiditas onchain ${total_res:,.2f} (< $50,000); risiko slippage tinggi.",
                        "source": pools_ep,
                    }
                )
            elif total_res < 500_000:
                score += 10
                flags.append(
                    {
                        "severity": "MEDIUM",
                        "title": "Likuiditas DEX terbatas",
                        "detail": f"Total likuiditas onchain ${total_res:,.2f} (< $500,000).",
                        "source": pools_ep,
                    }
                )
            else:
                score -= 3
    else:
        score += 5
        flags.append(
            {
                "severity": "INFO",
                "title": "Data pool DEX Solana tidak tersedia",
                "detail": pools_sec.get("reason") or "Likuiditas DEX onchain belum terverifikasi.",
                "source": pools_ep,
            }
        )

    # 4. Market structure checks (drawdown, FDV overhang, volume/mcap)
    if m:
        ath_chg = m.get("ath_change_percentage")
        if ath_chg is not None and ath_chg <= -85.0:
            score += 10
            flags.append(
                {
                    "severity": "MEDIUM",
                    "title": "Drawdown dalam dari ATH",
                    "detail": f"Harga saat ini {ath_chg:.2f}% di bawah ATH historis.",
                    "source": "/coins/markets",
                }
            )

        mcap = m.get("market_cap_usd")
        fdv = m.get("fully_diluted_valuation_usd")
        vol = m.get("total_volume_24h_usd")

        if mcap and fdv and mcap > 0:
            fdv_ratio = fdv / mcap
            if fdv_ratio >= 2.0:
                score += 12
                flags.append(
                    {
                        "severity": "HIGH",
                        "title": "Overhang dilusi FDV tinggi",
                        "detail": f"Rasio FDV/Market Cap = {fdv_ratio:.2f}x (>= 2.0x); suplai belum beredar besar.",
                        "source": "/coins/markets",
                    }
                )
            elif fdv_ratio >= 1.3:
                score += 5
                flags.append(
                    {
                        "severity": "MEDIUM",
                        "title": "Terdapat potensi dilusi suplai",
                        "detail": f"Rasio FDV/Market Cap = {fdv_ratio:.2f}x.",
                        "source": "/coins/markets",
                    }
                )

        if mcap and vol is not None and mcap > 0:
            vol_ratio = (vol / mcap) * 100.0
            if vol_ratio < 1.0:
                score += 8
                flags.append(
                    {
                        "severity": "MEDIUM",
                        "title": "Rasio volume 24j terhadap market cap rendah",
                        "detail": f"Volume 24j hanya {vol_ratio:.2f}% dari market cap (< 1%).",
                        "source": "/coins/markets",
                    }
                )

    # 5. Historical volatility check
    if h:
        dvol = h.get("daily_volatility_pct")
        if dvol is not None:
            if dvol >= 8.0:
                score += 12
                flags.append(
                    {
                        "severity": "HIGH",
                        "title": "Volatilitas harga harian tinggi",
                        "detail": f"Volatilitas harian {h.get('days')}h = {dvol:.2f}% (>= 8%).",
                        "source": hist_sec.get("endpoint") or "/coins/{id}/market_chart",
                    }
                )
            elif dvol >= 4.0:
                score += 6
                flags.append(
                    {
                        "severity": "MEDIUM",
                        "title": "Volatilitas harga harian moderat-tinggi",
                        "detail": f"Volatilitas harian {h.get('days')}h = {dvol:.2f}% (4%-8%).",
                        "source": hist_sec.get("endpoint") or "/coins/{id}/market_chart",
                    }
                )

    score = max(0, min(100, int(round(score))))
    if score <= 30:
        level = "Rendah"
    elif score <= 55:
        level = "Sedang"
    elif score <= 75:
        level = "Tinggi"
    else:
        level = "Sangat Tinggi"

    return {
        "score": score,
        "scale": "0-100 (semakin tinggi = risiko semakin tinggi)",
        "level": level,
        "flags": flags,
        "is_agent_computed": True,
        "disclaimer": (
            "Skor risiko (0-100), label level, dan bendera risiko di atas dihitung secara "
            "deterministik oleh Long Tail DD Agent dari data CoinGecko API — BUKAN merupakan "
            "field, skor resmi, atau saran investasi dari CoinGecko."
        ),
    }


def run_due_diligence(query: str, days: int = 30) -> dict[str, Any]:
    """Orchestrate CoinGecko API calls and return a structured, source-cited DD bundle.

    Gracefully handles tier-locked (401/403) or failing endpoints by marking individual
    sections `available: False` with a clear reason rather than crashing.
    """
    api_key = os.environ.get("COINGECKO_API_KEY", "").strip() or None
    tier = os.environ.get("COINGECKO_API_TIER", "demo").strip().lower() or "demo"
    client = CoinGeckoClient(api_key=api_key, tier=tier)

    sources: list[dict[str, str]] = []

    def add_source(label: str, endpoint: str, fetched_at: str) -> None:
        sources.append({"label": label, "endpoint": endpoint, "fetched_at": fetched_at})

    def polite_pause() -> None:
        if client.effective_mode == "public":
            time.sleep(1.5)

    # 1. Resolve query -> token identity
    token = client.resolve(query)
    resolve_ts = _now_iso()
    add_source("Resolusi identitas token", token.get("resolved_via") or "/search", resolve_ts)

    coin_id: Optional[str] = token.get("coin_id")
    solana_addr: Optional[str] = token.get("solana_address")

    # 2. Market data
    if coin_id:
        polite_pause()
        try:
            m_data = client.market_data(coin_id)
            m_ts = _now_iso()
            market_sec: dict[str, Any] = {
                "available": True,
                "data": m_data,
                "endpoint": f"/coins/markets, /coins/{coin_id}",
                "fetched_at": m_ts,
            }
            add_source("Data harga & pasar (snapshot)", "/coins/markets", m_ts)
            add_source("Detail pasar & perubahan 7h/30h", f"/coins/{coin_id}", m_ts)
            if not token.get("categories") and m_data.get("categories"):
                token["categories"] = m_data["categories"]
        except CoinGeckoAPIError as exc:
            market_sec = {
                "available": False,
                "reason": str(exc),
                "data": None,
                "endpoint": f"/coins/markets, /coins/{coin_id}",
            }
    else:
        market_sec = {
            "available": False,
            "reason": "Token belum terdaftar memiliki CoinGecko coin_id (hanya tersedia data onchain).",
            "data": None,
            "endpoint": "/coins/markets",
        }

    # 3. Price history
    if coin_id:
        polite_pause()
        hist_ep = f"/coins/{coin_id}/market_chart"
        try:
            h_data = client.price_history(coin_id, days=days)
            h_ts = _now_iso()
            history_sec: dict[str, Any] = {
                "available": True,
                "data": h_data,
                "endpoint": hist_ep,
                "fetched_at": h_ts,
            }
            add_source(f"Riwayat harga {days} hari", f"{hist_ep}?vs_currency=usd&days={days}", h_ts)
        except CoinGeckoAPIError as exc:
            history_sec = {
                "available": False,
                "reason": str(exc),
                "data": None,
                "endpoint": hist_ep,
            }
    else:
        history_sec = {
            "available": False,
            "reason": "Riwayat market_chart memerlukan CoinGecko coin_id.",
            "data": None,
            "endpoint": "/coins/{id}/market_chart",
        }

    # 4. Onchain Solana token info (GT Score, mint/freeze authority, holders summary)
    onchain_locked_public = False
    if solana_addr:
        polite_pause()
        info_ep = f"/onchain/networks/solana/tokens/{solana_addr}/info"
        try:
            o_data = client.token_info_onchain(solana_addr)
            o_ts = _now_iso()
            onchain_info_sec: dict[str, Any] = {
                "available": True,
                "data": o_data,
                "endpoint": info_ep,
                "fetched_at": o_ts,
            }
            add_source("Info onchain Solana (GT Score, authority, holder)", info_ep, o_ts)
        except TierLockedError as exc:
            if client.effective_mode == "public":
                onchain_locked_public = True
            onchain_info_sec = {
                "available": False,
                "reason": (
                    f"Endpoint onchain terkunci pada mode '{client.effective_mode}' "
                    f"(HTTP {exc.status_code}); set COINGECKO_API_KEY untuk mengaksesnya."
                ),
                "data": None,
                "endpoint": info_ep,
            }
        except CoinGeckoAPIError as exc:
            onchain_info_sec = {
                "available": False,
                "reason": str(exc),
                "data": None,
                "endpoint": info_ep,
            }
    else:
        onchain_info_sec = {
            "available": False,
            "reason": "Token tidak memiliki alamat kontrak Solana yang terdeteksi.",
            "data": None,
            "endpoint": "/onchain/networks/solana/tokens/{address}/info",
        }

    # 5. Top DEX pools (Solana liquidity)
    if solana_addr and onchain_locked_public:
        top_pools_sec = {
            "available": False,
            "reason": "Endpoint onchain terkunci pada mode 'public' (HTTP 401); set COINGECKO_API_KEY untuk mengaksesnya.",
            "data": None,
            "endpoint": f"/onchain/networks/solana/tokens/{solana_addr}?include=top_pools",
        }
    elif solana_addr:
        polite_pause()
        pools_ep = f"/onchain/networks/solana/tokens/{solana_addr}?include=top_pools"
        try:
            p_list = client.top_pools(solana_addr)
            p_ts = _now_iso()
            top_reserve_sum = sum(p.get("reserve_in_usd") or 0.0 for p in p_list)
            top_vol_sum = sum(p.get("volume_24h_usd") or 0.0 for p in p_list)
            top_pools_sec: dict[str, Any] = {
                "available": True,
                "data": p_list,
                "summary": {
                    "pool_count": len(p_list),
                    "top_pools_reserve_usd": top_reserve_sum,
                    "top_pools_volume_24h_usd": top_vol_sum,
                    "token_total_reserve_usd": client.last_token_total_reserve_usd,
                },
                "endpoint": pools_ep,
                "fetched_at": p_ts,
            }
            add_source("Likuiditas pool DEX Solana teratas", pools_ep, p_ts)
        except TierLockedError as exc:
            top_pools_sec = {
                "available": False,
                "reason": (
                    f"Endpoint top_pools terkunci pada mode '{client.effective_mode}' "
                    f"(HTTP {exc.status_code}); set COINGECKO_API_KEY untuk mengaksesnya."
                ),
                "data": None,
                "endpoint": pools_ep,
            }
        except CoinGeckoAPIError as exc:
            top_pools_sec = {
                "available": False,
                "reason": str(exc),
                "data": None,
                "endpoint": pools_ep,
            }
    else:
        top_pools_sec = {
            "available": False,
            "reason": "Token tidak memiliki alamat kontrak Solana yang terdeteksi.",
            "data": None,
            "endpoint": "/onchain/networks/solana/tokens/{address}?include=top_pools",
        }

    # 6. Top holders (Analyst+ tier)
    if solana_addr and onchain_locked_public:
        top_holders_sec = {
            "available": False,
            "reason": "Endpoint top_holders terkunci pada mode 'public' (HTTP 401); memerlukan CoinGecko Analyst/Pro API key.",
            "data": None,
            "endpoint": f"/onchain/networks/solana/tokens/{solana_addr}/top_holders",
        }
    elif solana_addr:
        polite_pause()
        holders_ep = f"/onchain/networks/solana/tokens/{solana_addr}/top_holders"
        try:
            h_list = client.top_holders(solana_addr)
            if h_list is None:
                top_holders_sec: dict[str, Any] = {
                    "available": False,
                    "reason": client.last_top_holders_note
                    or "Endpoint top_holders memerlukan CoinGecko Analyst/Pro API key (401/403).",
                    "data": None,
                    "endpoint": holders_ep,
                }
            else:
                th_ts = _now_iso()
                top_holders_sec = {
                    "available": True,
                    "data": h_list,
                    "concentration": _compute_holder_concentration(h_list),
                    "last_updated_at": client.last_top_holders_updated_at,
                    "endpoint": holders_ep,
                    "fetched_at": th_ts,
                }
                add_source("Daftar top holders onchain Solana (Analyst+)", holders_ep, th_ts)
        except CoinGeckoAPIError as exc:
            top_holders_sec = {
                "available": False,
                "reason": str(exc),
                "data": None,
                "endpoint": holders_ep,
            }
    else:
        top_holders_sec = {
            "available": False,
            "reason": "Token tidak memiliki alamat kontrak Solana yang terdeteksi.",
            "data": None,
            "endpoint": "/onchain/networks/solana/tokens/{address}/top_holders",
        }

    # 7. Same-category peers
    chosen_cat = _select_peer_category(token.get("categories") or [])
    if coin_id:
        polite_pause()
        try:
            peers_list = client.category_peers(coin_id, category=chosen_cat)
            p_ts = _now_iso()
            cat_id = peers_list[0]["category_id"] if peers_list else (chosen_cat or "solana-ecosystem")
            cat_name = peers_list[0]["category_name"] if peers_list else (chosen_cat or "Solana Ecosystem")
            peers_ep = f"/coins/markets?category={cat_id}"
            peers_sec: dict[str, Any] = {
                "available": True,
                "category_id": cat_id,
                "category_name": cat_name,
                "data": peers_list,
                "endpoint": peers_ep,
                "fetched_at": p_ts,
            }
            add_source(f"Pembanding se-kategori ({cat_name})", peers_ep, p_ts)
        except CoinGeckoAPIError as exc:
            peers_sec = {
                "available": False,
                "reason": str(exc),
                "category_id": None,
                "category_name": chosen_cat,
                "data": None,
                "endpoint": "/coins/markets?category=...",
            }
    else:
        peers_sec = {
            "available": False,
            "reason": "Pembanding kategori memerlukan CoinGecko coin_id.",
            "category_id": None,
            "category_name": None,
            "data": None,
            "endpoint": "/coins/markets?category=...",
        }

    bundle: dict[str, Any] = {
        "query": query,
        "days": days,
        "generated_at": _now_iso(),
        "api_mode": client.effective_mode,
        "token": token,
        "market": market_sec,
        "history_summary": history_sec,
        "onchain_info": onchain_info_sec,
        "top_pools": top_pools_sec,
        "top_holders": top_holders_sec,
        "peers": peers_sec,
        "sources": sources,
    }
    bundle["risk_assessment"] = _compute_risk_assessment(bundle)
    return bundle
