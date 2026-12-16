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
import os
import re
import secrets
import time

import requests

from . import autosave as AS

FAPI = os.environ.get("ASTER_FAPI", "https://fapi.asterdex.com")
CHAIN = os.environ.get("ASTER_CHAIN", "Mainnet")
CHAIN_ID = 1666
ENABLED = os.environ.get("CERB_ASTER", "on").lower()      # off | owner | on
PREFIX = "as:"
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
SOL = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def is_login(user):
    """An Aster login: an EVM (0x) or a Solana (base58) wallet address."""
    return bool(ADDR.match(user or "") or SOL.match(user or ""))

SCHEMA = """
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
        r = requests.get(url, timeout=15, headers={"User-Agent": "AegisLiqBot/1.0"})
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
