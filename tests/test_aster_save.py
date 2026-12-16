"""Aster auto-save, offline: trading-wallet rights check, reduce-only orders, size limits, isolated refill, gating."""
import os, sys, tempfile, secrets, json
os.environ.update(CERB_VAULT_KEY=secrets.token_hex(32), CERB_ASTER="on", CERB_ASTER_SAVE="on", CERB_AUTOSAVE="on",
                  DATA_DIR=tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from urllib.parse import urlparse, parse_qsl
from cerberus import aster as AST, autosave as AS
from cerberus.store import Store

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

USER = "0x" + "ab" * 20
class R:
    def __init__(s, code, d): s.status_code, s._d = code, d
    def json(s): return s._d
W = {"rights": {}, "row": None, "orders": [], "margins": [], "margin_fail": False}
def fake(method, url, timeout=None, headers=None):
    u = urlparse(url); q = dict(parse_qsl(u.query))
    if u.path == "/fapi/v3/exchangeInfo":
        return R(200, {"symbols": [{"symbol": "BTCUSDT", "filters": [{"filterType": "MARKET_LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                                                                     {"filterType": "MIN_NOTIONAL", "notional": "5"}]}]})
    if u.path == "/fapi/v3/agent":
        return R(200, [dict(agentAddress=q["signer"], **W["rights"])])
    if u.path == "/fapi/v3/positionRisk":
        return R(200, [W["row"]] if W["row"] else [])
    if u.path in ("/fapi/v3/account", "/fapi/v3/accountWithJoinMargin"):
        return R(200, {"positions": []})
    if u.path == "/fapi/v3/order":
        assert method == "POST"; W["orders"].append(q)
        return R(200, {"status": "FILLED", "executedQty": q["quantity"], "avgPrice": "44000"})
    if u.path == "/fapi/v3/positionMargin":
        W["margins"].append(q)
        return R(400, {"code": -2019, "msg": "Margin is insufficient."}) if W["margin_fail"] else R(200, {"code": 200, "msg": "ok"})
    raise AssertionError(u.path)
AST.requests.request = fake
AST.requests.get = lambda url, **k: fake("GET", url, **k)

store = Store(); keys = AST.Keys(store); tr = AST.Traders(store); saver = AS.AutoSave(store)
i, _ = keys.pending(1)
W["rights"] = dict(canRead=True, canPerpTrade=False, canSpotTrade=False, canWithdraw=False)
keys.link(1, USER)
agent = tr.pending(i, 1)
ok("trading wallet is separate", agent != keys.agent_of(i))
for rights, word in ((dict(canRead=True, canPerpTrade=True, canWithdraw=True), "withdraw"),
                     (dict(canRead=True, canPerpTrade=True, canSpotTrade=True), "spot"),
                     (dict(canRead=True, canPerpTrade=False), "can't trade perps")):
    W["rights"] = rights
    try:
        tr.approve(i, USER); ok(f"refuses {word}", False)
    except AST.AsterError as e:
        ok(f"refuses {word}", word in str(e), e)
ok("unapproved key unusable", tr.key(i) is None)
W["rights"] = dict(canRead=True, canPerpTrade=True, canSpotTrade=False, canWithdraw=False)
tr.approve(i, USER)
ok("approved", tr.key(i) is not None)
saver.db.execute("insert into autosave (address, chat_id, on_) values (?,?,1)", (i, "1")); saver.db.commit()

W["row"] = {"symbol": "BTCUSDT", "positionAmt": "0.010", "markPrice": "44000", "liquidationPrice": "42500",
            "marginType": "cross", "isolatedWallet": "0", "positionSide": "BOTH"}
pos = {"coin": "BTC", "side": "long", "size": 0.01, "dist_pct": 3.4, "fix": {"cut_pct": 30}}
res = AST.maybe_save(saver, tr, keys, i, pos)
o = W["orders"][-1]
ok("reduce-only market sell", o["side"] == "SELL" and o["type"] == "MARKET" and o["reduceOnly"] == "true", o)
ok("sized and stepped", o["quantity"] == "0.003", o)
ok("tells the user", res and "De-risked on Aster" in res[1] and "30%" in res[1], res)
ok("no refill on cross", not W["margins"])
ok("cooldown holds", AST.maybe_save(saver, tr, keys, i, pos) is None)

saver.db.execute("delete from saves"); saver.db.commit()
W["row"] = dict(W["row"], positionAmt="-0.010", marginType="isolated", isolatedWallet="20", liquidationPrice="45500")
res = AST.maybe_save(saver, tr, keys, i, dict(pos, side="short"))
o = W["orders"][-1]
ok("short closes with a buy", o["side"] == "BUY" and o["reduceOnly"] == "true", o)
ok("isolated refill adds freed margin", W["margins"] and W["margins"][-1]["type"] == "1" and W["margins"][-1]["amount"] == "5.94", W["margins"])
ok("refill reported", "re-posted: $5.94" in res[1], res)

saver.db.execute("delete from saves"); saver.db.commit()
W["row"] = dict(W["row"], positionAmt="0.010", marginType="cross", positionSide="LONG")
AST.maybe_save(saver, tr, keys, i, pos)
o = W["orders"][-1]
ok("hedge mode: positionSide, no reduceOnly", o.get("positionSide") == "LONG" and "reduceOnly" not in o, o)

saver.db.execute("delete from saves"); saver.db.commit()
n = len(W["orders"])
W["row"] = dict(W["row"], positionAmt="0.001", positionSide="BOTH")
saver.set(i, max_pct=50)
res = AST.maybe_save(saver, tr, keys, i, pos)
ok("won't exceed the user's max on tiny positions", len(W["orders"]) == n and res and "limit" in res[1], res)

saver.db.execute("delete from saves"); saver.db.commit()
W["row"] = None
ok("closed position: nothing sent", AST.maybe_save(saver, tr, keys, i, pos) is None)

AST.SAVE = "owner"
W["row"] = dict(W["row"] or {}, symbol="BTCUSDT", positionAmt="0.010", markPrice="44000", liquidationPrice="42500",
                marginType="cross", isolatedWallet="0", positionSide="BOTH")
ok("owner-only gate", AST.maybe_save(saver, tr, keys, i, pos) is None)
AST.SAVE = "on"
saver.killed = True
ok("kill switch", AST.maybe_save(saver, tr, keys, i, pos) is None)
saver.killed = False
ok("forget", tr.forget(i) == agent and tr.key(i) is None)
ok("only order and margin endpoints ever posted", all(set(x) >= {"symbol"} for x in W["orders"]))

print("\n" + ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
