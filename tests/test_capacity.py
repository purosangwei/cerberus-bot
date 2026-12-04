"""The scheduler on a virtual clock: the Hyperliquid budget always holds, wallets near liquidation are checked
every ~5 s, comfortable ones back off, and a price crash pulls comfortable wallets forward from live prices."""
import os, sys, tempfile, collections
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
from cerberus import monitor as M, store as S, config as C

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

PX = {"ETH": 100.0}
def state(liq):
    mark = PX["ETH"]
    return {"marginSummary": {"accountValue": "1000"}, "crossMaintenanceMarginUsed": "10", "withdrawable": "0",
            "assetPositions": [{"position": {"coin": "ETH", "szi": "1", "positionValue": str(mark), "liquidationPx": str(liq),
                                              "leverage": {"type": "cross", "value": 10}, "entryPx": "100", "unrealizedPnl": "0"}}]}

def run(n_danger, n_mid, n_comfy, seconds, crash_at=None, crash_px=None):
    M._NEXT.clear(); M._LAST.clear(); M._HIST.clear(); PX["ETH"] = 100.0
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    st = S.Store(os.path.join(tempfile.mkdtemp(), "c.db"))
    liqs = {}
    for i in range(n_danger + n_mid + n_comfy):
        a = "0x" + f"{i:040x}"
        st.add_watch(1000 + i, a, "")
        liqs[a] = 97.0 if i < n_danger else 75.0 if i < n_danger + n_mid else 50.0
    st.commit()
    calls, per_min, first_after_crash = collections.Counter(), collections.Counter(), {}
    t0 = t = 1_000_000.0
    budget = max(1, int(C.MONITOR_FETCH_PER_MIN * C.TICK_SEC / 60))
    while t < t0 + seconds:
        if crash_at is not None and t >= t0 + crash_at:
            PX["ETH"] = crash_px
        addrs = M.due(st, t, budget, mids={"ETH": PX["ETH"]})
        for a in addrs:
            calls[a] += 1; per_min[int((t - t0) // 60)] += 1
            if crash_at is not None and t >= t0 + crash_at and a not in first_after_crash:
                first_after_crash[a] = t - (t0 + crash_at)
        if addrs:
            M.check(st, lambda a: state(liqs[a]), now=t, only=set(addrs))
        t += C.TICK_SEC
    return liqs, calls, per_min, first_after_crash

def gap(liqs, calls, liq, secs):
    ws = [a for a in liqs if liqs[a] == liq]
    return secs / (sum(calls[a] for a in ws) / len(ws))

# realistic launch: 300 wallets, 10 near liquidation, 60 middling, 230 comfortable
liqs, calls, per_min, _ = run(10, 60, 230, 600)
ok("300 wallets: budget holds", max(per_min.values()) <= C.MONITOR_FETCH_PER_MIN, max(per_min.values()))
g1, g2, g3 = gap(liqs, calls, 97.0, 600), gap(liqs, calls, 75.0, 600), gap(liqs, calls, 50.0, 600)
ok("300 wallets: near liquidation every ~5 s", g1 <= 6.5, g1)
ok("300 wallets: middling within ~45 s", g2 <= 46, g2)
ok("300 wallets: comfortable within ~4 min", g3 <= 260, g3)
print(f"   300 wallets: danger {g1:.1f}s, middling {g2:.0f}s, comfortable {g3:.0f}s, peak {max(per_min.values())}/min")

# stress: 1000 wallets, 25 near liquidation. Budget still holds and the at-risk ones come first
liqs, calls, per_min, _ = run(25, 175, 800, 900)
ok("1000 wallets: budget holds", max(per_min.values()) <= C.MONITOR_FETCH_PER_MIN, max(per_min.values()))
g1 = gap(liqs, calls, 97.0, 900)
ok("1000 wallets: near liquidation still every ~10 s or better", g1 <= 10.5, g1)
ok("1000 wallets: every wallet checked within 15 minutes of a cold start", all(calls[a] > 0 for a in liqs))
print(f"   1000 wallets: danger {g1:.1f}s, middling {gap(liqs, calls, 75.0, 900):.0f}s, comfortable {gap(liqs, calls, 50.0, 900):.0f}s")

# crash: comfortable wallets (liq 50) on a 3-minute schedule; price drops 100 -> 53 at t=100 s
liqs, calls, per_min, fa = run(0, 0, 200, 200, crash_at=100, crash_px=53.0)
comfy = [a for a in liqs]
worst = max(fa.get(a, 999) for a in comfy)
# 200 wallets all go critical at once: the budget (12 a tick) means a full sweep takes ~42 s, and nobody is skipped
ok("crash: every wallet re-checked within one budget sweep of the drop", worst <= 45, worst)
print(f"   crash: all 200 re-checked within {worst:.1f}s of the drop")

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
