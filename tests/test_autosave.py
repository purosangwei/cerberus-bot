"""Auto-save: key vault, link tokens, approve signature checks and the reduce-only action, all offline."""
import os, sys, tempfile, time, secrets
os.environ["CERB_AUTOSAVE"] = "on"
os.environ["CERB_VAULT_KEY"] = secrets.token_hex(32)
os.environ["DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from eth_account import Account
from eth_account.messages import encode_typed_data
from cerberus import autosave as AS
from cerberus.store import Store

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

ok("vault round trip", AS.unseal(AS.seal("0xabc")) == "0xabc")
blob = AS.seal("secret")
ok("vault blob doesn't contain the key", "secret" not in blob)

store = Store(os.path.join(os.environ["DATA_DIR"], "t.db"))
sv = AS.AutoSave(store)
main = Account.create()
addr = main.address.lower()
link = sv.start_link(111, addr)
t = link.split("#t=")[1]
tok = sv.read_token(t)
ok("link token reads back", tok and tok["address"] == addr and tok["chat"] == "111", tok)
ok("tampered token rejected", sv.read_token(t[:-3] + ("AAA" if not t.endswith("AAA") else "BBB")) is None)
ok("stored key is encrypted", "0x" not in sv.agent(addr)["enc"])
ok("agent key decrypts to the agent address",
   Account.from_key(AS.unseal(sv.agent(addr)["enc"])).address == tok["agent"])

def sign_like_browser(acct, chain_hex, tok, nonce):
    action = {"type": "approveAgent", "agentAddress": tok["agent"], "agentName": tok["name"], "nonce": nonce,
              "signatureChainId": chain_hex, "hyperliquidChain": "Mainnet"}
    msg = encode_typed_data(full_message=AS.approve_payload(action))
    s = acct.sign_message(msg)
    return action, {"r": hex(s.r), "s": hex(s.s), "v": s.v}

# matches the Hyperliquid SDK's own signer
from hyperliquid.utils.signing import sign_agent
nonce = int(time.time() * 1000)
act = {"type": "approveAgent", "agentAddress": tok["agent"], "agentName": tok["name"], "nonce": nonce}
sdk_sig = sign_agent(main, act, True)
ok("recovers the SDK's approveAgent signature", (AS.recover_approve(act, sdk_sig) or "").lower() == addr)

action, sig = sign_like_browser(main, "0x1", tok, nonce)
ok("recovers a browser-style signature on another chain id", (AS.recover_approve(action, sig) or "").lower() == addr)

sent = []
class R:
    def __init__(self, j): self.j = j
    def json(self): return self.j
AS.requests.post = lambda url, json=None, timeout=None: (sent.append(json), R({"status": "ok", "response": {"type": "default"}}))[1]

other = Account.create()
a2, s2 = sign_like_browser(other, "0x1", tok, nonce)
code, body, chat = sv.finish_link(t, a2, s2, nonce)
ok("wrong wallet's signature is refused", code == 400 and not sent, body)
bad = dict(action, agentAddress=Account.create().address)
code, body, chat = sv.finish_link(t, bad, sig, nonce)
ok("approval for a different agent is refused", code == 400 and not sent, body)
code, body, chat = sv.finish_link(t, dict(action, extra=1), sig, nonce)
ok("extra fields refused", code == 400 and not sent)
code, body, chat = sv.finish_link(t, action, sig, nonce)
ok("good approval forwarded to Hyperliquid", code == 200 and chat == "111" and len(sent) == 1, body)
ok("forwarded payload is the signed action", sent and sent[0]["action"] == action and sent[0]["signature"] == sig)
ok("wallet linked and auto-save on", sv.agent(addr)["approved"] == 1 and sv.rule(addr)["on_"] == 1)

# acting
calls = []
class Info:
    asset_to_sz_decimals = {0: 3}
    def name_to_asset(self, c): return 0
class Ex:
    info = Info()
    def market_close(self, coin, sz=None, slippage=None):
        calls.append((coin, sz, slippage))
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"filled": {"avgPx": "2100.5", "totalSz": str(sz)}}]}}}
    def order(self, *a, **k): raise AssertionError("auto-save must never place a plain order")
fx = lambda ag, a: Ex()

pos = {"coin": "ETH", "side": "long", "size": 10.0, "fix": {"cut_pct": 31.2, "cut": None}}
r = sv.maybe_save(addr, pos, fx)
ok("closes the fix amount, rounded down", calls and calls[-1][0] == "ETH" and abs(calls[-1][1] - 3.2) < 1e-9, calls)
ok("tells the user what it did", r and r[0] == "111" and "32%" in r[1] and "2100.5" in r[1], r)
n = len(calls)
sv.maybe_save(addr, pos, fx)
ok("cooldown: no second cut on the same coin", len(calls) == n)
pos2 = {"coin": "SOL", "side": "short", "size": 100.0, "fix": {"cut": {"coin": "SOL", "pct": 90}}}
sv.maybe_save(addr, pos2, fx)
ok("capped at the user's max (50%)", calls[-1][0] == "SOL" and abs(calls[-1][1] - 50) < 1e-9, calls[-1])
for c in ("BTC", "HYPE", "XRP", "DOGE"):
    sv.maybe_save(addr, dict(pos, coin=c), fx)
ok("daily cap of 4", len(calls) == 4, len(calls))

sv.db.execute("delete from saves"); sv.db.commit()
sv.set(addr, on_=0); n = len(calls)
sv.maybe_save(addr, pos, fx)
ok("off means off", len(calls) == n)
sv.set(addr, on_=1); sv.killed = True
sv.maybe_save(addr, pos, fx)
ok("kill switch stops everything", len(calls) == n)
sv.killed = False
sv.maybe_save(addr, pos, fx)
ok("back on after unkill", len(calls) == n + 1)
sv.forget(addr)
sv.db.execute("delete from saves"); sv.db.commit()
sv.maybe_save(addr, pos, fx)
ok("forget deletes the key and stops", len(calls) == n + 1 and sv.agent(addr) is None)

AS.ENABLED = "owner"
ok("owner mode: only the owner", not AS.available(222))
AS.ENABLED = "off"
ok("off: nobody", not AS.available(111))

print("\n" + ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
