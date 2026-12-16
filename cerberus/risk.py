"""Pure risk maths on a Hyperliquid clearinghouseState. No network calls here."""

LEVELS = ["safe", "warn", "danger", "critical"]
ICON = {"safe": "🟢", "warn": "🔵", "danger": "🟠", "critical": "🔴"}


def _num(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def level_for_distance(dist_pct, warn, danger, critical):
    if dist_pct is None:
        return "safe"
    if dist_pct <= critical:
        return "critical"
    if dist_pct <= danger:
        return "danger"
    if dist_pct <= warn:
        return "warn"
    return "safe"


def _money(v):
    """$1,234 for real sums, $3.70 for small accounts where whole dollars round to nothing."""
    v = v or 0
    return f"${v:,.2f}" if abs(v) < 10 else f"${v:,.0f}"


def level_for_ratio(ratio_pct, warn, danger, critical):
    if ratio_pct is None:
        return "safe"
    if ratio_pct >= critical:
        return "critical"
    if ratio_pct >= danger:
        return "danger"
    if ratio_pct >= warn:
        return "warn"
    return "safe"


def assess(state, warn, danger, critical, acct_warn, acct_danger, acct_critical):
    """Return {'account': {...}, 'positions': [...]} with a level on each."""
    out = []
    for ap in state.get("assetPositions", []):
        p = ap.get("position", {})
        szi = _num(p.get("szi"), 0.0)
        if not szi:
            continue
        size = abs(szi)
        value = _num(p.get("positionValue"), 0.0)
        mark = value / size if size else None          # positionValue = |size| * mark
        liq = _num(p.get("liquidationPx"))
        side = "long" if szi > 0 else "short"
        dist = None
        if liq and mark:
            # how far price must move against you, as % of the current price
            dist = (mark - liq) / mark * 100 if side == "long" else (liq - mark) / mark * 100
            dist = max(dist, 0.0)
        lev = p.get("leverage") or {}
        out.append({
            "coin": p.get("coin"), "side": side, "size": size, "szi": szi,
            "entry": _num(p.get("entryPx")), "mark": mark, "liq": liq, "dist_pct": dist,
            "value": value, "pnl": _num(p.get("unrealizedPnl"), 0.0),
            "lev": lev.get("value"), "margin_type": lev.get("type", "cross"),
            "margin_used": _num(p.get("marginUsed"), 0.0),
            "level": level_for_distance(dist, warn, danger, critical),
            "venue": state.get("venue", "hyperliquid"),
        })
    out.sort(key=lambda x: (x["dist_pct"] is None, x["dist_pct"] if x["dist_pct"] is not None else 0))
    acct_value = _num(state.get("accountValueTotal"), 0.0) or max(
        _num((state.get("crossMarginSummary") or {}).get("accountValue"), 0.0),
        _num((state.get("marginSummary") or {}).get("accountValue"), 0.0))
    maint = _num(state.get("crossMaintenanceMarginUsed"), 0.0)
    ratio = (maint / acct_value * 100) if acct_value > 0 else (100.0 if maint > 0 else None)
    account = {
        "value": acct_value, "maint": maint, "ratio_pct": ratio,
        "withdrawable": _num(state.get("withdrawable"), 0.0),
        "level": level_for_ratio(ratio, acct_warn, acct_danger, acct_critical) if out else "safe",
    }
    return {"account": account, "positions": out}


def worse(a, b):
    return LEVELS.index(a) > LEVELS.index(b)


def fmt_px(x):
    if x is None:
        return "–"
    if x >= 1000:
        return f"{x:,.0f}"
    if x >= 1:
        return f"{x:,.2f}"
    return f"{x:.6g}"


def describe(pos):
    """Alert body: the headline number first, the prices under it, then one line each for pace, swing and fix,
    separated by a blank line so it reads at a glance."""
    if pos["dist_pct"] is None:
        d = "no liquidation price"
    elif pos["dist_pct"] > 100:
        d = "far from liquidation"
    else:
        d = f"{pos['dist_pct']:.1f}% from liquidation"
    lev = f" {pos['lev']}x" if pos.get("lev") else ""
    iso = " isolated" if pos.get("margin_type") == "isolated" else ""
    out = (f"{ICON[pos['level']]} {pos['coin']} {pos['side']}{lev}{iso} · {d}\n"
           f"mark {fmt_px(pos['mark'])} · liq {fmt_px(pos['liq'])} · PnL {'+' if (pos['pnl'] or 0) >= 0 else '−'}{_money(abs(pos['pnl'] or 0))}")
    extra = []
    if pos.get("eta"):
        extra.append(f"⏱ Liquidation in {fmt_eta(pos['eta']['eta_min'])} at this pace ({pos['eta']['speed']:.1f}% a minute)")
    if pos.get("swing") and pos["dist_pct"] is not None and pos["dist_pct"] <= 100:
        n = pos["dist_pct"] / pos["swing"]
        extra.append("〰 " + ("Just one swing reaches your liquidation (a normal 2h move)" if n <= 1
                              else f"{n:.1f} normal swings away ({pos['coin']} moves {pos['swing']:.1f}% in 2h)"))
    if pos.get("fix"):
        f = pos["fix"]
        if "cut" in f:
            from .edge import fix_text
            extra.append(fix_text(f))
        elif f.get("cut_pct", 0) >= 0.5:   # nothing to suggest when you're right on the line
            extra.append(f"🩹 Add ≈{_money(f['add_usd'])} margin or cut ≈{f['cut_pct']:.0f}% → back to {f['target']:g}%")
    if extra:
        out += "\n\n" + "\n".join(extra)
    return out


def market_line(account):
    m = (account or {}).get("market")
    if not m or m[0] is None or m[0] > 30:   # beyond that it is noise
        return ""
    return f"🌐 A {m[0]:.1f}% BTC {m[1]} (alts following) liquidates the whole account"


def fix_for(pos, target):
    """What gets a position back to `target`% from liquidation. Approximate: treats the position's distance as
    (equity above maintenance) / notional, which is exact for one isolated position and close for cross."""
    d, value = pos.get("dist_pct"), pos.get("value") or 0
    if d is None or d >= target or value <= 0:
        return None
    return {"add_usd": (target - d) / 100 * value, "cut_pct": (target - d) / target * 100, "target": target}


def eta_for(history, now, dist, min_speed):
    """history: [(t, dist_pct)] for one position, oldest first. Returns {'speed': %/min, 'eta_min': m} or None."""
    if dist is None:
        return None
    old = [(t, d) for t, d in history if 45 <= now - t <= 300 and d is not None]
    if not old:
        return None
    t0, d0 = old[0]
    speed = (d0 - dist) / ((now - t0) / 60)
    if speed < min_speed:
        return None
    return {"speed": speed, "eta_min": dist / speed}


def fmt_eta(m):
    if m < 1:
        return "under 1 min"
    if m < 90:
        return f"~{m:.0f} min"
    return f"~{m / 60:.1f} h"
