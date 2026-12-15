"""Binance read-only support, offline: key checks, encrypted storage, state mapping into the risk engine."""
import os, sys, tempfile, secrets
os.environ["CERB_VAULT_KEY"] = secrets.token_hex(32)
os.environ["CERB_BINANCE"] = "on"
os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cerberus import binance as BN, tgformat
from cerberus.risk import assess
from cerberus.store import Store

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

READ_ONLY = {"ipRestrict": False, "enableReading": True, "enableWithdrawals": False, "enableInternalTransfer": False,
             "enableMargin": False, "enableFutures": False, "permitsUniversalTransfer": False, "enableVanillaOptions": False,
             "enableFixApiTrade": False, "enableFixReadOnly": True, "enableSpotAndMarginTrading": False,
             "enablePortfolioMarginTrading": False}
ACCOUNT = {"totalInitialMargin": "1520.4", "totalMaintMargin": "410.2", "totalMarginBalance": "2600.0",
           "availableBalance": "1079.6", "positions": [
               {"symbol": "ETHUSDT", "positionSide": "BOTH", "initialMargin": "1210.4", "positionAmt": "4.2"},
               {"symbol": "SOLUSDT", "positionSide": "BOTH", "initialMargin": "310.0", "positionAmt": "-20"},
               {"symbol": "BTCUSDT", "positionSide": "BOTH", "initialMargin": "0", "positionAmt": "0"}]}
RISK = [{"symbol": "ETHUSDT", "positionAmt": "4.2", "entryPrice": "1850.0", "markPrice": "1812.0",
         "unRealizedProfit": "-159.6", "liquidationPrice": "1754.0", "leverage": "20", "marginType": "cross",
         "isolatedWallet": "0", "positionSide": "BOTH", "notional": "7610.4"},
        {"symbol": "SOLUSDT", "positionAmt": "-20", "entryPrice": "150", "markPrice": "155", "unRealizedProfit": "-100",
         "liquidationPrice": "175.2", "leverage": "10", "marginType": "isolated", "isolatedWallet": "310",
         "positionSide": "BOTH", "notional": "-3100"},
        {"symbol": "BTCUSDT", "positionAmt": "0", "markPrice": "44000", "liquidationPrice": "0", "leverage": "20",
         "marginType": "cross", "positionSide": "BOTH"}]

calls = []
def fake_get(base, path, key, secret, params=None, signed=True):
    calls.append(path)
    if path == "/sapi/v1/account/apiRestrictions":
        return fake_get.restr
    if path == "/fapi/v2/account":
        return ACCOUNT
    if path == "/fapi/v2/positionRisk":
        return RISK
    raise AssertionError(path)
fake_get.restr = READ_ONLY
BN._get = fake_get

# key checks
try:
    BN.check_key("k" * 64, "s" * 64); ok("read-only key accepted", True)
except BN.BinanceError as e:
    ok("read-only key accepted", False, e)
for perm, word in (("enableFutures", "futures trading"), ("enableWithdrawals", "withdrawals"),
                   ("enableSpotAndMarginTrading", "spot")):
    fake_get.restr = dict(READ_ONLY, **{perm: True})
    try:
        BN.check_key("k" * 64, "s" * 64); ok(f"key with {perm} refused", False)
    except BN.BinanceError as e:
        ok(f"key with {perm} refused", word in str(e), e)
fake_get.restr = dict(READ_ONLY, enableAlphaWithdrawals=True)
try:
    BN.check_key("k" * 64, "s" * 64); ok("unknown new permission refused", False)
except BN.BinanceError as e:
    ok("unknown new permission refused", "AlphaWithdrawals" in str(e), e)
fake_get.restr = dict(READ_ONLY, enableSymbolWhitelist=True)
try:
    BN.check_key("k" * 64, "s" * 64); ok("symbol whitelist allowed", True)
except BN.BinanceError as e:
    ok("symbol whitelist allowed", False, e)
fake_get.restr = dict(READ_ONLY, enableReading=False)
try:
    BN.check_key("k" * 64, "s" * 64); ok("key without reading refused", False)
except BN.BinanceError:
    ok("key without reading refused", True)
fake_get.restr = READ_ONLY

ok("friendly error for a bad key", "didn't accept" in BN._friendly({"code": -2015, "msg": "Invalid API-key"}, 401))
ok("friendly error for blocked location", "location" in BN._friendly({"code": 0, "msg": "Service unavailable from a restricted location"}, 451))

# storage
store = Store(os.path.join(os.environ["DATA_DIR"], "t.db"))
keys = BN.Keys(store)
i = keys.add(7, "APIKEY" * 10, "SECRET" * 10)
ok("id looks like a watch address", i.startswith("bn:") and BN.is_binance(i))
row = store.db.execute("select * from binance_keys where id=?", (i,)).fetchone()
ok("key and secret stored encrypted", "APIKEY" not in row["enc_key"] and "SECRET" not in row["enc_secret"])
ok("decrypts back", keys.get(i) == ("APIKEY" * 10, "SECRET" * 10))

# mapping into the risk engine
st = keys.fetch_state(i)
a = assess(st, 15, 8, 4, 50, 70, 85)
ps = {p["coin"]: p for p in a["positions"]}
ok("two open positions, zero-size BTC skipped", set(ps) == {"ETH", "SOL"}, list(ps))
eth = ps.get("ETH", {})
ok("ETH long, 20x cross", eth.get("side") == "long" and eth.get("lev") == 20 and eth.get("margin_type") == "cross", eth)
ok("ETH distance to liq = (1812-1754)/1812", abs(eth.get("dist_pct", 0) - (1812 - 1754) / 1812 * 100) < 1e-6, eth.get("dist_pct"))
ok("ETH at Shield level (3.2%)", eth.get("level") == "critical")
sol = ps.get("SOL", {})
ok("SOL short isolated, margin from isolatedWallet", sol.get("side") == "short" and sol.get("margin_type") == "isolated"
   and sol.get("margin_used") == 310, sol)
ok("SOL distance = (175.2-155)/155", abs(sol.get("dist_pct", 0) - (175.2 - 155) / 155 * 100) < 1e-6)
ok("account value and maintenance ratio", a["account"]["value"] == 2600 and abs(a["account"]["ratio_pct"] - 410.2 / 2600 * 100) < 1e-6)
ok("positions tagged as Binance", eth.get("venue") == "binance")
ok("alert links to Binance, not Hyperliquid", "binance.com/en/futures/ETHUSDT" in tgformat.alert(eth, "Binance"))

keys.prune(7, set())
ok("prune deletes keys no longer watched", keys.get(i) is None)

print("\n" + ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
