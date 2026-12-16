"""Turns account snapshots into alerts. One Hyperliquid call per watched address per cycle."""
import time

from . import config as C
from .risk import ICON, LEVELS, assess, describe, eta_for, fix_for, level_for_distance, level_for_ratio, market_line, worse
from . import edge

RELEASE = 1.25   # hysteresis: a position must clear its level's threshold by 25% before "recovered"
_HIST = {}        # (address, coin) -> [(t, dist_pct)] for closing speed / ETA
_NEXT = {}        # address -> when it's next due a real check
_LAST = {}        # address -> (time of last real check, [(coin, side, liq_px)], warn threshold)


def interval_for(dist, warn, storm=False):
    """Seconds until a wallet's next real check. Between checks its distance is re-estimated from live prices."""
    if dist is None:
        return 30                             # no positions: a fresh one should be picked up fast
    if dist <= warn / 2:
        return 5
    if dist <= warn:
        return 10
    if dist <= 2 * warn:
        return 15 if storm else 30
    if dist <= 3 * warn:
        return 30 if storm else 60
    return 90 if storm else 180


def estimate(addr, mids):
    """Closest distance to liquidation now, from the last known liquidation prices and live mids."""
    last = _LAST.get(addr)
    if not last or not last[1]:
        return None
    best = None
    for coin, side, liq in last[1]:
        px = mids.get(coin) if mids else None
        if not px or not liq:
            continue
        d = max(0.0, (px - liq) / px * 100 if side == "long" else (liq - px) / px * 100)
        best = d if best is None else min(best, d)
    return best


def due(store, now, budget, mids=None, storm=False):
    """Addresses due a real check now, most at-risk first, at most `budget` of them. A wallet comes due early
    when live prices say it has moved closer to liquidation than its schedule assumed."""
    addrs = {w["address"] for w in store.watches()}
    for a in [a for a in _NEXT if a not in addrs]:
        _NEXT.pop(a, None); _LAST.pop(a, None)
    ready = []
    for a in addrs:
        last = _LAST.get(a)
        if last is None:     # never checked (new, or just restarted): right behind wallets in real danger
            ready.append((8.0, 0.0, a)); continue
        est = estimate(a, mids)
        nxt = _NEXT.get(a, 0)
        if est is not None:
            nxt = min(nxt, last[0] + interval_for(est, last[2], storm))
        if nxt <= now:
            # closest to liquidation first (to the nearest 1%), then whoever has waited longest
            ready.append((round(est) if est is not None else 1e9, last[0], a))
    # 70% of the budget to the most at-risk, 30% to whoever has waited longest, so nobody starves in a rush
    ready.sort()
    n_risk = max(1, int(budget * 0.7 + 0.5)) if budget > 1 else budget
    pick = [a for _, _, a in ready[:n_risk]]
    rest = sorted(ready[n_risk:], key=lambda r: r[1])
    pick += [a for _, _, a in rest[:budget - len(pick)]]
    return pick


def _released_level(item, w, is_acct):
    """The level using looser thresholds, so we don't flap around a boundary."""
    if is_acct:
        r = item["ratio_pct"]
        return level_for_ratio(None if r is None else r * RELEASE, C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
    d = item["dist_pct"]
    flat = level_for_distance(None if d is None else d / RELEASE, w["warn"], w["danger"], w["critical"])
    vol = edge.vol_level(None if d is None else d / RELEASE, item.get("swing"))
    return vol if worse(vol, flat) else flat


def _record(addr, state, now):
    a = assess(state, 0, 0, 0, 100, 100, 100)
    live = set()
    for p in a["positions"]:
        h = _HIST.setdefault((addr, p["coin"]), [])
        live.add(p["coin"])
        # eta_for only uses samples 45 s to 5 min old, so adding this cycle's sample first is fine
        h.append((now, p["dist_pct"]))
        while h and h[0][0] < now - 600:
            h.pop(0)
    for k in [k for k in _HIST if k[0] == addr and k[1] not in live]:
        del _HIST[k]


def enrich(a, w, mkt=None, addr=None, now=None, factor=1.0):
    """Adds the swing, vol-aware level, ETA, fix and market-wide distance to an assess() result, in place."""
    pos = a["positions"]
    for p in pos:
        if mkt and p["dist_pct"] is not None and p["dist_pct"] <= 3 * w["warn"]:   # only coins anywhere near danger
            p["swing"] = mkt.swing(p["coin"])
            vl = edge.vol_level(p["dist_pct"], p["swing"])
            if worse(vl, p["level"]):
                p["level"], p["vol"] = vl, True
        if addr is not None:
            p["eta"] = eta_for(_HIST.get((addr, p["coin"]), []), now or time.time(), p["dist_pct"], C.ETA_MIN_SPEED)
        p["storm"] = factor > 1
    cross = [p for p in pos if p["margin_type"] == "cross" and p["value"] > 0]
    # betas for the ten biggest cross positions; the rest count as moving 1:1 with BTC (saves API weight)
    betas = {p["coin"]: mkt.beta(p["coin"]) for p in sorted(cross, key=lambda q: -q["value"])[:10]} if mkt else {}
    if len(cross) > 1 and cross[0].get("dist_pct") is not None:
        free = cross[0]["dist_pct"] / 100 * cross[0]["value"]
        a["account"]["market"] = edge.market_dist(free, cross, betas)
    for p in pos:
        if p["level"] == "safe":
            p["fix"] = None
            continue
        target = w["danger"] if p["level"] == "critical" else w["warn"]   # one level up first
        p["save_target"] = round(w["danger"] * RELEASE, 2)               # auto-save lands past Brace, with a buffer
        f = fix_for(p, target)
        if f and p in cross and len(cross) > 1 and mkt:
            plan = edge.plan_fix(pos, p, target, mkt.mm, betas)
            if plan:
                f.update(plan)
        p["fix"] = f
    return a


def short(addr, label=""):
    return label or (addr[:6] + "…" + addr[-4:])


def check(store, fetch_state, now=None, factor=1.0, mkt=None, only=None):
    """Returns (messages, critical_events). messages: [(chat_id, text, card_or_None)].
    critical_events: [(address, position_dict)] for positions currently critical."""
    now = now or time.time()
    msgs, crit = [], []
    by_addr = {}
    for w in store.watches():
        if only is None or w["address"] in only:
            by_addr.setdefault(w["address"], []).append(w)
    for addr, ws in by_addr.items():
        try:
            state = fetch_state(addr)
        except Exception as e:  # network hiccup: try again shortly
            _NEXT[addr] = now + 15
            continue
        _record(addr, state, now)
        raw = assess(state, 0, 0, 0, 100, 100, 100)["positions"]
        ds = [p["dist_pct"] for p in raw if p["dist_pct"] is not None]
        closest = min(ds) if ds else (999.0 if raw else None)
        warn = max(w["warn"] for w in ws) * factor
        _LAST[addr] = (now, [(p["coin"], p["side"], p["liq"]) for p in raw if p["liq"]], warn)
        _NEXT[addr] = now + interval_for(closest, warn, factor > 1)
        for w in ws:
            chat, name = w["chat_id"], short(addr, w["label"])
            a = assess(state, w["warn"] * factor, w["danger"] * factor, w["critical"] * factor,
                       C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
            enrich(a, w, mkt, addr, now, factor)
            items = [(p["coin"], p, False) for p in a["positions"]]
            if a["positions"]:
                items.append(("_acct", a["account"], True))
            seen = set()
            for key, it, is_acct in items:
                seen.add(key)
                cur = it["level"]
                prev, last = store.level(chat, addr, key)
                repeat = cur == "critical" and prev == "critical" and now - last >= C.REPEAT_CRITICAL_MIN * 60
                if worse(cur, prev) or repeat:
                    store.set_level(chat, addr, key, cur, alerted=True, now=now)
                    if is_acct:
                        msgs.append((chat, f"{ICON[cur]} {name}: account margin {it['ratio_pct']:.0f}% used "
                                           f"(liquidation at 100%). Account value ${it['value']:,.0f}.", None))
                    else:
                        head = {"warn": "🛡 Watch", "danger": "🛡 Brace", "critical": "🛡 SHIELD: LIQUIDATION CLOSE"}[cur]
                        if factor > 1:
                            head = "⛈ " + head
                        body = describe(it)
                        ml = market_line(a["account"]) if it["margin_type"] == "cross" else ""
                        if ml:
                            body += "\n" + ml
                        msgs.append((chat, f"{head} · {name}\n{body}", {"kind": "alert", "pos": it, "wallet": name}))
                elif worse(prev, cur):
                    rel = _released_level(it, w, is_acct)
                    # rel is the level under looser thresholds (never better than cur);
                    # only step down once even the loose reading says it's better
                    if worse(prev, rel):
                        store.set_level(chat, addr, key, rel, alerted=False)
                        if LEVELS.index(prev) >= LEVELS.index("danger"):
                            label = "account margin" if is_acct else f"{key} {it['side']}"
                            word = {"safe": "safe", "warn": "Watch", "danger": "Brace", "critical": "Shield"}.get(rel, rel)
                            msgs.append((chat, f"{ICON[rel]} {name}: {label} back to {word}.", None))
                if cur == "critical" and not is_acct:
                    crit.append((addr, it))
            for key in store.keys(chat, addr):
                if key not in seen:
                    prev, _ = store.level(chat, addr, key)
                    store.drop_key(chat, addr, key)
                    if key != "_acct" and LEVELS.index(prev) >= LEVELS.index("danger"):
                        msgs.append((chat, f"⚪ {name}: {key} position closed.", None))
    store.commit()
    return msgs, crit


def status_text(state, w, addr, mkt=None):
    a = enrich(assess(state, w["warn"], w["danger"], w["critical"], C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL), w, mkt)
    name = short(addr, w.get("label", ""))
    if not a["positions"]:
        return f"{name}: no open perp positions. Account value ${a['account']['value']:,.0f}."
    acct = a["account"]
    lines = [f"{name} · account ${acct['value']:,.0f} · margin used {acct['ratio_pct']:.0f}% {ICON[acct['level']]}"]
    if market_line(acct):
        lines.append(market_line(acct))
    lines += [describe(p) for p in a["positions"][:15]]
    if len(a["positions"]) > 15:
        lines.append(f"…and {len(a['positions']) - 15} more")
    return "\n".join(lines)
