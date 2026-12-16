"""Auto-save: Aegis trims a position for you when it hits Shield.

How it stays safe:
- It trades through a Hyperliquid API (agent) wallet that YOU approve from your own wallet on underaegis.xyz/link.
  Agent wallets can place and cancel orders. They cannot withdraw or transfer anything.
- The only order this module ever sends is a reduce-only IOC close (`market_close`). There is no code path
  that opens or increases a position.
- On an isolated position, closing part of it frees margin but leaves the liquidation price where it was. So after
  the close Aegis moves that freed margin (the user's own USDC) back into the same position, which is what actually
  pushes liquidation away. Same account, same coin, never more than was freed. AUTOSAVE_REFILL=0 turns this off.
- Agent keys are generated here and stored encrypted (AES-GCM) with CERB_VAULT_KEY, which lives only in the
  server's environment. Without that key the feature is off.
- Per wallet: one action per coin per cooldown, a daily cap, a max % per action. Global kill switch (owner).
- Off by default: CERB_AUTOSAVE = off | owner | on. "owner" lets only the bot owner use it (testing).

You can revoke at any time in Hyperliquid (More > API) or with /autosave off.
"""
import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import time

import requests

from . import config as C

AGENT_NAME = "aegis"
LINK_TTL = 30 * 60
AGENT_DAYS = 180

SCHEMA = """
create table if not exists agents (address text primary key, chat_id text, enc text, agent text,
  approved int default 0, created real, valid_until real);
create table if not exists autosave (address text primary key, chat_id text, on_ int default 0,
  max_pct real default 50, per_day int default 4, cooldown_min real default 5);
create table if not exists saves (ts real, address text, coin text, pct real, detail text, ok int);
"""

ENABLED = os.environ.get("CERB_AUTOSAVE", "off").lower()      # off | owner | holders | on
VAULT = os.environ.get("CERB_VAULT_KEY", "")                     # 64 hex chars
SLIPPAGE = float(os.environ.get("AUTOSAVE_SLIPPAGE", "0.03") or 0.03)
REFILL = os.environ.get("AUTOSAVE_REFILL", "1") != "0"


def _vault():
    try:
        k = bytes.fromhex(VAULT)
        return k if len(k) == 32 else None
    except ValueError:
        return None


def available(chat=None):
    """Is auto-save usable for this chat right now?"""
    if not _vault() or ENABLED == "off":
        return False
    if ENABLED == "owner":
        return bool(C.OWNER_CHAT_ID) and str(chat) == str(C.OWNER_CHAT_ID)
    return ENABLED in ("on", "holders")      # "holders": anyone can set it up; it only acts for $AEGIS holders


def seal(plain: str) -> str:
    from Crypto.Cipher import AES
    nonce = secrets.token_bytes(12)
    c = AES.new(_vault(), AES.MODE_GCM, nonce=nonce)
    ct, tag = c.encrypt_and_digest(plain.encode())
    return base64.b64encode(nonce + tag + ct).decode()


def unseal(blob: str) -> str:
    from Crypto.Cipher import AES
    raw = base64.b64decode(blob)
    c = AES.new(_vault(), AES.MODE_GCM, nonce=raw[:12])
    return c.decrypt_and_verify(raw[28:], raw[12:28]).decode()


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class AutoSave:
    def __init__(self, store):
        self.store = store
        self.db = store.db
        self.db.executescript(SCHEMA)
        try:
            self.db.execute("alter table autosave add column target_pct real")   # per-user save target (% from liq)
        except Exception:
            pass
        self.killed = False

    # ---------------------------------------------------------------- setup
    def rule(self, address):
        r = self.db.execute("select * from autosave where address=?", (address.lower(),)).fetchone()
        return dict(r) if r else None

    def agent(self, address):
        r = self.db.execute("select * from agents where address=?", (address.lower(),)).fetchone()
        return dict(r) if r else None

    def start_link(self, chat, address):
        """New agent key for this wallet (replaces any unapproved one). Returns the link to approve it."""
        from eth_account import Account
        address = address.lower()
        key = "0x" + secrets.token_hex(32)
        agent = Account.from_key(key).address
        self.db.execute("insert or replace into agents values (?,?,?,?,0,?,?)",
                        (address, str(chat), seal(key), agent, time.time(), time.time() + AGENT_DAYS * 86400))
        self.db.commit()
        exp = int(time.time()) + LINK_TTL
        body = f"{chat}|{address}|{agent}|{exp}"
        sig = hmac.new(_vault(), body.encode(), hashlib.sha256).digest()[:16]
        return f"https://underaegis.xyz/link#t={_b64(body.encode())}.{_b64(sig)}"

    def read_token(self, t):
        try:
            b, s = t.split(".")
            body = _unb64(b).decode()
            if not hmac.compare_digest(hmac.new(_vault(), body.encode(), hashlib.sha256).digest()[:16], _unb64(s)):
                return None
            chat, address, agent, exp = body.split("|")
            if int(exp) < time.time():
                return None
            a = self.agent(address)
            if not a or a["agent"].lower() != agent.lower():
                return None   # superseded by a newer link
            return {"chat": chat, "address": address, "agent": agent,
                    "name": f"{AGENT_NAME} valid_until {int(a['valid_until'] * 1000)}"}
        except Exception:
            return None

    def finish_link(self, t, action, signature, nonce):
        """Called by the site with the wallet's signed approveAgent. Checks it, forwards it to Hyperliquid.
        Returns (http_code, body, chat_to_notify_or_None)."""
        tok = self.read_token(t)
        if not tok:
            return 400, {"error": "This link has expired. Send /autosave in the bot for a new one."}, None
        want = {"type": "approveAgent", "agentAddress": tok["agent"], "agentName": tok["name"]}
        if (not isinstance(action, dict) or any(str(action.get(k, "")).lower() != str(v).lower() for k, v in want.items())
                or action.get("nonce") != nonce or set(action) - {"type", "agentAddress", "agentName", "nonce",
                                                                   "signatureChainId", "hyperliquidChain"}):
            return 400, {"error": "That isn't the approval this link asked for."}, None
        if action.get("hyperliquidChain") != ("Testnet" if C.NETWORK == "testnet" else "Mainnet"):
            return 400, {"error": "Wrong Hyperliquid network."}, None
        signer = recover_approve(action, signature)
        if not signer or signer.lower() != tok["address"]:
            return 400, {"error": f"Signed by {signer or 'unknown'}, but this link is for {tok['address']}. "
                                  f"Switch to that wallet and try again."}, None
        r = requests.post(C.API_URL + "/exchange", json={"action": action, "nonce": nonce, "signature": signature,
                                                          "vaultAddress": None, "expiresAfter": None}, timeout=15)
        try:
            res = r.json()
        except ValueError:
            res = {"status": "err", "response": r.text[:200]}
        if res.get("status") != "ok":
            return 400, {"error": f"Hyperliquid said: {str(res.get('response'))[:200]}"}, None
        self.db.execute("update agents set approved=1 where address=?", (tok["address"],))
        self.db.execute("insert into autosave (address, chat_id, on_) values (?,?,1) "
                        "on conflict(address) do update set on_=1, chat_id=excluded.chat_id", (tok["address"], tok["chat"]))
        self.db.commit()
        return 200, {"ok": True}, tok["chat"]

    def set(self, address, **kw):
        address = address.lower()
        if not self.rule(address):
            return False
        for k, v in kw.items():
            if k in ("on_", "max_pct", "per_day", "cooldown_min", "target_pct"):
                self.db.execute(f"update autosave set {k}=? where address=?", (v, address))
        self.db.commit()
        return True

    def forget(self, address):
        address = address.lower()
        self.db.execute("delete from agents where address=?", (address,))
        self.db.execute("update autosave set on_=0 where address=?", (address,))
        self.db.commit()

    # ---------------------------------------------------------------- acting
    def _recent(self, address, secs, coin=None):
        q, a = "select count(*) n from saves where address=? and ts>? and ok>=0", [address, time.time() - secs]
        if coin:
            q += " and coin=?"
            a.append(coin)
        return self.db.execute(q, a).fetchone()["n"]

    def target_for(self, pos, rule):
        """Where a save should land: the user's own target, else above Brace with a buffer (Brace x 1.25, the same
        margin the alerts use before calling a position recovered), so the next wick doesn't trigger another cut."""
        t = rule["target_pct"] if "target_pct" in rule.keys() and rule["target_pct"] else None
        return t or pos.get("save_target") or 10.0

    def pct_for(self, pos, rule):
        """How much to close so the position lands at the save target. The user's max always wins, so a save can
        land short of the target, and the card then shows it honestly in that level's colour."""
        from .risk import fix_for
        fix = pos.get("fix") or {}
        t = self.target_for(pos, rule)
        simple = fix_for(pos, t)
        pct = max(simple["cut_pct"] if simple else 0, fix.get("cut_pct") or 0) or 25   # never less than the alert's own fix
        cut = fix.get("cut")
        if cut and cut.get("coin") == pos["coin"]:
            # cross account with several positions: Aegis's own plan aims one level up; scale it to the save target
            scale = (simple["cut_pct"] / fix["cut_pct"]) if simple and fix.get("cut_pct") else 1
            pct = max(pct, cut["pct"] * max(scale, 1))
        return math.ceil(min(max(pct, 5), rule["max_pct"]))

    def maybe_save(self, address, pos, exchange_for=None):
        """pos is a critical (Shield) position. Returns (chat_id, message) or None."""
        address = address.lower()
        rule, ag = self.rule(address), self.agent(address)
        if self.killed or not rule or not rule["on_"] or not ag or not ag["approved"] or not available(rule["chat_id"]):
            return None
        if ag["valid_until"] < time.time():
            return rule["chat_id"], "⚠️ Your de-risking approval has expired. Send /autosave to renew it."
        coin = pos["coin"]
        if self._recent(address, rule["cooldown_min"] * 60, coin) or self._recent(address, 86400) >= rule["per_day"]:
            return None
        pct = self.pct_for(pos, rule)
        sz = pos["size"] * pct / 100
        detail = f"closed {pct}% of your {coin} {pos['side']}"
        try:
            ex = (exchange_for or self._exchange)(ag, address)
            sz = round_down(sz, ex.info.asset_to_sz_decimals[ex.info.name_to_asset(coin)])
            if sz <= 0:
                return None
            res = ex.market_close(coin, sz=sz, slippage=SLIPPAGE)   # reduce-only IOC, the only order we ever send
            ok = isinstance(res, dict) and res.get("status") == "ok" and "error" not in json.dumps(res.get("response", ""))
            filled = _filled(res)
        except Exception as e:
            ok, res, filled = False, {"error": str(e)}, None
        print(f"derisk {address[:8]} {coin} {pct}% ok={ok} {str(res)[:160]}", flush=True)
        self.db.execute("insert into saves values (?,?,?,?,?,?)", (time.time(), address, coin, pct,
                                                                  json.dumps(res)[:500], 1 if ok else 0))
        self.db.commit()
        if ok:
            got = f" at ~{filled['px']}" if filled else ""
            extra = self._refill(ex, address, pos, filled, sz)
            return rule["chat_id"], (f"🛡 <b>De-risked:</b> {detail}{got}.{extra}\n"
                                     f"<i>Aegis only ever reduces. /autosave to change or stop.</i>")
        return rule["chat_id"], f"⚠️ De-risking tried to reduce {pct}% of your {coin} {pos['side']} but Hyperliquid said: {str(res)[:160]}"

    def _refill(self, ex, address, pos, filled, sz):
        """Isolated only: put the margin the close freed back into what's left, so liquidation actually moves away."""
        if not REFILL or pos.get("margin_type") != "isolated" or not pos.get("size"):
            return ""
        try:
            done = float(filled["sz"]) if filled else sz
            freed = (pos.get("margin_used") or 0) * min(done / pos["size"], 1.0)
            # Hyperliquid's "withdrawable" reads 0 on unified accounts even when there is free USDC, so don't gate on it:
            # ask for the freed amount, and if Hyperliquid refuses, try half, then a quarter.
            time.sleep(0.8)
            res, amt = None, 0.0
            for share in (0.99, 0.5, 0.25):
                amt = math.floor(freed * share * 100) / 100
                if amt < 1:
                    break
                res = ex.update_isolated_margin(amt, pos["coin"])
                print(f"refill {address[:8]} {pos['coin']} freed={freed:.2f} try={amt:.2f} result={str(res)[:160]}", flush=True)
                if isinstance(res, dict) and res.get("status") == "ok":
                    break
            if not (isinstance(res, dict) and res.get("status") == "ok"):
                return (f"\nThe freed margin (${freed:,.2f}) couldn't be re-posted, so liquidation distance is unchanged. "
                        f"Add margin or reduce further.")
            self.db.execute("insert into saves values (?,?,?,?,?,?)",
                            (time.time(), address, pos["coin"], 0, json.dumps({"refill": amt})[:500], -1))
            self.db.commit()
            now = _dist(ex.info.user_state(address), pos["coin"], pos["side"])
            was = pos.get("dist_pct")
            moved = (f" Liquidation is now {now:.1f}% away" + (f" (was {was:.1f}%)" if was is not None else "") + "."
                     if now is not None else "")
            return f"\nFreed margin re-posted: ${amt:,.2f}.{moved}"
        except Exception as e:
            return f"\nCouldn't move the freed margin back in: {str(e)[:120]}"

    def _exchange(self, ag, address):
        from eth_account import Account
        from hyperliquid.exchange import Exchange
        return Exchange(Account.from_key(unseal(ag["enc"])), C.API_URL, account_address=address)


def round_down(x, dec):
    f = 10 ** dec
    return math.floor(x * f + 1e-9) / f


def _dist(state, coin, side):
    try:
        for ap in state.get("assetPositions") or []:
            p = ap.get("position") or {}
            if p.get("coin") == coin and p.get("liquidationPx"):
                liq = float(p["liquidationPx"])
                mark = float(p["positionValue"]) / abs(float(p["szi"]))
                d = (mark - liq) / mark * 100 if side == "long" else (liq - mark) / mark * 100
                return max(d, 0.0)
    except Exception:
        pass
    return None


def _filled(res):
    try:
        for s in res["response"]["data"]["statuses"]:
            if "filled" in s:
                return {"px": s["filled"]["avgPx"], "sz": s["filled"]["totalSz"]}
    except Exception:
        pass
    return None


APPROVE_TYPES = [{"name": "hyperliquidChain", "type": "string"}, {"name": "agentAddress", "type": "address"},
                 {"name": "agentName", "type": "string"}, {"name": "nonce", "type": "uint64"}]


def approve_payload(action):
    from hyperliquid.utils.signing import user_signed_payload
    return user_signed_payload("HyperliquidTransaction:ApproveAgent", APPROVE_TYPES, dict(action))


def recover_approve(action, sig):
    try:
        from eth_account import Account
        from eth_account.messages import encode_typed_data
        msg = encode_typed_data(full_message=approve_payload(action))
        return Account.recover_message(msg, vrs=(int(sig["v"]), int(sig["r"], 16), int(sig["s"], 16)))
    except Exception:
        return None
