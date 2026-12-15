"""Live Hyperliquid liquidations, and storm detection, from public data only.

Hyperliquid's public API has no market-wide liquidation feed, so we build one:
  1. stream the trade tape for the busiest markets (websocket "trades"),
  2. group fills by the taker (the side that crossed the book) into one order,
  3. for big orders, ask Hyperliquid for that trader's fills around that moment; a liquidation fill carries a
     "liquidation" field (the liquidated user's position is closed with a market order from their account).
Checks are rate-limited, biggest first, so on a crash day we catch the big ones and may miss small ones.

The same socket streams all mid prices, which drive storm mode (fast moves -> earlier alerts, faster checks).
"""
import collections
import json
import threading
import time

import requests

from . import config as C

WS_URL = ("wss://api.hyperliquid-testnet.xyz/ws" if C.NETWORK == "testnet" else "wss://api.hyperliquid.xyz/ws")
_S = requests.Session()


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


class Feed:
    def __init__(self, store, on_liq=None, on_storm=None, log=print, store_lock=None):
        self.store, self.on_liq, self.on_storm, self.log = store, on_liq, on_storm, log
        self.store_lock = store_lock or threading.Lock()   # the bot's lock: sqlite is shared between threads
        self.lock = threading.Lock()
        self.pending = {}                      # (user, coin, sec) -> candidate order
        self.checked = collections.deque()     # timestamps of info calls, for the rate limit
        self.seen = set()                      # tids already counted
        self.mids = {}                         # coin -> latest mid
        self.hist = {c: collections.deque() for c in ("BTC", "ETH")}   # (t, px) for storm detection
        self.storm_until = 0.0
        self.storm_why = ""
        self.recent_liq = collections.deque()  # (t, usd) for the storm trigger
        self.coins = []
        self.stats = self._load()
        self.hours = self._load_hours()

    # ------------------------------------------------------------------ stats (kept on the disk)
    def _today(self):
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _load(self):
        try:
            with self.store_lock:
                raw = self.store.get("liqstats", "")
            s = json.loads(raw or "{}")
        except Exception:
            s = {}
        if s.get("day") != self._today():
            s = {"day": self._today(), "count": 0, "usd": 0.0, "long_usd": 0.0, "short_usd": 0.0, "biggest": None, "recent": []}
        return s

    def _load_hours(self):
        """Hourly buckets {hour: [count, usd]} for a rolling 24 hours, so the site's number never resets at midnight."""
        try:
            with self.store_lock:
                raw = self.store.get("liqhours", "")
            h = {int(k): v for k, v in json.loads(raw).items()} if raw else None
        except Exception:
            h = None
        if h is None:   # first run: start from today's totals so far, filed under this hour
            h = {int(time.time() // 3600): [self.stats.get("count", 0), self.stats.get("usd", 0.0), self.stats.get("biggest")]}
        return h

    def _last24(self):
        now = int(time.time() // 3600)
        for k in [k for k in self.hours if k <= now - 24]:
            del self.hours[k]
        bigs = [v[2] for v in self.hours.values() if len(v) > 2 and v[2]]
        tb = self.stats.get("biggest")   # today's biggest also counts while it's under 24 hours old
        if tb and time.time() - tb.get("t", 0) / 1000 < 86400:
            bigs.append(tb)
        big = max(bigs, key=lambda e: e["usd"]) if bigs else None
        return sum(v[0] for v in self.hours.values()), sum(v[1] for v in self.hours.values()), big

    def _save(self):
        try:
            with self.store_lock:
                self.store.put("liqstats", json.dumps(self.stats))
        except Exception:
            pass

    def snapshot(self):
        with self.lock:
            if self.stats.get("day") != self._today():
                self.stats = self._load()
            s = dict(self.stats)
            s["count_24h"], s["usd_24h"], s["biggest_24h"] = self._last24()
            s["storm"] = self.storm()
            s["storm_why"] = self.storm_why if s["storm"] else ""
            s["btc"] = self.mids.get("BTC")
            s["eth"] = self.mids.get("ETH")
            return s

    # ------------------------------------------------------------------ storm mode
    def storm(self):
        return time.time() < self.storm_until

    def _move(self, coin, minutes):
        h = self.hist.get(coin)
        if not h:
            return 0.0
        now, px = h[-1]
        old = next((p for t, p in h if t >= now - minutes * 60), None)
        return (px - old) / old * 100 if old else 0.0

    def _check_storm(self):
        why = None
        for coin, five, fifteen in (("BTC", C.STORM_BTC_5M, C.STORM_BTC_15M), ("ETH", C.STORM_ETH_5M, C.STORM_ETH_15M)):
            m5, m15 = self._move(coin, 5), self._move(coin, 15)
            if abs(m5) >= five:
                why = f"{coin} {m5:+.1f}% in 5 min"
            elif abs(m15) >= fifteen:
                why = f"{coin} {m15:+.1f}% in 15 min"
            if why:
                break
        if not why:
            cut = time.time() - 600
            while self.recent_liq and self.recent_liq[0][0] < cut:
                self.recent_liq.popleft()
            usd = sum(u for _, u in self.recent_liq)
            if usd >= C.STORM_LIQ_10M_USD:
                why = f"${usd / 1e6:,.1f}M liquidated in 10 min"
        if why:
            was = self.storm()
            self.storm_until = time.time() + C.STORM_HOLD_MIN * 60
            self.storm_why = why
            if not was and self.on_storm:
                threading.Thread(target=self.on_storm, args=(why,), daemon=True).start()

    # ------------------------------------------------------------------ websocket
    def _top_coins(self):
        try:
            meta, ctxs = _S.post(C.API_URL + "/info", json={"type": "metaAndAssetCtxs"}, timeout=15).json()
            rows = [(u["name"], _f(c.get("dayNtlVlm"))) for u, c in zip(meta["universe"], ctxs) if not u.get("isDelisted")]
            rows.sort(key=lambda r: -r[1])
            return [r[0] for r in rows[:C.FEED_COINS]]
        except Exception as e:
            self.log("feed: couldn't load markets", e)
            return ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE"]

    def run(self):
        import websocket
        threading.Thread(target=self._checker, daemon=True).start()
        while True:
            try:
                self.coins = self._top_coins()
                ws = websocket.create_connection(WS_URL, timeout=30)
                ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "allMids"}}))
                for c in self.coins:
                    ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "trades", "coin": c}}))
                self.log(f"feed: watching {len(self.coins)} markets", flush=True)
                last_ping = time.time()
                while True:
                    if time.time() - last_ping > 40:
                        ws.send(json.dumps({"method": "ping"}))
                        last_ping = time.time()
                    raw = ws.recv()
                    if not raw:
                        continue
                    m = json.loads(raw)
                    ch = m.get("channel")
                    if ch == "trades":
                        self._on_trades(m.get("data") or [])
                    elif ch == "allMids":
                        self._on_mids((m.get("data") or {}).get("mids") or {})
            except Exception as e:
                self.log("feed: reconnecting after", repr(e)[:120])
                time.sleep(5)

    def _on_mids(self, mids):
        now = time.time()
        with self.lock:
            for k, v in mids.items():
                if not k.startswith("@"):
                    self.mids[k] = _f(v)
            for coin, h in self.hist.items():
                px = self.mids.get(coin)
                if px and (not h or now - h[-1][0] >= 5):
                    h.append((now, px))
                    while h and h[0][0] < now - 20 * 60:
                        h.popleft()
            self._check_storm()

    def _on_trades(self, trades):
        groups = {}
        for t in trades:
            users = t.get("users") or []
            if len(users) != 2:
                continue
            taker = users[0] if t.get("side") == "B" else users[1]
            key = (taker, t.get("coin"), int(t.get("time", 0)) // 1000)
            g = groups.setdefault(key, {"usd": 0.0, "sz": 0.0, "side": t.get("side"), "time": int(t.get("time", 0)), "tids": []})
            px, sz = _f(t.get("px")), _f(t.get("sz"))
            g["usd"] += px * sz
            g["sz"] += sz
            g["tids"].append(t.get("tid"))
        floor = C.FEED_CHECK_MIN_USD * (0.5 if self.storm() else 1)
        if getattr(self, "quiet", False):   # nothing posted for a while: look at smaller orders too
            floor = min(floor, C.FEED_QUIET_CHECK_MIN_USD)
        with self.lock:
            for k, g in groups.items():
                if g["usd"] < floor:
                    continue
                cur = self.pending.get(k)
                if cur:
                    cur["usd"] += g["usd"]
                    cur["sz"] += g["sz"]
                    cur["tids"] += g["tids"]
                else:
                    g["seen"] = time.time()
                    self.pending[k] = g

    # ------------------------------------------------------------------ confirm candidates
    def _checker(self):
        while True:
            time.sleep(1.0)
            try:
                self._check_one()
            except Exception as e:
                self.log("feed: check failed", repr(e)[:120])

    def _check_one(self):
        now = time.time()
        with self.lock:
            for k in [k for k, g in self.pending.items() if now - g["seen"] > 90]:
                del self.pending[k]
            ready = [(k, g) for k, g in self.pending.items() if now - g["seen"] >= 2]
            while self.checked and self.checked[0] < now - 60:
                self.checked.popleft()
            if not ready or len(self.checked) >= C.FEED_CHECKS_PER_MIN:
                return
            k, g = max(ready, key=lambda kg: kg[1]["usd"])
            del self.pending[k]
            self.checked.append(now)
        user, coin, _ = k
        fills = _S.post(C.API_URL + "/info", json={"type": "userFillsByTime", "user": user,
                                                     "startTime": g["time"] - 4000, "endTime": g["time"] + 6000}, timeout=15).json() or []
        liq = [f for f in fills if isinstance(f, dict) and f.get("liquidation") and f.get("coin") == coin
               and (f.get("liquidation") or {}).get("liquidatedUser", "").lower() == user.lower()]
        if not liq:
            return
        liq = [f for f in liq if f.get("tid") not in self.seen]
        if not liq:
            return
        usd = sum(_f(f["px"]) * _f(f["sz"]) for f in liq)
        sz = sum(_f(f["sz"]) for f in liq)
        d = liq[0].get("dir", "")
        side = "long" if ("Long" in d or g["side"] == "A") else "short"
        ev = {"coin": coin, "side": side, "usd": usd, "px": usd / sz if sz else _f(liq[0]["px"]),
              "user": user, "method": liq[0]["liquidation"].get("method"), "t": int(liq[0].get("time", g["time"]))}
        with self.lock:
            for f in liq:
                self.seen.add(f.get("tid"))
            if len(self.seen) > 50000:
                self.seen = set(list(self.seen)[-20000:])
            if self.stats.get("day") != self._today():
                self.stats = self._load()
            s = self.stats
            s["count"] += 1
            s["usd"] += usd
            s["long_usd" if side == "long" else "short_usd"] += usd
            if not s["biggest"] or usd > s["biggest"]["usd"]:
                s["biggest"] = ev
            s["recent"] = ([ev] + s["recent"])[:60]
            b = self.hours.setdefault(int(time.time() // 3600), [0, 0.0, None])
            while len(b) < 3:
                b.append(None)
            b[0] += 1; b[1] += usd
            if not b[2] or usd > b[2]["usd"]:
                b[2] = {"coin": coin, "side": side, "usd": usd}
            self._last24()
            self._save()
            try:
                with self.store_lock:
                    self.store.put("liqhours", json.dumps(self.hours))
            except Exception:
                pass
            self.recent_liq.append((time.time(), usd))
            self._check_storm()
        if self.on_liq:
            self.on_liq(ev)
