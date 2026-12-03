"""Turns account snapshots into alerts. One Hyperliquid call per watched address per cycle."""
import time

from . import config as C
from .risk import ICON, LEVELS, assess, describe, eta_for, fix_for, level_for_distance, level_for_ratio, worse

RELEASE = 1.25   # hysteresis: a position must clear its level's threshold by 25% before "recovered"
_HIST = {}        # (address, coin) -> [(t, dist_pct)] for closing speed / ETA


def _released_level(item, w, is_acct):
    """The level using looser thresholds, so we don't flap around a boundary."""
    if is_acct:
        r = item["ratio_pct"]
        return level_for_ratio(None if r is None else r * RELEASE, C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
    d = item["dist_pct"]
    return level_for_distance(None if d is None else d / RELEASE, w["warn"], w["danger"], w["critical"])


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


def short(addr, label=""):
    return label or (addr[:6] + "…" + addr[-4:])


def check(store, fetch_state, now=None, factor=1.0):
    """Returns (messages, critical_events). messages: [(chat_id, text, card_or_None)].
    critical_events: [(address, position_dict)] for positions currently critical."""
    now = now or time.time()
    msgs, crit = [], []
    by_addr = {}
    for w in store.watches():
        by_addr.setdefault(w["address"], []).append(w)
    for addr, ws in by_addr.items():
        try:
            state = fetch_state(addr)
        except Exception as e:  # network hiccup: try again next cycle
            continue
        _record(addr, state, now)
        for w in ws:
            chat, name = w["chat_id"], short(addr, w["label"])
            a = assess(state, w["warn"] * factor, w["danger"] * factor, w["critical"] * factor,
                       C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
            for p in a["positions"]:
                h = _HIST.setdefault((addr, p["coin"]), [])
                p["eta"] = eta_for(h, now, p["dist_pct"], C.ETA_MIN_SPEED)
                p["fix"] = (fix_for(p, w["danger"] if p["level"] == "critical" else w["warn"])  # one level up first
                            if p["level"] != "safe" else None)
                p["storm"] = factor > 1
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
                        head = {"warn": "🐕 Growl", "danger": "🐕 Bark", "critical": "🐕 BITE: LIQUIDATION CLOSE"}[cur]
                        if factor > 1:
                            head = "⛈ " + head
                        msgs.append((chat, f"{head} · {name}\n{describe(it)}", {"kind": "alert", "pos": it, "wallet": name}))
                elif worse(prev, cur):
                    rel = _released_level(it, w, is_acct)
                    # rel is the level under looser thresholds (never better than cur);
                    # only step down once even the loose reading says it's better
                    if worse(prev, rel):
                        store.set_level(chat, addr, key, rel, alerted=False)
                        if LEVELS.index(prev) >= LEVELS.index("danger"):
                            label = "account margin" if is_acct else f"{key} {it['side']}"
                            msgs.append((chat, f"{ICON[rel]} {name}: {label} back to {rel}.", None))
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


def status_text(state, w, addr):
    a = assess(state, w["warn"], w["danger"], w["critical"], C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
    name = short(addr, w.get("label", ""))
    if not a["positions"]:
        return f"{name}: no open perp positions. Account value ${a['account']['value']:,.0f}."
    acct = a["account"]
    lines = [f"{name} · account ${acct['value']:,.0f} · margin used {acct['ratio_pct']:.0f}% {ICON[acct['level']]}"]
    lines += [describe(p) for p in a["positions"][:15]]
    if len(a["positions"]) > 15:
        lines.append(f"…and {len(a['positions']) - 15} more")
    return "\n".join(lines)
