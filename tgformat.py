"""Telegram message text in the compact ranked-list style (HTML parse mode).

Telegram text can't carry custom colours, so colour lives in the emoji dots and
in the optional banner image; the text stays tight: one line per item, pipes
between fields, linked tickers, a short footer.
"""
import html

DOT = {"safe": "🟢", "warn": "🟡", "danger": "🟠", "critical": "🔴"}
WORD = {"safe": "SAFE", "warn": "GROWL", "danger": "BARK", "critical": "BITE"}
RANK = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def _e(x):
    return html.escape(str(x))


def _px(x):
    if x is None:
        return "–"
    return f"${x:,.0f}" if x >= 1000 else f"${x:,.2f}" if x >= 1 else f"${x:.6g}"


def _coin(c):
    return f'<a href="https://app.hyperliquid.xyz/trade/{_e(c)}">{_e(c)}</a>'


def _dist(d):
    return "no liq" if d is None else ("far" if d > 100 else f"{d:.1f}%")


def alert(p, wallet):
    pnl = p.get("pnl") or 0
    pnl_s = f"{'+' if pnl >= 0 else '−'}${abs(pnl):,.0f}"
    line = {"warn": "growl · getting close", "danger": "bark · act or add margin",
            "critical": "bite · one move from liquidation", "safe": "all clear"}[p["level"]]
    return (f"{DOT[p['level']]} <b>{WORD[p['level']]}</b> · {_coin(p['coin'])} | {_e(p['side'])} {_e(p.get('lev') or '')}x | "
            f"<b>{_dist(p['dist_pct'])}</b> to liq\n"
            f"mark {_px(p['mark'])} | liq {_px(p['liq'])} | PnL {pnl_s}\n\n"
            f"🐕 {line} · <i>{_e(wallet)}</i>")


def status(account, positions, wallet):
    lines = [f"<b>{_e(wallet)}</b>",
             f"{DOT[account['level']]} ${account['value']:,.0f} | margin {account['ratio_pct'] or 0:.0f}% | {len(positions)} positions", ""]
    for i, p in enumerate(positions[:10]):
        lines.append(f"{RANK[i]} {_coin(p['coin'])} | {_e(p['side'])} {_e(p.get('lev') or '')}x | {_dist(p['dist_pct'])} {DOT[p['level']]}")
    if len(positions) > 10:
        lines.append(f"…and {len(positions) - 10} more")
    lines += ["", "🐕 closest to liquidation first · /status to refresh"]
    return "\n".join(lines)


def watching(account, positions, wallet):
    return "🐕 <b>Guarding</b> " + _e(wallet) + "\n\n" + status(account, positions, wallet).split("\n", 1)[1]
