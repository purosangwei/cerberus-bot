"""Aster Pro API (V3) support, offline: Aegis-made API wallet, read-only check, signing, state mapping, routing."""
import os, sys, tempfile, secrets
os.environ["CERB_VAULT_KEY"] = secrets.token_hex(32)
os.environ["CERB_ASTER"] = "owner"
os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from urllib.parse import urlparse, parse_qsl
from eth_account import Account
from eth_account.messages import encode_typed_data
from cerberus import aster as AST, binance as BN, tgformat
from cerberus.risk import assess
from cerberus.store import Store

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

USER = "0x" + "ab" * 20
SOLUSER = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"
ACCOUNT = {"totalInitialMargin": "300", "totalMaintMargin": "40", "totalMarginBalance": "900", "availableBalance": "600",
           "positions": [{"symbol": "ASTERUSDT", "positionSide": "BOTH", "initialMargin": "300", "positionAmt": "1000"}]}
RISK = [{"symbol": "ASTERUSDT", "positionAmt": "1000", "entryPrice": "1.50", "markPrice": "1.40", "unRealizedProfit": "-100",
         "liquidationPrice": "1.33", "leverage": "5", "marginType": "cross", "isolatedWallet": "0", "positionSide": "BOTH"}]

class R:
    def __init__(s, code, d): s.status_code, s._d = code, d
    def json(s): return s._d

state = {"rights": dict(canRead=True, canPerpTrade=False, canSpotTrade=False, canWithdraw=False), "approved": True, "urls": []}
def fake_get(url, timeout=None, headers=None):
    state["urls"].append(url)
    u = urlparse(url); q = dict(parse_qsl(u.query, keep_blank_values=True))
    if u.path == "/fapi/v1/ping":
        return R(200, {})
    # the signature must recover to the signer, over the query exactly as sent before &signature=
    msg = u.query.split("&signature=")[0]
    data = {"types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
            {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"}],
            "Message": [{"name": "msg", "type": "string"}]}, "primaryType": "Message",
            "domain": {"name": "AsterSignTransaction", "version": "1", "chainId": 1666,
                       "verifyingContract": "0x0000000000000000000000000000000000000000"}, "message": {"msg": msg}}
    who = Account.recover_message(encode_typed_data(full_message=data), signature=q["signature"])
    if who.lower() != q["signer"].lower() or q.get("user") not in (USER, SOLUSER) \
            or (q["user"] == USER) != (q.get("asterChain") == "Mainnet"):
        return R(400, {"code": -1022, "msg": "Signature for this request is not valid."})
    if not state["approved"]:
        return R(400, {"code": -1000, "msg": "No agent found"})
    if u.path == "/fapi/v3/agent":
        return R(200, [{"agentAddress": "0x" + "11" * 20, "canRead": True, "canPerpTrade": True},
                       dict(agentAddress=q["signer"], agentName="Aegis", **state["rights"])])
    if u.path in ("/fapi/v3/account", "/fapi/v3/accountWithJoinMargin"):
        return R(200, ACCOUNT)
    if u.path == "/fapi/v3/positionRisk":
        return R(200, RISK)
    raise AssertionError(u.path)
AST.requests.get = fake_get
AST.requests.request = lambda method, url, **k: fake_get(url, **k)

store = Store()
ks = AST.Keys(store)
i, agent = ks.pending(111)
ok("agent address made", AST.ADDR.match(agent) is not None)
ok("same address if asked twice", ks.pending(111) == (i, agent))
raw = store.db.execute("select enc_key from aster_agents").fetchone()["enc_key"]
ok("agent key stored encrypted", "0x" not in raw[:4] and len(raw) > 64)

try:
    ks.link(111, "hello"); ok("bad address refused", False)
except AST.AsterError as e:
    ok("bad address refused", "wallet address" in str(e), e)

state["approved"] = False
try:
    ks.link(111, USER); ok("not yet authorised", False)
except AST.AsterError as e:
    ok("not yet authorised", "recognise" in str(e) and "Pro API" in str(e), e)
state["approved"] = True

for k, word in (("canPerpTrade", "perps"), ("canSpotTrade", "spot"), ("canWithdraw", "withdraw")):
    state["rights"] = dict(canRead=True, canPerpTrade=False, canSpotTrade=False, canWithdraw=False, **{})
    state["rights"][k] = True
    try:
        ks.link(111, USER); ok(f"refused with {word}", False)
    except AST.AsterError as e:
        ok(f"refused with {word}", word in str(e) and "Read" in str(e), e)
ok("not linked after refusals", ks.get(i) is None)

state["rights"] = dict(canRead=True, canPerpTrade=False, canSpotTrade=False, canWithdraw=False)
ok("read-only links", ks.link(111, USER) == i and ks.get(i)[0] == USER)
ok("signed v3 reads only", all("/fapi/v3/" in x for x in state["urls"] if "signature=" in x))
ok("never touches trading paths", not any(p in x for x in state["urls"] for p in ("/order", "approveAgent", "updateAgent")))

st = ks.fetch_state(i)
ok("state is tagged Aster", st["venue"] == "aster")
a = assess(st, 15, 8, 4, 70, 85, 95)
p = a["positions"][0]
ok("position mapped", p["coin"] == "ASTER" and p["side"] == "long" and abs(p["dist_pct"] - 5.0) < 0.1, p)
ok("no false account alarm", a["account"]["level"] == "safe" if "level" in a["account"] else True, a["account"])
ok("coin links to Aster", "asterdex.com/en/futures/v1/ASTERUSDT" in tgformat._coin("ASTER", "aster"))
ok("status names Aster", "· Aster" in tgformat.status_caption(a["account"], a["positions"], "Aster"))

j, agent2 = ks.pending(111)
ok("next /aster makes a fresh wallet", j != i and agent2 != agent)
ok("ids are as:", AST.is_aster(i) and not BN.is_binance(i))
ok("owner only by default", AST.available(1, 1) and not AST.available(2, 1))

k, _ = ks.pending(222)
ok("solana login links", ks.link(222, SOLUSER) == k and ks.get(k)[0] == SOLUSER)
ok("solana reads sent without asterChain", "asterChain" not in state["urls"][-1] and SOLUSER in state["urls"][-1])

from cerberus import main as M
M._ASK = ks
ok("bot routes as: to Aster", M.fetch_state(i)["venue"] == "aster")
ok("keyed venues skip auto-save", M.keyed(i) and M.keyed("bn:1234") and not M.keyed("0x" + "1" * 40))
ok("forget", ks.forget(i) == 1 and ks.get(i) is None)

print("\n" + ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
