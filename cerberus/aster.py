"""Aster perpetuals (BNB Chain), read-only.

Aster's futures API follows Binance's (same signing, same position data), so this reuses the Binance code with
Aster's endpoint. Like Binance, a user gives Aegis an API key, Aegis refuses any key that can trade, and keys are
stored encrypted with the auto-save vault key (CERB_VAULT_KEY).

Aster has no endpoint that reports a key's permissions, so check_key() asks for something only a trading key may
read (GET /fapi/v1/positionMargin/history, marked TRADE in Aster's docs). If that succeeds, the key can trade and
is refused. Each linked account is watched under the address "as:<id>".
"""
import os
import secrets
import time

from . import autosave as AS
from . import binance as BN

FAPI = os.environ.get("ASTER_FAPI", "https://fapi.asterdex.com")
ENABLED = os.environ.get("CERB_ASTER", "owner").lower()      # off | owner | on
PREFIX = "as:"

SCHEMA = """
create table if not exists aster_keys (id text primary key, chat_id text, enc_key text, enc_secret text, created real);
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


def _get(path, key, secret, params=None, signed=True):
    try:
        return BN._get(FAPI, path, key, secret, params, signed)
    except BN.BinanceError as e:
        raise AsterError(str(e).replace("Binance", "Aster")) from None


def ping():
    try:
        d = _get("/fapi/v1/ping", None, None, signed=False)
        return "ok" if d == {} else str(d)[:80]
    except Exception as e:
        return str(e)[:120]


def _account(key, secret):
    try:
        return _get("/fapi/v4/account", key, secret)
    except AsterError:
        return _get("/fapi/v2/account", key, secret)     # older accounts and the Binance-shaped path


def check_key(key, secret):
    """Raise AsterError unless the key can read futures and can't trade."""
    _account(key, secret)                                 # can it see futures at all? (raises if the key is wrong)
    try:
        BN._get(FAPI, "/fapi/v1/positionMargin/history", key, secret, {"symbol": "BTCUSDT", "limit": 1})
    except BN.BinanceError as e:
        msg = str(e).lower()
        if any(w in msg for w in ("permission", "not authorized", "unauthorized", "didn't accept that key", "-2015", "-2014")):
            return True                                   # refused for lack of trading rights: read-only, good
        raise AsterError("Couldn't confirm that key is read-only, so Aegis won't use it. "
                         "Make a key with reading only and try again.") from None
    raise AsterError("That key can trade. For your safety Aegis only accepts read-only keys. "
                     "Delete it in Aster and make one with reading only.")


def fetch(key, secret):
    st = BN.to_state(_account(key, secret), _get("/fapi/v2/positionRisk", key, secret))
    st["venue"] = "aster"
    return st


class Keys:
    def __init__(self, store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def add(self, chat, key, secret):
        i = PREFIX + secrets.token_hex(4)
        self.db.execute("insert into aster_keys values (?,?,?,?,?)",
                        (i, str(chat), AS.seal(key), AS.seal(secret), time.time()))
        self.db.commit()
        return i

    def get(self, i):
        r = self.db.execute("select * from aster_keys where id=?", (i,)).fetchone()
        return (AS.unseal(r["enc_key"]), AS.unseal(r["enc_secret"])) if r else None

    def forget(self, i):
        n = self.db.execute("delete from aster_keys where id=?", (i,)).rowcount
        self.db.commit()
        return n

    def for_chat(self, chat):
        return [r["id"] for r in self.db.execute("select id from aster_keys where chat_id=?", (str(chat),))]

    def fetch_state(self, i):
        k = self.get(i)
        if not k:
            raise AsterError("No key stored for this account. Send /aster to link it again.")
        return fetch(*k)
