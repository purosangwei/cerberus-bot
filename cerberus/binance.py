"""Binance USDⓈ-M futures, read-only.

Binance positions are private, so a user gives Cerberus a READ-ONLY API key. Keys that can trade, withdraw or move
funds are refused, so Cerberus can never hold a key that touches money. Keys are stored encrypted with the same
vault key as auto-save (CERB_VAULT_KEY).

Each linked account is watched like a wallet, under the address "bn:<id>". fetch_state() turns the Binance account
into the same shape as a Hyperliquid clearinghouseState, so levels, cards, fixes and alerts all work unchanged.
"""
import hashlib
import hmac
import os
import secrets
import time
from urllib.parse import urlencode

import requests

from . import autosave as AS

FAPI = os.environ.get("BINANCE_FAPI", "https://fapi.binance.com")
SAPI = os.environ.get("BINANCE_API", "https://api.binance.com")
ENABLED = os.environ.get("CERB_BINANCE", "owner").lower()      # off | owner | on
PREFIX = "bn:"
_S = requests.Session()

SCHEMA = """
create table if not exists binance_keys (id text primary key, chat_id text, enc_key text, enc_secret text, created real);
"""

# permissions a Cerberus key must NOT have
DANGEROUS = ["enableFutures", "enableWithdrawals", "enableSpotAndMarginTrading", "enableMargin",
             "enableInternalTransfer", "enableUniversalTransfer", "permitsUniversalTransfer",
             "enableVanillaOptions", "enablePortfolioMarginTrading", "enableFixApiTrade"]


class BinanceError(Exception):
    pass


def is_binance(address):
    return str(address).startswith(PREFIX)


def available(chat, owner_chat):
    if not AS._vault() or ENABLED == "off":
        return False
    if ENABLED == "owner":
        return bool(owner_chat) and str(chat) == str(owner_chat)
    return ENABLED == "on"


def _get(base, path, key, secret, params=None, signed=True):
    params = dict(params or {})
    headers = {"X-MBX-APIKEY": key} if key else {}
    if signed:
        params["timestamp"] = int(time.time() * 1000)
        params["recvWindow"] = 10000
        q = urlencode(params)
        params_q = q + "&signature=" + hmac.new(secret.encode(), q.encode(), hashlib.sha256).hexdigest()
    else:
        params_q = urlencode(params)
    r = _S.get(f"{base}{path}?{params_q}", headers=headers, timeout=12)
    try:
        d = r.json()
    except ValueError:
        raise BinanceError(f"Binance replied {r.status_code}")
    if r.status_code != 200 or (isinstance(d, dict) and d.get("code") not in (None, 200) and "msg" in d):
        raise BinanceError(_friendly(d, r.status_code))
    return d


def _friendly(d, status):
    code = d.get("code") if isinstance(d, dict) else None
    msg = (d.get("msg") if isinstance(d, dict) else "") or ""
    if "restricted location" in msg.lower():
        return "Binance won't talk to our server's location."
    if code in (-2014, -2015, -1022):
        return "Binance didn't accept that key. Check you copied the API key and secret correctly, and that reading is enabled."
    if code == -2019 or "portfolio" in msg.lower():
        return "Portfolio Margin accounts aren't supported yet."
    if status == 429 or code == -1003:
        return "Binance is rate-limiting us. Try again in a minute."
    return f"Binance said: {msg[:140] or status}"


def ping():
    try:
        d = _get(FAPI, "/fapi/v1/ping", None, None, signed=False)
        return "ok" if d == {} else str(d)[:80]
    except Exception as e:
        return str(e)[:120]


def check_key(key, secret):
    """Raise BinanceError unless the key is read-only and can see USDⓈ-M futures."""
    r = _get(SAPI, "/sapi/v1/account/apiRestrictions", key, secret)
    if not r.get("enableReading"):
        raise BinanceError("That key doesn't have reading enabled. Tick only 'Enable Reading'.")
    # anything switched on apart from reading counts, including permissions Binance adds later
    SAFE = {"enableReading", "enableFixReadOnly", "ipRestrict", "enableSymbolWhitelist"}
    bad = [k for k, v in r.items() if v is True and k not in SAFE and (k.startswith("enable") or k.startswith("permits"))]
    if bad:
        names = {"enableFutures": "futures trading", "enableWithdrawals": "withdrawals",
                 "enableSpotAndMarginTrading": "spot & margin trading", "enableMargin": "margin",
                 "enableInternalTransfer": "internal transfers", "enableUniversalTransfer": "universal transfer",
                 "permitsUniversalTransfer": "universal transfer", "enableVanillaOptions": "options trading",
                 "enablePortfolioMarginTrading": "portfolio margin trading", "enableFixApiTrade": "FIX trading"}
        what = ", ".join(sorted({names.get(b, b.replace("enable", "").replace("permits", "")) for b in bad}))
        raise BinanceError(f"That key can do more than read ({what}). For your safety Cerberus only accepts "
                           f"read-only keys. Delete it in Binance and make one with only 'Enable Reading' ticked.")
    _get(FAPI, "/fapi/v2/account", key, secret)       # can it see futures at all?
    return r


def _coin(symbol):
    for q in ("USDT", "USDC", "BUSD", "FDUSD"):
        if symbol.endswith(q) and len(symbol) > len(q):
            return symbol[: -len(q)]
    return symbol


def to_state(account, risk):
    """Binance /fapi/v2/account + /fapi/v2/positionRisk -> Hyperliquid clearinghouseState shape."""
    margin = {p.get("symbol") + "|" + p.get("positionSide", "BOTH"): p for p in account.get("positions", [])}
    aps = []
    for p in risk:
        amt = float(p.get("positionAmt") or 0)
        if not amt:
            continue
        mark = float(p.get("markPrice") or 0)
        liq = float(p.get("liquidationPrice") or 0)
        m = margin.get(p["symbol"] + "|" + p.get("positionSide", "BOTH"), {})
        coin = _coin(p["symbol"])
        iso = p.get("marginType", "cross").lower() == "isolated"
        aps.append({"type": "oneWay", "position": {
            "coin": coin, "szi": str(amt), "entryPx": p.get("entryPrice"),
            "positionValue": str(abs(amt) * mark),
            "unrealizedPnl": p.get("unRealizedProfit"),
            "liquidationPx": str(liq) if liq > 0 else None,
            "leverage": {"type": "isolated" if iso else "cross", "value": int(float(p.get("leverage") or 0)) or None},
            "marginUsed": p.get("isolatedWallet") if iso else (m.get("initialMargin") or m.get("positionInitialMargin")),
        }})
    value = float(account.get("totalMarginBalance") or 0)
    return {
        "assetPositions": aps,
        "crossMarginSummary": {"accountValue": str(value), "totalMarginUsed": account.get("totalInitialMargin")},
        "marginSummary": {"accountValue": str(value)},
        "crossMaintenanceMarginUsed": account.get("totalMaintMargin"),
        "withdrawable": account.get("availableBalance") or account.get("maxWithdrawAmount"),
        "venue": "binance",
    }


class Keys:
    def __init__(self, store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def add(self, chat, key, secret):
        i = PREFIX + secrets.token_hex(4)
        self.db.execute("insert into binance_keys values (?,?,?,?,?)",
                        (i, str(chat), AS.seal(key), AS.seal(secret), time.time()))
        self.db.commit()
        return i

    def get(self, i):
        r = self.db.execute("select * from binance_keys where id=?", (i,)).fetchone()
        return (AS.unseal(r["enc_key"]), AS.unseal(r["enc_secret"])) if r else None

    def forget(self, i):
        n = self.db.execute("delete from binance_keys where id=?", (i,)).rowcount
        self.db.commit()
        return n

    def prune(self, chat, watched):
        for i in self.for_chat(chat):
            if i not in watched:
                self.forget(i)

    def for_chat(self, chat):
        return [r["id"] for r in self.db.execute("select id from binance_keys where chat_id=?", (str(chat),))]

    def fetch_state(self, i):
        k = self.get(i)
        if not k:
            raise BinanceError("No key stored for this account. Send /binance to link it again.")
        acct = _get(FAPI, "/fapi/v2/account", *k)
        risk = _get(FAPI, "/fapi/v2/positionRisk", *k)
        return to_state(acct, risk)
