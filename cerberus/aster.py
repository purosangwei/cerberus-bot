"""Aster perpetuals (BNB Chain), read-only, through Aster's Pro API (V3).

Aster stopped issuing key-and-secret API keys on 25 Mar 2026. The Pro API signs every request with an "API wallet"
(an agent): an EVM address the user authorises on asterdex.com, with its own permissions (read, perps trading, spot
trading, withdrawal) and its own private key.

How Aegis uses it, so no private key ever passes through Telegram:
  1. Aegis generates an agent wallet for the chat and keeps its private key encrypted with the vault key.
  2. The user authorises that address on Aster (API Management > Pro API > Authorise New API Wallet), Read only.
  3. The user sends their Aster login wallet address. Aegis asks Aster for that account's API wallets
     (GET /fapi/v3/agent) and accepts the link only if its agent is there with Read and nothing else.
Each linked account is watched under the address "as:<id>".

Signing follows Aster's own demo (asterdex/api-docs, demo/aster-code.py): the query string, joined as written,
is signed as EIP-712 typed data {msg: <query>} in domain AsterSignTransaction v1, chainId 1666.
"""
import json
import math
import os
import re
import secrets
import time

import requests

from . import autosave as AS
from . import config as C

FAPI = os.environ.get("ASTER_FAPI", "https://fapi.asterdex.com")
CHAIN = os.environ.get("ASTER_CHAIN", "Mainnet")
CHAIN_ID = 1666
ENABLED = os.environ.get("CERB_ASTER", "on").lower()      # off | owner | on
SAVE = os.environ.get("CERB_ASTER_SAVE", "owner").lower()  # off | owner | on: auto-save on Aster
PREFIX = "as:"
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
SOL = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def is_login(user):
    """An Aster login: an EVM (0x) or a Solana (base58) wallet address."""
    return bool(ADDR.match(user or "") or SOL.match(user or ""))

SCHEMA = """
create table if not exists aster_traders (id text primary key, chat_id text, agent text, enc_key text,
                                          approved integer, created real);
create table if not exists aster_agents (id text primary key, chat_id text, user text, agent text, enc_key text,
                                         linked integer, created real);
"""


class AsterError(Exception):
    pass


def is_aster(address):
    return str(address).startswith(PREFIX)


def available(chat, owner_chat):
    if not AS._vault() or ENABLED == "off":
        return False
    if ENABLED == "owner":
        return bool(owner_chat) and str(chat) == str(owner_chat)
    return ENABLED == "on"


# ---------------------------------------------------------------- signing and requests
_last = [0, 0]


def _nonce():
    """Microseconds, strictly increasing within this process (Aster rejects reused nonces per agent)."""
    n = int(time.time() * 1_000_000)
    if n <= _last[0]:
        n = _last[0] + 1
    _last[0] = n
    return n


def sign(private_key, msg):
    from eth_account import Account
    from eth_account.messages import encode_typed_data
    data = {"types": {"EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                                       {"name": "chainId", "type": "uint256"},
                                       {"name": "verifyingContract", "type": "address"}],
                      "Message": [{"name": "msg", "type": "string"}]},
            "primaryType": "Message",
            "domain": {"name": "AsterSignTransaction", "version": "1", "chainId": CHAIN_ID,
                       "verifyingContract": "0x0000000000000000000000000000000000000000"},
            "message": {"msg": msg}}
    sig = Account.sign_message(encode_typed_data(full_message=data), private_key=private_key).signature.hex()
    return sig if sig.startswith("0x") else "0x" + sig


def _friendly(d, status):
    code = d.get("code") if isinstance(d, dict) else None
    msg = (d.get("msg") if isinstance(d, dict) else str(d)) or ""
    low = msg.lower()
    if code == -5050 or "deposit" in low:
        return "Aster only opens its API once your account has made a deposit. Deposit on Aster, then try again."
    if "no aster user" in low or "agent" in low or "signer" in low or code in (-1000, -2014, -2015, -1022):
        return ("Aster doesn't recognise the Aegis API wallet on that account yet. Check it's authorised on Aster "
                "(API Management › Pro API) and that you sent the wallet you log in with.")
    if status == 429 or code == -1003:
        return "Aster is rate-limiting right now. Try again in a minute."
    return f"Aster said: {msg[:140]}" if msg else f"Aster answered {status}."


def _get(path, user=None, agent_key=None, params=None):
    """GET a public endpoint, or a signed one when user and agent_key are given."""
    return _req("GET", path, user, agent_key, params)


def _req(method, path, user=None, agent_key=None, params=None):
    params = dict(params or {})
    url = FAPI + path
    if agent_key:
        from eth_account import Account
        if ADDR.match(user or ""):
            params["asterChain"] = CHAIN               # Aster's EVM demo sends it; its Solana demo doesn't
        params.update(user=user, signer=Account.from_key(agent_key).address, nonce=_nonce())
    q = "&".join(f"{k}={v}" for k, v in params.items())
    if agent_key:
        q += "&signature=" + sign(agent_key, q)
    if q:
        url += "?" + q
    try:
        r = requests.request(method, url, timeout=15, headers={"User-Agent": "AegisLiqBot/1.0",
                                                                "Content-Type": "application/x-www-form-urlencoded"})
    except requests.RequestException:
        raise AsterError("Couldn't reach Aster just now. Try again in a minute.") from None
    try:
        d = r.json()
    except ValueError:
        raise AsterError(f"Aster answered {r.status_code}.") from None
    if r.status_code != 200 or (isinstance(d, dict) and d.get("code") not in (None, 200, 0)):
        raise AsterError(_friendly(d, r.status_code))
    return d


def ping():
    try:
        d = _get("/fapi/v1/ping")
        return "ok" if d == {} else str(d)[:80]
    except Exception as e:
        return str(e)[:120]


# ---------------------------------------------------------------- the read-only check
def _flag(a, k):
    v = a.get(k)
    return v is True or str(v).lower() == "true"


def check_agent(user, agent_key):
    """Raise AsterError unless Aegis's agent is authorised on this account with Read and nothing else."""
    from eth_account import Account
    me = Account.from_key(agent_key).address.lower()
    d = _get("/fapi/v3/agent", user, agent_key)
    agents = d if isinstance(d, list) else (d.get("data") or d.get("agents") or []) if isinstance(d, dict) else []
    mine = [a for a in agents if str(a.get("agentAddress", "")).lower() == me]
    if not mine:
        raise AsterError("I can't see the Aegis API wallet on that account yet. Authorise the address above on Aster "
                         "(API Management › Pro API), tick Read only, then send your wallet address again.")
    a = mine[0]
    rights = [n for k, n in (("canPerpTrade", "perps trading"), ("canSpotTrade", "spot trading"),
                             ("canWithdraw", "withdrawals")) if _flag(a, k)]
    if rights:
        raise AsterError("That API wallet is allowed " + " and ".join(rights) + ". For your safety Aegis only "
                         "accepts Read. Delete it on Aster and authorise the same address again with Read only.")
    if "canRead" in a and not _flag(a, "canRead"):
        raise AsterError("That API wallet can't read. Authorise it again with Read ticked.")
    return a


_last_account = {}


def _account(user, agent_key):
    """The join-margin view first (it counts every collateral asset in Multi-Asset mode), then the plain one."""
    try:
        d = _get("/fapi/v3/accountWithJoinMargin", user, agent_key)
    except AsterError:
        d = _get("/fapi/v3/account", user, agent_key)
    _last_account[user] = d
    return d


def _risk(user, agent_key):
    d = _get("/fapi/v3/positionRisk", user, agent_key)
    return d if isinstance(d, list) else (d.get("data") or d.get("positions") or []) if isinstance(d, dict) else []


def fetch(user, agent_key):
    from . import binance as BN
    st = BN.to_state(_account(user, agent_key), _risk(user, agent_key))
    st["venue"] = "aster"
    # Aster's account totals only count USDT, so in Multi-Asset mode they can read near zero while other collateral
    # backs the positions, which made the account-margin check fire falsely. Each position's liquidation price
    # already accounts for all collateral, so Aster accounts are judged by distance to liquidation only.
    st["crossMaintenanceMarginUsed"] = "0"
    # In Multi-Asset mode the USDT totals miss other collateral (e.g. BNB). availableBalance is Aster's own
    # USD-equivalent of what's free across all collateral, so free + margin in use is the account's real value.
    try:
        acct = _last_account.get(user) or {}
        mb = float(acct.get("totalMarginBalance") or 0)
        im = float(acct.get("totalInitialMargin") or 0)
        av = float(acct.get("availableBalance") or 0)
        if av + im > mb:
            v = str(round(av + im, 2))
            st["crossMarginSummary"]["accountValue"] = v
            st["marginSummary"]["accountValue"] = v
    except (TypeError, ValueError):
        pass
    return st


def raw(user, agent_key):
    """What Aster returns for this account, trimmed to what matters (owner debugging)."""
    out = {}
    for path in ("/fapi/v3/accountWithJoinMargin", "/fapi/v3/account"):
        try:
            d = _get(path, user, agent_key)
            out[path] = {"totals": {k: v for k, v in d.items() if k.startswith("total") or k in ("availableBalance",)},
                         "assets": [a for a in d.get("assets", []) if float(a.get("walletBalance") or 0) or
                                    float(a.get("marginBalance") or 0)],
                         "positions": [p for p in d.get("positions", []) if float(p.get("positionAmt") or 0)]}
        except Exception as e:
            out[path] = str(e)[:200]
    try:
        r = _get("/fapi/v3/positionRisk", user, agent_key)
        rows = r if isinstance(r, list) else r
        out["positionRisk"] = {"type": type(r).__name__, "count": len(rows) if hasattr(rows, "__len__") else None,
                               "open": [p for p in (rows if isinstance(rows, list) else []) if float(p.get("positionAmt") or 0)],
                               "sample": rows[:1] if isinstance(rows, list) else str(rows)[:400]}
    except Exception as e:
        out["positionRisk"] = str(e)[:200]
    return out


# ---------------------------------------------------------------- storage
class Keys:
    def __init__(self, store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def pending(self, chat):
        """This chat's unlinked agent, created on first ask so the address stays the same if /aster is sent twice."""
        r = self.db.execute("select * from aster_agents where chat_id=? and linked=0", (str(chat),)).fetchone()
        if r:
            return r["id"], r["agent"]
        from eth_account import Account
        acct = Account.create()
        i = PREFIX + secrets.token_hex(4)
        self.db.execute("insert into aster_agents values (?,?,?,?,?,?,?)",
                        (i, str(chat), "", acct.address, AS.seal(acct.key.hex()), 0, time.time()))
        self.db.commit()
        return i, acct.address

    def link(self, chat, user):
        """Check the chat's pending agent against the account, then mark it linked. Returns the watch id."""
        if not is_login(user):
            raise AsterError("That doesn't look like a wallet address. Send the address you log in to Aster with "
                             "(0x… or a Solana address).")
        r = self.db.execute("select * from aster_agents where chat_id=? and linked=0", (str(chat),)).fetchone()
        if not r:
            raise AsterError("Send /aster first to get the Aegis API wallet address.")
        key = AS.unseal(r["enc_key"])
        check_agent(user, key)
        fetch(user, key)                                  # can we actually read the account?
        self.db.execute("update aster_agents set user=?, linked=1 where id=?", (user, r["id"]))
        self.db.commit()
        return r["id"]

    def get(self, i):
        r = self.db.execute("select * from aster_agents where id=? and linked=1", (i,)).fetchone()
        return (r["user"], AS.unseal(r["enc_key"])) if r else None

    def agent_of(self, i):
        r = self.db.execute("select agent from aster_agents where id=?", (i,)).fetchone()
        return r["agent"] if r else None

    def forget(self, i):
        n = self.db.execute("delete from aster_agents where id=?", (i,)).rowcount
        self.db.commit()
        return n

    def for_chat(self, chat):
        return [r["id"] for r in self.db.execute("select id from aster_agents where chat_id=?", (str(chat),))]

    def fetch_state(self, i):
        k = self.get(i)
        if not k:
            raise AsterError("This Aster account isn't linked. Send /aster to link it again.")
        return fetch(*k)


# ---------------------------------------------------------------- auto-save (holders, opt-in)
# A second API wallet, separate from the read-only one: the user authorises it with Perps trading and nothing else.
# Aegis checks those rights before using it and refuses one that can withdraw or trade spot. The only orders sent
# are reduce-only market closes of a position that already exists, plus putting freed margin back into the same
# isolated position. Nothing here can open or grow a position, and nothing can move money out.
_steps = {}


def step_size(symbol):
    if not _steps or time.time() - _steps.get("_t", 0) > 6 * 3600:
        d = _get("/fapi/v3/exchangeInfo")
        for x in d.get("symbols", []):
            f = {g["filterType"]: g for g in x.get("filters", [])}
            lot = f.get("MARKET_LOT_SIZE") or f.get("LOT_SIZE") or {}
            _steps[x["symbol"]] = (float(lot.get("stepSize") or 0), float(lot.get("minQty") or 0),
                                   float((f.get("MIN_NOTIONAL") or {}).get("notional") or 0))
        _steps["_t"] = time.time()
    return _steps.get(symbol)


def floor_step(q, step):
    if step <= 0:
        return q
    n = int(q / step + 1e-9)
    dec = max(0, -int(f"{step:e}".split("e")[1]))
    return round(n * step, dec)


def check_trader(user, key):
    """Raise AsterError unless this API wallet can trade perps and can't withdraw or trade spot."""
    from eth_account import Account
    me = Account.from_key(key).address.lower()
    d = _get("/fapi/v3/agent", user, key)
    agents = d if isinstance(d, list) else (d.get("data") or d.get("agents") or []) if isinstance(d, dict) else []
    mine = [a for a in agents if str(a.get("agentAddress", "")).lower() == me]
    if not mine:
        raise AsterError("I can't see the Aegis auto-save wallet on your account yet. Authorise the address above on "
                         "Aster (API Management › Pro API) with Read and Perps trading, then tap Check.")
    a = mine[0]
    if _flag(a, "canWithdraw") or _flag(a, "canSpotTrade"):
        raise AsterError("That wallet is allowed withdrawals or spot trading. Aegis only accepts Read and Perps trading. "
                         "Delete it on Aster and authorise the same address again without those boxes.")
    if not _flag(a, "canPerpTrade"):
        raise AsterError("That wallet can't trade perps, so Aegis couldn't de-risk with it. Authorise it again with "
                         "Perps trading ticked.")
    return a


def _open_row(user, key, coin, side):
    from . import binance as BN
    for p in _risk(user, key):
        amt = float(p.get("positionAmt") or 0)
        if amt and BN._coin(p.get("symbol", "")) == coin and (amt > 0) == (side == "long"):
            return p
    return None


def reduce(user, key, coin, side, pct, cap_pct=100):
    """Close pct% of an open position with a reduce-only market order, never more than cap_pct%.
    Returns (ok, qty, row, response)."""
    row = _open_row(user, key, coin, side)
    if not row:
        return False, 0, None, {"error": "position already closed"}
    sym, amt = row["symbol"], abs(float(row["positionAmt"]))
    step, min_q, min_n = step_size(sym) or (0, 0, 0)
    qty = floor_step(amt * pct / 100, step)
    mark = float(row.get("markPrice") or 0)
    if qty < min_q or (mark and qty * mark < min_n):   # below Aster's minimum order: the smallest order that's allowed
        need = max(min_q, (min_n / mark) if mark else 0)
        qty = floor_step(need, step)
        if qty < need:
            qty = floor_step(qty + step, step)
    qty = min(qty, amt)
    if qty <= 0 or qty > amt * cap_pct / 100 + 1e-12:
        return False, 0, row, {"error": f"the smallest order Aster allows is more than your {cap_pct:g}% limit"}
    params = {"symbol": sym, "side": "SELL" if side == "long" else "BUY", "type": "MARKET",
              "quantity": f"{qty:f}".rstrip("0").rstrip("."), "newOrderRespType": "RESULT"}
    ps = row.get("positionSide", "BOTH")
    if ps in ("LONG", "SHORT"):
        params["positionSide"] = ps          # hedge mode: closing this side can only reduce it
    else:
        params["reduceOnly"] = "true"
    try:
        res = _req("POST", "/fapi/v3/order", user, key, params)
        return True, qty, row, res
    except AsterError as e:
        return False, qty, row, {"error": str(e)}


def add_margin(user, key, row, amount):
    params = {"symbol": row["symbol"], "amount": f"{amount:.2f}", "type": 1}
    if row.get("positionSide") in ("LONG", "SHORT"):
        params["positionSide"] = row["positionSide"]
    return _req("POST", "/fapi/v3/positionMargin", user, key, params)


class Traders:
    def __init__(self, store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def get(self, i):
        r = self.db.execute("select * from aster_traders where id=?", (i,)).fetchone()
        return dict(r) if r else None

    def pending(self, i, chat):
        r = self.get(i)
        if r:
            return r["agent"]
        from eth_account import Account
        a = Account.create()
        self.db.execute("insert into aster_traders values (?,?,?,?,?,?)",
                        (i, str(chat), a.address, AS.seal(a.key.hex()), 0, time.time()))
        self.db.commit()
        return a.address

    def approve(self, i, user):
        r = self.get(i)
        if not r:
            raise AsterError("Send /autosave first to get the address to authorise.")
        check_trader(user, AS.unseal(r["enc_key"]))
        self.db.execute("update aster_traders set approved=1 where id=?", (i,))
        self.db.commit()

    def key(self, i):
        r = self.get(i)
        return AS.unseal(r["enc_key"]) if r and r["approved"] else None

    def forget(self, i):
        r = self.get(i)
        self.db.execute("delete from aster_traders where id=?", (i,))
        self.db.commit()
        return r["agent"] if r else None


def maybe_save(saver, traders, keys, i, pos):
    """Aster twin of AutoSave.maybe_save: same rules, cooldowns, caps and log. Returns (chat, message) or None."""
    rule = saver.rule(i)
    login = keys.get(i)
    key = traders.key(i)
    if saver.killed or not rule or not rule["on_"] or not key or not login or not AS.available(rule["chat_id"]):
        return None
    if SAVE == "off" or (SAVE == "owner" and str(rule["chat_id"]) != str(C.OWNER_CHAT_ID or "")):
        return None
    user = login[0]
    coin = pos["coin"]
    if saver._recent(i, rule["cooldown_min"] * 60, coin) or saver._recent(i, 86400) >= rule["per_day"]:
        return None
    pct = saver.pct_for(pos, rule)
    ok, qty, row, res = reduce(user, key, coin, pos["side"], pct, rule["max_pct"])
    if not row:
        return None
    if ok and isinstance(res, dict) and str(res.get("status", "")).upper() in ("REJECTED", "EXPIRED", "CANCELED") \
            and not float(res.get("executedQty") or 0):
        ok = False
    print(f"derisk aster {i} {coin} {pct}% qty={qty} ok={ok} {str(res)[:160]}", flush=True)
    saver.db.execute("insert into saves values (?,?,?,?,?,?)", (time.time(), i, coin, pct, json.dumps(res)[:500], 1 if ok else 0))
    saver.db.commit()
    if not ok:
        return rule["chat_id"], f"⚠️ De-risking tried to reduce your {coin} {pos['side']} on Aster but Aster said: {str(res)[:160]}"
    amt = abs(float(row["positionAmt"]))
    got = f" at ~{res.get('avgPrice')}" if isinstance(res, dict) and float(res.get("avgPrice") or 0) else ""
    extra = ""
    if row.get("marginType", "").lower() == "isolated" and AS.REFILL:
        freed = float(row.get("isolatedWallet") or 0) * min(qty / amt, 1.0)
        for share in (0.99, 0.5, 0.25):
            m = math.floor(freed * share * 100) / 100
            if m < 1:
                break
            try:
                add_margin(user, key, row, m)
                extra = f"\nFreed margin re-posted: ${m:,.2f}."
                saver.db.execute("insert into saves values (?,?,?,?,?,?)", (time.time(), i, coin, 0, json.dumps({"refill": m}), -1))
                saver.db.commit()
                break
            except AsterError as e:
                print(f"refill aster {i} {coin} try={m} {e}", flush=True)
        if not extra and freed >= 1:
            extra = (f"\nThe freed margin (${freed:,.2f}) couldn't be re-posted, so liquidation distance is unchanged. "
                     f"Add margin or reduce further.")
    try:
        now = _open_row(user, keys.get(i)[1], coin, pos["side"])
        if now and float(now.get("liquidationPrice") or 0) and float(now.get("markPrice") or 0):
            mk, lq = float(now["markPrice"]), float(now["liquidationPrice"])
            extra += f" Liquidation is now {abs(mk - lq) / mk * 100:.1f}% away (was {pos.get('dist_pct', 0):.1f}%)."
    except Exception:
        pass
    pct_done = round(qty / amt * 100) if amt else pct
    return rule["chat_id"], (f"🛡 <b>De-risked on Aster:</b> closed {pct_done}% of your {coin} {pos['side']}{got}.{extra}\n"
                             f"<i>Aegis only ever reduces. /autosave to change or stop.</i>")
