"""Liquidation feed: a known Hyperliquid liquidation goes through detection and stats (needs network)."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from cerberus.store import Store
from cerberus.liqfeed import Feed

got = []
f = Feed(Store(os.path.join(os.environ["DATA_DIR"], "t.db")), on_liq=got.append, log=lambda *a, **k: None)
# APE long liquidated by market order on 3 Dec 2026 (taker sold; seen in HLP's fills)
user, t = "0x2013268bfcd3edddb21da001eaefa31e5e5bb881", 1796303621524
f.pending[(user, "APE", t // 1000)] = {"usd": 54.8, "sz": 1057.8, "side": "A", "time": t, "tids": [], "seen": __import__("time").time() - 5}
f._check_one()
ok = len(got) == 1 and got[0]["coin"] == "APE" and got[0]["side"] == "long" and got[0]["method"] == "market"
st = f.snapshot()
ok = ok and st["count"] == 1 and st["long_usd"] > 0 and st["recent"][0]["coin"] == "APE"
# the same fills again must not double count
f.pending[(user, "APE", t // 1000)] = {"usd": 54.8, "sz": 1057.8, "side": "A", "time": t, "tids": [], "seen": __import__("time").time() - 5}
f._check_one()
ok = ok and f.snapshot()["count"] == 1
# storm: a fast BTC move turns it on
import time
storms = []
f.on_storm = storms.append
now = time.time()
f.hist["BTC"].extend([(now - 240, 50000.0), (now, 49000.0)])
f._check_storm()
time.sleep(0.2)
ok = ok and f.storm() and storms and "BTC" in storms[0]
print("feed test:", "PASS" if ok else "FAIL", got[:1], storms[:1])
sys.exit(0 if ok else 1)
