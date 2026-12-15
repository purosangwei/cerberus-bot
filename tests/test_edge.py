"""Volatility levels, the cheapest-fix solver and the wick test, on synthetic data."""
import os, sys, math
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cerberus import edge
from cerberus.risk import describe, market_line

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

def candles(n, swing_pct, drift=0.0, t0=0):
    out, px = [], 100.0
    for i in range(n):
        o = px; c = o * (1 + drift + (swing_pct / 200) * math.sin(i))
        h, l = max(o, c) * (1 + swing_pct / 400), min(o, c) * (1 - swing_pct / 400)
        out.append((t0 + i * 3600_000, o, h, l, c)); px = c
    return out

# swing
calm, wild = candles(168, 1.0), candles(168, 8.0)
s1, s2 = edge.swing_of(calm), edge.swing_of(wild)
ok("wild coin has a bigger normal swing", s2 > 4 * s1, (s1, s2))
ok("vol level: inside one swing is a Brace", edge.vol_level(3, 4) == "danger")
ok("vol level: inside two swings is a Watch", edge.vol_level(7, 4) == "warn")
ok("vol level: far away is safe", edge.vol_level(20, 4) == "safe")
ok("beta of a coin against itself is 1", abs(edge.beta_of(wild, wild) - 1) < 1e-9)

# cheapest fix: cross account, ETH long close to liq, SOL long big winner, both falling with BTC
pos = [{"coin": "ETH", "side": "long", "value": 50000, "dist_pct": 5.0, "margin_type": "cross", "level": "danger"},
       {"coin": "SOL", "side": "long", "value": 5000, "dist_pct": 50.0, "margin_type": "cross", "level": "safe"}]
mm = lambda c: 0.01
betas = {"ETH": 1.0, "SOL": 1.5}
plan = edge.plan_fix(pos, pos[0], 15, mm, betas)
free = 0.05 * 50000
md, d = plan["market"]
ok("market-wide distance accounts for both longs and beta", abs(md - free / (50000 + 7500) * 100) < 1e-6 and d == "drop", plan["market"])
ok("add-margin meets the stricter of coin and market targets", abs(plan["add_usd"] - (0.15 * 57500 - free)) < 1e-6, plan["add_usd"])
c = plan["cut"]
ok("a cut is found", c is not None, plan)
# verify the chosen cut really reaches the target
trial = [dict(p) for p in pos]
j = [p["coin"] for p in pos].index(c["coin"])
trial[j]["value"] *= (1 - c["pct"] / 100)
fr = free + 0.01 * c["pct"] / 100 * pos[j]["value"]
ok("the chosen cut gets every check back to target", edge._ok(fr, [t for t in trial if t["value"] > 0], betas, 15))
# and one percent less would not
if c["pct"] > 1:
    t2 = [dict(p) for p in pos]; t2[j]["value"] *= (1 - (c["pct"] - 1) / 100)
    ok("one percent less isn't enough", not edge._ok(free + 0.01 * (c["pct"] - 1) / 100 * pos[j]["value"], t2, betas, 15))
ok("fix text names the move", "Cheapest fix" in edge.fix_text(plan) and c["coin"] in edge.fix_text(plan), edge.fix_text(plan))
ok("a short hedge lowers market exposure",
   edge.market_dist(1000, [{"coin": "ETH", "side": "long", "value": 10000}, {"coin": "BTC", "side": "short", "value": 5000}], {})[0] == 20.0)
ok("market line reads plainly", "BTC drop" in market_line({"market": (6.25, "drop")}))

# when no single cut is enough, the whole book is trimmed evenly
pos2 = [{"coin": "ETH", "side": "long", "value": 50000, "dist_pct": 2.0, "margin_type": "cross", "level": "critical"},
        {"coin": "SOL", "side": "long", "value": 50000, "dist_pct": 2.0, "margin_type": "cross", "level": "critical"}]
p2 = edge.plan_fix(pos2, pos2[0], 8, mm, {"ETH": 1.0, "SOL": 1.0})
ok("falls back to trimming everything", p2["cut"] and p2["cut"]["coin"] == "all", p2)
ok("fallback text reads plainly", "every position" in edge.fix_text(p2) or "close everything" in edge.fix_text(p2), edge.fix_text(p2))

# describe shows the swing
p = {"coin": "SOL", "side": "long", "lev": 10, "margin_type": "cross", "mark": 100, "liq": 97, "dist_pct": 3.0,
     "pnl": -50, "level": "danger", "swing": 4.0}
ok("describe says a normal swing reaches liquidation", "one swing reaches" in describe(p).lower(), describe(p))

# wick test
down = candles(720, 2.0, drift=-0.002)
r_hi = edge.wick_test(down, "long", 40, 0.0125, 24, 50)
r_lo = edge.wick_test(down, "long", 2, 0.0125, 24, 50)
ok("high leverage long in a falling market gets wicked out often", r_hi["rate"] > 0.5, r_hi)
ok("2x survives", r_lo["rate"] == 0, r_lo)
ok("safe leverage sits between", 2 <= r_hi["safe_lev"] < 40, r_hi)
ok("shorts do fine in the same market", edge.wick_test(down, "short", 10, 0.0125, 24, 50)["rate"] < r_hi["rate"])

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
