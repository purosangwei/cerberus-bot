"""Aster read-only support, offline: the read-only key test, encrypted storage, state mapping, routing and labels."""
import os, sys, tempfile, secrets
os.environ["CERB_VAULT_KEY"] = secrets.token_hex(32)
os.environ["CERB_ASTER"] = "owner"
os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cerberus import aster as AST, binance as BN, tgformat
from cerberus.risk import assess
from cerberus.store import Store

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

ACCOUNT = {"totalInitialMargin": "300", "totalMaintMargin": "40", "totalMarginBalance": "900", "availableBalance": "600",
           "positions": [{"symbol": "ASTERUSDT", "positionSide": "BOTH", "initialMargin": "300", "positionAmt": "1000"}]}
RISK = [{"symbol": "ASTERUSDT", "positionAmt": "1000", "entryPrice": "1.50", "markPrice": "1.40", "unRealizedProfit": "-100",
         "liquidationPrice": "1.33", "leverage": "5", "marginType": "cross", "isolatedWallet": "0", "positionSide": "BOTH"}]

PERM = BN.BinanceError("Binance didn't accept that key. Check you copied the API key and secret correctly, and that reading is enabled.")
calls = []
def fake_get(base, path, key, secret, params=None, signed=True):
    calls.append((base, path))
    if path in ("/fapi/v4/account", "/fapi/v2/account"):
        if key == "bad":
            raise PERM
        return ACCOUNT
    if path == "/fapi/v2/positionRisk":
        return RISK
    if path == "/fapi/v1/positionMargin/history":
        if fake_get.mode == "readonly":
            raise PERM                                   # -2015: no rights for a TRADE endpoint
        if fake_get.mode == "odd":
            raise BN.BinanceError("Binance said: Illegal characters found in parameter")
        return []                                        # a trading key gets an answer
    raise AssertionError(path)
BN._get = fake_get

fake_get.mode = "readonly"
ok("read-only key accepted", AST.check_key("k" * 64, "s" * 64) is True)
ok("asks Aster, not Binance", all(b == AST.FAPI for b, _ in calls), calls)
fake_get.mode = "trade"
try:
    AST.check_key("k" * 64, "s" * 64); ok("trading key refused", False)
except AST.AsterError as e:
    ok("trading key refused", "can trade" in str(e), e)
fake_get.mode = "odd"
try:
    AST.check_key("k" * 64, "s" * 64); ok("unclear answer refused", False)
except AST.AsterError as e:
    ok("unclear answer refused", "read-only" in str(e), e)
try:
    AST.check_key("bad", "s" * 64); ok("wrong key refused", False)
except AST.AsterError as e:
    ok("wrong key refused, worded for Aster", "Aster" in str(e) and "Binance" not in str(e), e)

st = AST.fetch("k", "s")
ok("state is tagged Aster", st["venue"] == "aster")
a = assess(st, 15, 8, 4, 70, 85, 95)
p = a["positions"][0]
ok("position mapped", p["coin"] == "ASTER" and p["side"] == "long" and abs(p["dist_pct"] - 5.0) < 0.1, p)
ok("position carries the venue", p["venue"] == "aster")
ok("coin links to Aster", "asterdex.com/en/futures/v1/ASTERUSDT" in tgformat._coin("ASTER", "aster"))
cap = tgformat.status_caption(a["account"], a["positions"], "Aster")
ok("status names Aster", "· Aster" in cap, cap)

store = Store()
ks = AST.Keys(store)
i = ks.add(111, "k" * 64, "s" * 64)
ok("ids are as:", i.startswith("as:") and AST.is_aster(i) and not BN.is_binance(i))
raw = store.db.execute("select enc_key, enc_secret from aster_keys").fetchone()
ok("stored encrypted", "k" * 64 not in raw["enc_key"] and "s" * 64 not in raw["enc_secret"])
ok("round trip", ks.get(i) == ("k" * 64, "s" * 64))
ok("per chat", ks.for_chat(111) == [i] and ks.for_chat(222) == [])
ok("forget", ks.forget(i) == 1 and ks.get(i) is None)

ok("owner only by default", AST.available(1, 1) and not AST.available(2, 1))

from cerberus import main as M
M._ASK = ks
j = ks.add(111, "k" * 64, "s" * 64)
ok("bot routes as: to Aster", M.fetch_state(j)["venue"] == "aster")
ok("keyed venues skip auto-save", M.keyed(j) and M.keyed("bn:1234") and not M.keyed("0x" + "1" * 40))

print("\n" + ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
