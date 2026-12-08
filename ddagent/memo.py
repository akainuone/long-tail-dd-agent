"""Structured Markdown due-diligence memo generator with inline source citations."""

from __future__ import annotations

import json
import os
from typing import Any, Optional

import requests


def _fmt_price(val: Optional[float]) -> str:
    """Format a USD token price cleanly while preserving exact precision for tiny values."""
    if val is None:
        return "N/A"
    v = float(val)
    if v == 0:
        return "$0.00"
    av = abs(v)
    if av >= 100:
        return f"${v:,.2f}"
    if av >= 1:
        return f"${v:,.4f}"
    if av >= 0.0001:
        dec = f"{v:.6f}".rstrip("0").rstrip(".")
        g = f"{v:g}"
        return f"${dec}" if g in dec else f"${dec} ({g})"
    dec = f"{v:.10f}".rstrip("0").rstrip(".")
    g = f"{v:g}"
    return f"${dec} ({g})" if g not in dec else f"${dec}"


def _fmt_compact_usd(v: float) -> str:
    """Format large USD figures in compact form (K/M/B) for readability."""
    av = abs(v)
    if av >= 1e9:
        return f"${v / 1e9:.2f}B"
    if av >= 1e6:
        return f"${v / 1e6:.2f}M"
    if av >= 1e3:
        return f"${v / 1e3:.2f}K"
    return f"${v:,.2f}"


def _fmt_usd(val: Optional[float], with_compact: bool = True) -> str:
    """Format exact USD figures with commas (plus compact suffix for large values)."""
    if val is None:
        return "N/A"
    v = float(val)
    if abs(v) >= 1_000:
        exact = f"${v:,.0f}"
        if with_compact and abs(v) >= 1_000_000:
            return f"{exact} ({_fmt_compact_usd(v)})"
        return exact
    return f"${v:,.2f}"


def _fmt_pct(val: Optional[float], signed: bool = True) -> str:
    """Format percentage value to 2 decimal places."""
    if val is None:
        return "N/A"
    v = float(val)
    return f"{v:+.2f}%" if signed else f"{v:.2f}%"


def _fmt_num(val: Optional[float]) -> str:
    """Format large counts/supplies with thousands separators."""
    if val is None:
        return "N/A"
    v = float(val)
    if v.is_integer() or abs(v) >= 1000:
        return f"{v:,.0f}"
    return f"{v:,.4f}"


def _short_addr(addr: Optional[str]) -> str:
    """Abbreviate a long Solana address for compact table rendering."""
    if not addr:
        return "N/A"
    s = str(addr)
    if len(s) <= 14:
        return s
    return f"{s[:6]}...{s[-4:]}"


def _short_date(iso_str: Optional[str]) -> str:
    """Return YYYY-MM-DD portion of an ISO timestamp."""
    if not iso_str:
        return "N/A"
    return str(iso_str)[:10]


def _maybe_llm_narrative(bundle: dict[str, Any]) -> Optional[str]:
    """Optionally polish an executive summary via an OpenAI-compatible LLM if env vars are set.

    Returns None when LLM env vars are incomplete or if the request fails.
    """
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    base_url = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("LLM_MODEL", "").strip()
    if not (api_key and base_url and model):
        return None

    # Compact payload to keep prompt small and strictly grounded
    slim = {
        "token": bundle.get("token"),
        "market": (bundle.get("market") or {}).get("data"),
        "history_summary": (bundle.get("history_summary") or {}).get("data"),
        "onchain_info": (bundle.get("onchain_info") or {}).get("data"),
        "top_pools_summary": (bundle.get("top_pools") or {}).get("summary"),
        "top_holders_concentration": (bundle.get("top_holders") or {}).get("concentration"),
        "risk_assessment": bundle.get("risk_assessment"),
    }
    system_prompt = (
        "Kamu adalah analis due-diligence token Solana. Tulis ringkasan eksekutif singkat "
        "(maksimal 4 kalimat, Bahasa Indonesia) hanya berdasarkan JSON yang diberikan. "
        "DILARANG mengubah, membulatkan ulang secara keliru, atau mengarang angka apa pun. "
        "Sertakan catatan bahwa skor risiko dibuat oleh agen, bukan CoinGecko."
    )
    user_prompt = (
        "Buat ringkasan eksekutif dari data due-diligence CoinGecko berikut:\n"
        + json.dumps(slim, ensure_ascii=False)
    )

    try:
        resp = requests.post(
            f"{base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 350,
            },
            timeout=25,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content")
        return content.strip() if isinstance(content, str) and content.strip() else None
    except Exception:
        return None


def write_memo(bundle: dict[str, Any]) -> str:
    """Render a complete, grounded Markdown due-diligence memo from an agent bundle."""
    token = bundle.get("token") or {}
    market_sec = bundle.get("market") or {}
    hist_sec = bundle.get("history_summary") or {}
    info_sec = bundle.get("onchain_info") or {}
    pools_sec = bundle.get("top_pools") or {}
    holders_sec = bundle.get("top_holders") or {}
    peers_sec = bundle.get("peers") or {}
    risk = bundle.get("risk_assessment") or {}
    sources = bundle.get("sources") or []

    name = token.get("name") or bundle.get("query") or "Unknown Token"
    symbol = token.get("symbol") or ""
    coin_id = token.get("coin_id")
    sol_addr = token.get("solana_address")
    generated_at = bundle.get("generated_at") or "N/A"
    api_mode = bundle.get("api_mode") or "public"
    days = bundle.get("days") or 30

    title_sym = f" ({symbol})" if symbol else ""
    lines: list[str] = [
        f"# Memo Due Diligence: {name}{title_sym}",
        "",
        f"> **Waktu analisis (UTC):** {generated_at} | **Query:** `{bundle.get('query')}` | **Mode CoinGecko API:** `{api_mode}`",
        "> **Atribusi:** Data: CoinGecko API. Seluruh angka di bawah merujuk langsung pada endpoint sumbernya. Skor & bendera risiko dihitung oleh agen (bukan field CoinGecko).",
        "",
    ]

    # Optional LLM narrative (keeps all deterministic tables & exact numbers intact below)
    llm_text = _maybe_llm_narrative(bundle)
    if llm_text:
        lines.extend(
            [
                "## Ringkasan Eksekutif (Narasi LLM — berbasis data terlampir)",
                "",
                llm_text,
                "",
            ]
        )

    # 1. Ringkasan Token
    resolve_src = token.get("resolved_via") or "/search"
    categories = token.get("categories") or []
    cat_str = ", ".join(categories[:8]) if categories else "Tidak tersedia"
    lines.extend(
        [
            "## 1. Ringkasan Token",
            "",
            "| Field | Nilai | Sumber |",
            "|---|---|---|",
            f"| Nama | {name} | `[src: {resolve_src}]` |",
            f"| Simbol | {symbol or 'N/A'} | `[src: {resolve_src}]` |",
            f"| CoinGecko ID | `{coin_id or 'Tidak terdaftar'}` | `[src: {resolve_src}]` |",
            f"| Alamat Mint Solana | `{sol_addr or 'Tidak terdeteksi'}` | `[src: {resolve_src}]` |",
            f"| Platform Utama | `{token.get('asset_platform_id') or 'N/A'}` | `[src: {resolve_src}]` |",
            f"| Kategori | {cat_str} | `[src: {resolve_src}]` |",
        ]
    )
    if market_sec.get("available") and market_sec.get("data"):
        md = market_sec["data"]
        if md.get("homepage"):
            lines.append(f"| Situs Resmi | {md['homepage']} | `[src: /coins/{coin_id}]` |")
        if md.get("genesis_date"):
            lines.append(f"| Tanggal Genesis | {md['genesis_date']} | `[src: /coins/{coin_id}]` |")
    if info_sec.get("available") and info_sec.get("data"):
        od = info_sec["data"]
        info_ep = info_sec.get("endpoint") or "/onchain/info"
        if od.get("decimals") is not None:
            lines.append(f"| Desimal SPL | {od['decimals']} | `[src: {info_ep}]` |")
        if od.get("twitter_handle"):
            lines.append(f"| X / Twitter | `@{od['twitter_handle']}` | `[src: {info_ep}]` |")
    lines.append("")

    # 2. Harga & Pasar
    lines.extend(["## 2. Harga & Pasar", ""])
    if market_sec.get("available") and market_sec.get("data"):
        m = market_sec["data"]
        coin_ep = f"/coins/{coin_id}"
        mcap = m.get("market_cap_usd")
        fdv = m.get("fully_diluted_valuation_usd")
        vol = m.get("total_volume_24h_usd")
        fdv_ratio = f"{(fdv / mcap):.2f}x" if (mcap and fdv and mcap > 0) else "N/A"
        vol_ratio = f"{(vol / mcap * 100.0):.2f}%" if (mcap and vol is not None and mcap > 0) else "N/A"

        lines.extend(
            [
                "| Metrik | Nilai | Sumber |",
                "|---|---|---|",
                f"| Harga Saat Ini (USD) | {_fmt_price(m.get('current_price_usd'))} | `[src: /coins/markets]` |",
                f"| Market Cap (USD) | {_fmt_usd(mcap)} | `[src: /coins/markets]` |",
                f"| Peringkat Market Cap | #{m['market_cap_rank']} | `[src: /coins/markets]` |"
                if m.get("market_cap_rank") is not None
                else "| Peringkat Market Cap | N/A | `[src: /coins/markets]` |",
                f"| Fully Diluted Valuation (FDV) | {_fmt_usd(fdv)} | `[src: /coins/markets]` |",
                f"| Rasio FDV / Market Cap (hitungan agen) | {fdv_ratio} | `[src: /coins/markets]` |",
                f"| Volume 24 Jam (USD) | {_fmt_usd(vol)} | `[src: /coins/markets]` |",
                f"| Rasio Volume 24j / Market Cap (hitungan agen) | {vol_ratio} | `[src: /coins/markets]` |",
                f"| Rentang 24 Jam (Low / High) | {_fmt_price(m.get('low_24h_usd'))} / {_fmt_price(m.get('high_24h_usd'))} | `[src: /coins/markets]` |",
                f"| Perubahan Harga 24 Jam | {_fmt_pct(m.get('price_change_percentage_24h'))} | `[src: /coins/markets]` |",
                f"| Perubahan Harga 7 Hari | {_fmt_pct(m.get('price_change_percentage_7d'))} | `[src: {coin_ep}]` |",
                f"| Perubahan Harga 30 Hari | {_fmt_pct(m.get('price_change_percentage_30d'))} | `[src: {coin_ep}]` |",
                f"| All-Time High (ATH) | {_fmt_price(m.get('ath_usd'))} ({_fmt_pct(m.get('ath_change_percentage'))} dari ATH, tgl {_short_date(m.get('ath_date'))}) | `[src: /coins/markets]` |",
                f"| All-Time Low (ATL) | {_fmt_price(m.get('atl_usd'))} ({_fmt_pct(m.get('atl_change_percentage'))} dari ATL, tgl {_short_date(m.get('atl_date'))}) | `[src: /coins/markets]` |",
                f"| Suplai Beredar | {_fmt_num(m.get('circulating_supply'))} | `[src: /coins/markets]` |",
                f"| Suplai Total / Maks | {_fmt_num(m.get('total_supply'))} / {_fmt_num(m.get('max_supply'))} | `[src: /coins/markets]` |",
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"_Data harga & pasar tidak tersedia:_ {market_sec.get('reason') or 'Gagal mengambil data.'}",
                "",
            ]
        )

    # 3. Riwayat Harga
    lines.extend([f"## 3. Riwayat Harga ({days} Hari)", ""])
    if hist_sec.get("available") and hist_sec.get("data"):
        h = hist_sec["data"]
        h_ep = hist_sec.get("endpoint") or f"/coins/{coin_id}/market_chart"
        lines.extend(
            [
                "| Metrik Periode | Nilai | Sumber |",
                "|---|---|---|",
                f"| Rentang Tanggal (UTC) | {_short_date(h.get('start_date'))} s.d. {_short_date(h.get('end_date'))} ({h.get('data_points', 0)} titik data) | `[src: {h_ep}]` |",
                f"| Harga Awal Periode | {_fmt_price(h.get('start_price_usd'))} | `[src: {h_ep}]` |",
                f"| Harga Akhir Periode | {_fmt_price(h.get('end_price_usd'))} | `[src: {h_ep}]` |",
                f"| Perubahan Periode ({days}h) | {_fmt_pct(h.get('change_pct'))} | `[src: {h_ep}]` |",
                f"| Tertinggi Periode (High) | {_fmt_price(h.get('high_usd'))} | `[src: {h_ep}]` |",
                f"| Terendah Periode (Low) | {_fmt_price(h.get('low_usd'))} | `[src: {h_ep}]` |",
                f"| Drawdown dari High Periode | {_fmt_pct(h.get('drawdown_from_high_pct'))} | `[src: {h_ep}]` |",
                f"| Volatilitas Harian Sederhana (std return harian) | {_fmt_pct(h.get('daily_volatility_pct'), signed=False)} | `[src: {h_ep}]` |",
                f"| Rata-Rata Volume Periode (USD) | {_fmt_usd(h.get('avg_volume_usd'))} | `[src: {h_ep}]` |",
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"_Data riwayat harga tidak tersedia:_ {hist_sec.get('reason') or 'Gagal mengambil data.'}",
                "",
            ]
        )

    # 4. Likuiditas (Solana DEX Pools)
    lines.extend(["## 4. Likuiditas (Solana DEX Pools)", ""])
    if pools_sec.get("available") and pools_sec.get("data") is not None:
        pools = pools_sec["data"]
        p_sum = pools_sec.get("summary") or {}
        p_ep = pools_sec.get("endpoint") or "/onchain/networks/solana/tokens/{address}?include=top_pools"
        if p_sum.get("token_total_reserve_usd") is not None:
            lines.append(
                f"- **Total Likuiditas Onchain Token (semua pool Solana):** "
                f"{_fmt_usd(p_sum.get('token_total_reserve_usd'))} `[src: {p_ep}]`"
            )
        lines.append(
            f"- **Total Reserve Top-{p_sum.get('pool_count', len(pools))} Pools:** "
            f"{_fmt_usd(p_sum.get('top_pools_reserve_usd'))} | "
            f"**Total Volume DEX 24j (Top Pools):** {_fmt_usd(p_sum.get('top_pools_volume_24h_usd'))} "
            f"`[src: {p_ep}]`"
        )
        lines.append("")
        if pools:
            lines.extend(
                [
                    "| Pool | DEX | Likuiditas / Reserve (USD) | Volume 24j (USD) | Transaksi 24j (Buy/Sell) | Dibuat | Sumber |",
                    "|---|---|---:|---:|---:|---|---|",
                ]
            )
            for p in pools[:5]:
                buys = p.get("txns_24h_buys")
                sells = p.get("txns_24h_sells")
                tx_str = f"{buys:,}/{sells:,}" if (buys is not None and sells is not None) else "N/A"
                lines.append(
                    f"| {p.get('name') or _short_addr(p.get('pool_address'))} "
                    f"| `{p.get('dex') or 'N/A'}` "
                    f"| {_fmt_usd(p.get('reserve_in_usd'), with_compact=False)} "
                    f"| {_fmt_usd(p.get('volume_24h_usd'), with_compact=False)} "
                    f"| {tx_str} "
                    f"| {_short_date(p.get('pool_created_at'))} "
                    f"| `[src: {p_ep}]` |"
                )
            lines.append("")
        else:
            lines.extend(["_Tidak ada pool DEX teratas yang dikembalikan untuk alamat ini._", ""])
    else:
        lines.extend(
            [
                f"_Data likuiditas DEX onchain tidak tersedia:_ {pools_sec.get('reason') or 'Gagal mengambil data.'}",
                "",
            ]
        )

    # 5. Keamanan & Holder
    lines.extend(["## 5. Keamanan & Holder (Solana Onchain)", ""])
    if info_sec.get("available") and info_sec.get("data"):
        od = info_sec["data"]
        i_ep = info_sec.get("endpoint") or "/onchain/networks/solana/tokens/{address}/info"
        gt_val = f"{od['gt_score']:.2f}/100" if od.get("gt_score") is not None else "N/A"
        gt_det = od.get("gt_score_details") or {}
        gt_breakdown = (
            ", ".join(f"{k}: {float(v):.1f}" for k, v in gt_det.items() if v is not None)
            if gt_det
            else "N/A"
        )
        dist = od.get("holders_distribution_pct") or {}
        dist_str = (
            f"Top 10: {_fmt_pct(dist.get('top_10'), signed=False)}, "
            f"11-20: {_fmt_pct(dist.get('11_20'), signed=False)}, "
            f"21-40: {_fmt_pct(dist.get('21_40'), signed=False)}, "
            f"Lainnya: {_fmt_pct(dist.get('rest'), signed=False)}"
            if dist
            else "N/A"
        )
        dev_pct = (
            _fmt_pct(od.get("developer_holding_percentage"), signed=False)
            if od.get("developer_holding_percentage") is not None
            else "N/A"
        )
        lines.extend(
            [
                "| Indikator Onchain | Nilai | Sumber |",
                "|---|---|---|",
                f"| Mint Authority | `{od.get('mint_authority')}` | `[src: {i_ep}]` |",
                f"| Freeze Authority | `{od.get('freeze_authority')}` | `[src: {i_ep}]` |",
                f"| Status Honeypot | `{od.get('is_honeypot')}` | `[src: {i_ep}]` |",
                f"| GT Score | {gt_val} (Verified: `{od.get('gt_verified')}`) | `[src: {i_ep}]` |",
                f"| Rincian GT Score | {gt_breakdown} | `[src: {i_ep}]` |",
                f"| Jumlah Total Holder | {_fmt_num(od.get('holders_count'))} | `[src: {i_ep}]` |",
                f"| Distribusi Holder | {dist_str} | `[src: {i_ep}]` |",
                f"| Kepemilikan Developer | {dev_pct} (`{_short_addr(od.get('developer_address'))}`) | `[src: {i_ep}]` |",
                "",
            ]
        )
    else:
        lines.extend(
            [
                f"_Data keamanan onchain (GT Score, mint/freeze authority) tidak tersedia:_ "
                f"{info_sec.get('reason') or 'Gagal mengambil data.'}",
                "",
            ]
        )

    # Top holders subsection (Analyst+)
    if holders_sec.get("available") and holders_sec.get("data"):
        h_list = holders_sec["data"]
        conc = holders_sec.get("concentration") or {}
        th_ep = holders_sec.get("endpoint") or "/onchain/networks/solana/tokens/{address}/top_holders"
        lines.extend(
            [
                f"### Konsentrasi Top Holders (Analyst+ Onchain)",
                "",
                f"- **Top 1 Holder:** {_fmt_pct(conc.get('top_1_pct'), signed=False)} | "
                f"**Top 5 Holders:** {_fmt_pct(conc.get('top_5_pct'), signed=False)} | "
                f"**Top 10 Holders:** {_fmt_pct(conc.get('top_10_pct'), signed=False)} "
                f"(dari {conc.get('holders_returned', len(h_list))} holder teratas) `[src: {th_ep}]`",
                "",
                "| Rank | Alamat Wallet | Label | Persentase Suplai | Estimasi Nilai (USD) | Sumber |",
                "|---:|---|---|---:|---:|---|",
            ]
        )
        for h in h_list[:10]:
            lines.append(
                f"| #{h.get('rank')} "
                f"| `{_short_addr(h.get('address'))}` "
                f"| {h.get('label') or '-'} "
                f"| {_fmt_pct(h.get('percentage'), signed=False)} "
                f"| {_fmt_usd(h.get('value_usd'), with_compact=False)} "
                f"| `[src: {th_ep}]` |"
            )
        lines.append("")
    else:
        lines.extend(
            [
                f"_Daftar Top Holders tidak tersedia:_ {holders_sec.get('reason') or 'Endpoint terkunci tier.'}",
                "",
            ]
        )

    # 6. Pembanding Se-Kategori
    lines.extend(["## 6. Pembanding Se-Kategori", ""])
    if peers_sec.get("available") and peers_sec.get("data"):
        p_ep = peers_sec.get("endpoint") or "/coins/markets?category=..."
        cat_name = peers_sec.get("category_name") or peers_sec.get("category_id") or "N/A"
        lines.extend(
            [
                f"Kategori pembanding: **{cat_name}** (`{peers_sec.get('category_id')}`) `[src: {p_ep}]`",
                "",
                "| Token | Harga (USD) | Market Cap (USD) | Volume 24j (USD) | Perubahan 24j | Sumber |",
                "|---|---:|---:|---:|---:|---|",
            ]
        )
        for peer in peers_sec["data"]:
            lines.append(
                f"| {peer.get('name')} ({peer.get('symbol')}) "
                f"| {_fmt_price(peer.get('current_price_usd'))} "
                f"| {_fmt_usd(peer.get('market_cap_usd'), with_compact=False)} "
                f"| {_fmt_usd(peer.get('total_volume_24h_usd'), with_compact=False)} "
                f"| {_fmt_pct(peer.get('price_change_percentage_24h'))} "
                f"| `[src: {p_ep}]` |"
            )
        lines.append("")
    else:
        lines.extend(
            [
                f"_Pembanding se-kategori tidak tersedia:_ {peers_sec.get('reason') or 'Gagal mengambil data.'}",
                "",
            ]
        )

    # 7. Bendera Risiko & Skor Risiko Agen
    lines.extend(["## 7. Bendera Risiko & Skor Risiko (Hitungan Agen)", ""])
    lines.extend(
        [
            f"> **Pernyataan Penting:** {risk.get('disclaimer', 'Skor risiko ini dihitung oleh agen, bukan field CoinGecko.')}",
            "",
            f"- **Skor Risiko Agen:** **{risk.get('score', 'N/A')}/100** — Level: **{risk.get('level', 'N/A')}** "
            f"_(skala: {risk.get('scale', '0-100')}; dihitung oleh agen dari data CoinGecko API)_",
            "",
        ]
    )
    flags = risk.get("flags") or []
    if flags:
        lines.extend(
            [
                "| Severitas | Bendera Risiko | Dasar Data | Sumber |",
                "|---|---|---|---|",
            ]
        )
        for fl in flags:
            lines.append(
                f"| **{fl.get('severity')}** | {fl.get('title')} | {fl.get('detail')} | `[src: {fl.get('source')}]` |"
            )
        lines.append("")
    else:
        lines.extend(["_Tidak ada bendera risiko kritis yang terdeteksi dari data yang tersedia._", ""])

    # 8. Sumber Data
    lines.extend(
        [
            "## 8. Sumber Data",
            "",
            "| Bagian | Endpoint CoinGecko | Waktu Ambil (UTC) |",
            "|---|---|---|",
        ]
    )
    for src in sources:
        lines.append(
            f"| {src.get('label')} | `{src.get('endpoint')}` | {src.get('fetched_at')} |"
        )
    lines.extend(
        [
            "",
            "---",
            "**Atribusi:** Data: CoinGecko API. Dokumen ini dibuat secara otomatis oleh Long Tail DD Agent untuk keperluan analisis due-diligence dan bukan merupakan nasihat keuangan.",
            "",
        ]
    )

    return "\n".join(lines)
