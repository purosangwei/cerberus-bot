"""Run: python tests/test_cerberus.py   (no network needed)"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["CERB_ACCOUNT"] = "0x" + "a" * 40
os.environ["CERB_OWNER_CHAT_ID"] = "1"

from cerberus import config as C          # noqa: E402
from cerberus.monitor import check        # noqa: E402
from cerberus.protect import Protector    # noqa: E402
from cerberus.risk import assess          # noqa: E402
from cerberus.store import Store          # noqa: E402

ACC = C.ACCOUNT.lower()
passed = failed = 0


def ok(name, cond, info=""):
    global passed, failed
    passed += bool(cond)
    failed += not cond
    print(("  ✔ " if cond else "  ✘ ") + name, info)


def state(mark, liq, szi=1.0, coin="ETH", margin="cross", acct=10_000, maint=1_000):
    return {"crossMarginSummary": {"accountValue": str(acct)}, "crossMaintenanceMarginUsed": str(maint),
            "withdrawable": "500",
            "assetPositions": [{"position": {"coin": coin, "szi": str(szi), "entryPx": str(mark),
                                              "positionValue": str(abs(szi) * mark), "unrealizedPnl": "0",
                                              "liquidationPx": None if liq is None else str(liq),
                                              "leverage": {"type": margin, "value": 10}, "marginUsed": "100"}}]}


print("risk maths")
a = assess(state(100, 90), 15, 8, 4, 50, 70, 85)["positions"][0]
ok("long 10% from liq = warn", abs(a["dist_pct"] - 10) < 1e-9 and a["level"] == "warn", a["dist_pct"])
a = assess(state(100, 103, szi=-2), 15, 8, 4, 50, 70, 85)["positions"][0]
ok("short 3% from liq = critical", abs(a["dist_pct"] - 3) < 1e-9 and a["level"] == "critical")
a = assess(state(100, None), 15, 8, 4, 50, 70, 85)["positions"][0]
ok("no liq price = safe", a["level"] == "safe")
acct = assess(state(100, 50, maint=9_000), 15, 8, 4, 50, 70, 85)["account"]
ok("account 90% margin used = critical", acct["level"] == "critical", acct["ratio_pct"])

print("alert flow")
s = Store()
s.add_watch("7", "0x" + "b" * 40, "test")
feed = {"st": state(100, 80)}           # 20% away: safe
fetch = lambda addr: feed["st"]
m, _ = check(s, fetch, now=1000)
ok("safe position: no alert", m == [], m)
feed["st"] = state(100, 90)             # 10%: warn
m, _ = check(s, fetch, now=1010)
ok("crossing into warn alerts once", len(m) == 1 and "Growl" in m[0][1], m)
m, _ = check(s, fetch, now=1020)
ok("no repeat while still warn", m == [], m)
feed["st"] = state(100, 97)             # 3%: critical
m, crit = check(s, fetch, now=1030)
ok("critical alerts and is reported for auto-protect", len(m) == 1 and "LIQUIDATION CLOSE" in m[0][1] and len(crit) == 1)
m, _ = check(s, fetch, now=1100)
ok("critical not repeated within 10 min", m == [])
m, _ = check(s, fetch, now=1030 + 601)
ok("critical repeated after 10 min", len(m) == 1)
feed["st"] = state(100, 95.5)           # 4.5%: danger, but inside the hysteresis band
m, _ = check(s, fetch, now=2000)
ok("no 'recovered' inside the hysteresis band", m == [], m)
feed["st"] = state(100, 70)             # 30%: clearly safe
m, _ = check(s, fetch, now=2010)
ok("recovery message when clearly safe", len(m) == 1 and "back to safe" in m[0][1], m)
feed["st"] = state(100, 97)
check(s, fetch, now=3000)
feed["st"] = {"crossMarginSummary": {"accountValue": "10000"}, "crossMaintenanceMarginUsed": "0", "assetPositions": []}
m, _ = check(s, fetch, now=3010)
ok("closed position reported", any("position closed" in t for _, t, _c in m), m)

print("auto-protect (dry run)")
p = Protector(s, exchange=None)
pos = assess(state(100, 97, szi=4), 15, 8, 4, 50, 70, 85)["positions"][0]
ok("off by default: does nothing", p.maybe_act(ACC, pos, 500) is None)
s.put("auto", "on")
msg = p.maybe_act(ACC, pos, 500)
ok("dry run describes a 25% trim", msg and "Dry run" in msg and "25%" in msg and "1 ETH" in msg, msg)
ok("cooldown blocks a second action", p.maybe_act(ACC, pos, 500) is None)
ok("never acts on other people's wallets", p.maybe_act("0x" + "c" * 40, dict(pos, coin="BTC"), 500) is None)
C.ADD_MARGIN_USD = 200
iso = assess(state(100, 97, coin="SOL", margin="isolated"), 15, 8, 4, 50, 70, 85)["positions"][0]
msg = p.maybe_act(ACC, iso, 500)
ok("isolated position: adds margin first", msg and "add $200 margin to SOL" in msg, msg)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
