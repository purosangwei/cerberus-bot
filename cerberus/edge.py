"""The parts that go beyond a stop-loss: volatility-aware danger, the cheapest fix across a cross account,
and the wick test. Market data comes from Hyperliquid's public info API and is cached."""
import math
import time

from . import config as C

SWING_HOURS = 2          # "a normal 2-hour swing"
SWING_PCTL = 0.8         # 80th percentile of 2h ranges over the last week
CANDLE_TTL = 30 * 60
META_TTL = 3600


def _pctl(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * q
    lo, hi = math.floor(i), math.ceil(i)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


class Market:
    def __init__(self, post):
        """post(json) -> parsed response from Hyperliquid /info."""
        self.post = post
        self._meta = (0, {})
        self._candles = {}

    def max_lev(self, coin):
        t, m = self._meta
        if time.time() - t > META_TTL or not m:
            try:
                u = self.post({"type": "meta"})["universe"]
                m = {a["name"]: float(a.get("maxLeverage") or 20) for a in u}
                self._meta = (time.time(), m)
            except Exception:
                pass
        return m.get(coin, 20.0)

    def mm(self, coin):
        """Maintenance margin rate: half the initial margin at max leverage."""
        return 1 / (2 * self.max_lev(coin))

    def candles(self, coin, days=7):
        key = (coin, days)
        hit = self._candles.get(key)
        if hit and time.time() - hit[0] < CANDLE_TTL:
            return hit[1]
        end = int(time.time() * 1000)
        try:
            rows = self.post({"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h",
                                                                "startTime": end - days * 86400_000, "endTime": end}})
            cs = [(int(r["t"]), float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"])) for r in rows]
        except Exception:
            return hit[1] if hit else []
        self._candles[key] = (time.time(), cs)
        return cs

    def swing(self, coin):
        """A normal 2-hour swing in %, from the last week of hourly candles."""
        return swing_of(self.candles(coin))

    def beta(self, coin):
        """How much this coin moves per 1% of BTC, from a week of hourly returns. Clamped to 0.3..3."""
        if coin == "BTC":
            return 1.0
        a, b = self.candles(coin), self.candles("BTC")
        return beta_of(a, b)


def swing_of(cs, hours=SWING_HOURS):
    if len(cs) < hours * 6:
        return None
    rng = []
    for i in range(0, len(cs) - hours + 1):
        w = cs[i:i + hours]
        o = w[0][1]
        if o > 0:
            rng.append((max(c[2] for c in w) - min(c[3] for c in w)) / o * 100)
    return _pctl(rng, SWING_PCTL)


def beta_of(a, b):
    bt = {c[0]: c for c in b}
    ra, rb = [], []
    for c in a:
        d = bt.get(c[0])
        if d and c[1] > 0 and d[1] > 0:
            ra.append(c[4] / c[1] - 1)
            rb.append(d[4] / d[1] - 1)
    if len(ra) < 24:
        return 1.0
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    var = sum((x - mb) ** 2 for x in rb)
    if var <= 0:
        return 1.0
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    return max(0.3, min(3.0, cov / var))


# ---------- volatility-aware levels ----------

def vol_level(dist, swing):
    """Danger by the coin's own swing: inside one normal 2h swing is a Brace, inside two is a Watch."""
    if dist is None or not swing:
        return "safe"
    if dist <= swing:
        return "danger"
    if dist <= 2 * swing:
        return "warn"
    return "safe"


# ---------- cheapest fix across a cross account ----------

def market_dist(free, cross, betas):
    """% move in BTC (with each coin following by its beta) that wipes out the free margin.
    Returns (pct, direction) where direction is 'drop' or 'pump', or (None, None) if flat."""
    expo = sum((1 if p["side"] == "long" else -1) * p["value"] * betas.get(p["coin"], 1.0) for p in cross)
    if abs(expo) < 1e-9:
        return None, None
    return free / abs(expo) * 100, ("drop" if expo > 0 else "pump")


def _ok(free, cross, betas, target):
    if free <= 0:
        return False
    for p in cross:
        if p["value"] > 0 and free / p["value"] * 100 < target:
            return False
    md, _ = market_dist(free, cross, betas)
    return md is None or md >= target


def plan_fix(positions, worst, target, mm, betas):
    """Cheapest way to get a cross account back to `target`% from liquidation, both for the worst coin on its own
    and for a market-wide move. Anchored on Hyperliquid's own liquidation price for the worst position.
    Returns {'add_usd', 'cut': {coin, side, pct, usd} or None, 'market': (pct, dir)}."""
    cross = [p for p in positions if p["margin_type"] == "cross" and p["value"] > 0]
    if worst.get("dist_pct") is None or worst not in cross:
        return None
    free = worst["dist_pct"] / 100 * worst["value"]
    out = {"market": market_dist(free, cross, betas), "target": target}
    # add margin: smallest top-up that meets every condition
    need = max([target / 100 * p["value"] for p in cross] +
               [target / 100 * abs(sum((1 if p["side"] == "long" else -1) * p["value"] * betas.get(p["coin"], 1.0)
                                       for p in cross))])
    out["add_usd"] = max(0.0, need - free)
    # cut one position by the smallest fraction that gets there; pick the one giving up the least notional
    best = None
    for j, p in enumerate(cross):
        for k in range(1, 101):
            f = k / 100
            trial = [dict(q) for q in cross]
            trial[j]["value"] = p["value"] * (1 - f)
            fr = free + mm(p["coin"]) * f * p["value"]
            trial = [q for q in trial if q["value"] > 1e-9]
            if _ok(fr, trial, betas, target):
                usd = f * p["value"]
                if best is None or usd < best["usd"]:
                    best = {"coin": p["coin"], "side": p["side"], "pct": k, "usd": usd}
                break
    if best is None:   # no single position does it: trim the whole book evenly
        for k in range(1, 101):
            f = k / 100
            fr = free + sum(mm(p["coin"]) * f * p["value"] for p in cross)
            trial = [dict(q, value=q["value"] * (1 - f)) for q in cross if q["value"] * (1 - f) > 1e-9]
            if _ok(fr, trial, betas, target):
                best = {"coin": "all", "side": "", "pct": k, "usd": f * sum(p["value"] for p in cross)}
                break
    out["cut"] = best
    return out


def fix_text(plan):
    if not plan:
        return ""
    parts = []
    c = plan.get("cut")
    if c:
        if c["coin"] == "all":
            verb = "close everything" if c["pct"] >= 100 else f"cut every position {c['pct']}%"
        else:
            verb = f"close {c['coin']} {c['side']}" if c["pct"] >= 100 else f"cut {c['coin']} {c['side']} {c['pct']}%"
        parts.append(f"{verb} (${c['usd']:,.0f})")
    if plan["add_usd"] > 0:
        parts.append(f"add ${plan['add_usd']:,.0f}")
    if not parts:
        return ""
    return "🩹 Cheapest fix: " + " · or ".join(parts) + f" → {plan['target']:g}%"


# ---------- wick test ----------

def wick_test(cs, side, lev, mm, hold_h=24, max_lev=50):
    """Every hour of the last 30 days as an entry, held `hold_h` hours: how often does `lev`x get liquidated?
    Isolated maths: liquidated once the adverse move reaches (1/lev - mm)."""
    def liq_rate(L):
        d = 1 / L - mm
        if d <= 0:
            return 1.0, 0
        n = hit = 0
        for i in range(len(cs) - hold_h):
            o = cs[i][1]
            w = cs[i + 1:i + 1 + hold_h]
            if o <= 0 or not w:
                continue
            move = (o - min(c[3] for c in w)) / o if side == "long" else (max(c[2] for c in w) - o) / o
            n += 1
            hit += move >= d
        return (hit / n if n else 0.0), n

    rate, n = liq_rate(lev)
    worst = 0.0
    for i in range(len(cs) - hold_h):
        o = cs[i][1]
        w = cs[i + 1:i + 1 + hold_h]
        if o > 0 and w:
            m = (o - min(c[3] for c in w)) / o if side == "long" else (max(c[2] for c in w) - o) / o
            worst = max(worst, m)
    safe = 0
    for L in range(1, int(max_lev) + 1):
        if liq_rate(L)[0] <= 0.05:
            safe = L
        else:
            break
    return {"rate": rate, "n": n, "worst_pct": worst * 100, "safe_lev": safe}
