"""Turns account snapshots into alerts. One Hyperliquid call per watched address per cycle."""
import time

from . import config as C
from .risk import ICON, LEVELS, assess, describe, level_for_distance, level_for_ratio, worse

RELEASE = 1.25   # hysteresis: a position must clear its level's threshold by 25% before "recovered"


def _released_level(item, w, is_acct):
    """The level using looser thresholds, so we don't flap around a boundary."""
    if is_acct:
        r = item["ratio_pct"]
        return level_for_ratio(None if r is None else r * RELEASE, C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
    d = item["dist_pct"]
    return level_for_distance(None if d is None else d / RELEASE, w["warn"], w["danger"], w["critical"])


def short(addr, label=""):
    return label or (addr[:6] + "…" + addr[-4:])


def check(store, fetch_state, now=None):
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
        for w in ws:
            chat, name = w["chat_id"], short(addr, w["label"])
            a = assess(state, w["warn"], w["danger"], w["critical"], C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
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
