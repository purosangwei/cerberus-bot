"""Telegram message text in the compact ranked-list style (HTML parse mode).

Telegram text can't carry custom colours, so colour lives in the emoji dots and
in the optional banner image; the text stays tight: one line per item, pipes
between fields, linked tickers, a short footer.
"""
import html

DOT = {"safe": "🟢", "warn": "🔵", "danger": "🟠", "critical": "🔴"}
WORD = {"safe": "SAFE", "warn": "WATCH", "danger": "BRACE", "critical": "SHIELD"}
RANK = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def _e(x):
    return html.escape(str(x))


def _px(x):
    if x is None:
        return "–"
    return f"${x:,.0f}" if x >= 1000 else f"${x:,.2f}" if x >= 1 else f"${x:.6g}"


def _coin(c, venue=None):
    if venue == "binance":
        return f'<a href="https://www.binance.com/en/futures/{_e(c)}USDT">{_e(c)}</a>'
    if venue == "aster":
        return f'<a href="https://www.asterdex.com/en/futures/v1/{_e(c)}USDT">{_e(c)}</a>'
    return f'<a href="https://app.hyperliquid.xyz/trade/{_e(c)}">{_e(c)}</a>'


def _dist(d):
    return "no liq" if d is None else ("far" if d > 100 else f"{d:.1f}%")


def alert(p, wallet):
    pnl = p.get("pnl") or 0
    pnl_s = ('+' if pnl >= 0 else '−') + (f"${abs(pnl):,.2f}" if abs(pnl) < 10 else f"${abs(pnl):,.0f}")
    line = {"warn": "watch · getting close", "danger": "brace · act or add margin",
            "critical": "shield · one move from liquidation", "safe": "all clear"}[p["level"]]
    return (f"{DOT[p['level']]} <b>{WORD[p['level']]}</b> · {_coin(p['coin'], p.get('venue'))} | {_e(p['side'])} {_e(p.get('lev') or '')}x | "
            f"<b>{_dist(p['dist_pct'])}</b> to liq\n"
            f"mark {_px(p['mark'])} | liq {_px(p['liq'])} | PnL {pnl_s}\n\n"
            f"🛡 {line} · <i>{_e(wallet)}</i>")


def status(account, positions, wallet):
    lines = [f"<b>{_e(wallet)}</b>",
             f"{DOT[account['level']]} ${account['value']:,.0f} | margin {account['ratio_pct'] or 0:.0f}% | {len(positions)} positions", ""]
    for i, p in enumerate(positions[:10]):
        lines.append(f"{RANK[i]} {_coin(p['coin'], p.get('venue'))} | {_e(p['side'])} {_e(p.get('lev') or '')}x | {_dist(p['dist_pct'])} {DOT[p['level']]}")
    if len(positions) > 10:
        lines.append(f"…and {len(positions) - 10} more")
    lines += ["", "🛡 closest to liquidation first · /status to refresh"]
    return "\n".join(lines)


def watching(account, positions, wallet):
    return "🛡 <b>Guarding</b> " + _e(wallet) + "\n\n" + status(account, positions, wallet).split("\n", 1)[1]


def _money(v):
    v = v or 0
    if v >= 1e6:
        return f"${v / 1e6:,.2f}M"
    if v >= 1e4:
        return f"${v / 1e3:,.0f}k"
    return f"${v:,.0f}"


def status_caption(account, positions, wallet, max_lines=6):
    """Short photo caption: the card shows the numbers, so the text only names what needs you."""
    order = ["safe", "warn", "danger", "critical"]
    risky = [p for p in positions if p["level"] != "safe"]
    worst = max([account["level"]] + [p["level"] for p in positions], key=order.index)
    n = len(positions)
    venue = {"binance": "Binance Futures", "aster": "Aster", "hyperliquid": "Hyperliquid"}.get((positions[0].get("venue") if positions else "") or "", "")
    tag = f" · {venue}" if venue else ""
    if risky:
        head = f"{DOT[worst]} <b>{_e(wallet)}</b>{tag} · {len(risky)} need{'s' if len(risky) == 1 else ''} attention"
    elif account["level"] != "safe":
        head = f"{DOT[worst]} <b>{_e(wallet)}</b>{tag} · account margin high"
    else:
        head = f"{DOT['safe']} <b>{_e(wallet)}</b>{tag} · all clear"
    iso = positions and all(p.get("margin_type") == "isolated" for p in positions)
    margin = "isolated" if iso else "" if venue == "Aster" else f"margin {account['ratio_pct'] or 0:.0f}%"
    lines = [head, " · ".join(x for x in (_money(account['value']), margin, f"{n} position{'s' if n != 1 else ''}") if x)]
    if risky:
        lines.append("")
        for p in risky[:max_lines]:
            lev = f" {_e(p['lev'])}x" if p.get("lev") else ""
            lines.append(f"{DOT[p['level']]} {_e(p['coin'])} {_e(p['side'])}{lev} · <b>{_dist(p['dist_pct'])}</b> to liq")
        if len(risky) > max_lines:
            lines.append(f"+{len(risky) - max_lines} more at risk")
    return "\n".join(lines)


def usd_short(v):
    v = v or 0
    if v >= 1e9:
        return f"${v / 1e9:,.2f}B"
    if v >= 1e6:
        return f"${v / 1e6:,.1f}M"
    if v >= 1e3:
        return f"${v / 1e3:,.0f}k"
    return f"${v:,.0f}"


def liq_caption(ev, st):
    """Channel post for one liquidation."""
    dot = "🔴" if ev["side"] == "long" else "🟢"
    lines = [f"{dot} <b>{usd_short(ev['usd'])} {_e(ev['coin'])} {ev['side']}</b> liquidated at {_px(ev['px'])}",
             f"<i>Caught today: {st.get('count', 0)} · {usd_short(st.get('usd'))}</i>"]
    if st.get("storm"):
        lines.insert(0, "⛈  <b>STORM</b>")
    return "\n".join(lines)
