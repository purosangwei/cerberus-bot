"""Auto-protect for the owner's own account, through a Hyperliquid API (agent) wallet.

An API wallet can place and cancel orders for your account but cannot withdraw.
Create one on Hyperliquid (More > API), approve it from your main wallet, and put
its private key in CERB_AGENT_KEY. Nothing is sent unless CERB_LIVE=1.
"""
import time

from . import config as C


class Protector:
    def __init__(self, store, exchange=None):
        self.store = store
        self.ex = exchange
        if self.ex is None and C.AGENT_KEY and C.ACCOUNT:
            from eth_account import Account
            from hyperliquid.exchange import Exchange
            self.ex = Exchange(Account.from_key(C.AGENT_KEY), C.API_URL, account_address=C.ACCOUNT)

    @property
    def configured(self):
        return bool(C.ACCOUNT) and (self.ex is not None or not C.LIVE)

    def enabled(self):
        return self.store.get("auto", "off") == "on"

    def round_size(self, coin, sz):
        """Hyperliquid rejects sizes with more decimals than the coin allows; round down."""
        import math
        info = self.ex.info
        dec = info.asset_to_sz_decimals[info.name_to_asset(coin)]
        f = 10 ** dec
        return math.floor(sz * f) / f

    def plan(self, pos, withdrawable):
        """What we would do for one critical position."""
        if pos["margin_type"] == "isolated" and C.ADD_MARGIN_USD > 0 and withdrawable >= C.ADD_MARGIN_USD:
            return ("add_margin", C.ADD_MARGIN_USD)
        sz = pos["size"] * C.TRIM_PCT / 100
        return ("trim", sz)

    def maybe_act(self, address, pos, withdrawable):
        """Returns a message describing what happened, or None."""
        if not self.enabled() or address.lower() != C.ACCOUNT.lower():
            return None
        coin = pos["coin"]
        if self.store.actions_since(C.ACTION_COOLDOWN_MIN * 60, coin):
            return None
        if self.store.actions_since(86400) >= C.MAX_ACTIONS_PER_DAY:
            return None
        kind, amt = self.plan(pos, withdrawable)
        live = C.LIVE and self.ex is not None
        detail = (f"add ${amt:,.0f} margin to {coin}" if kind == "add_margin"
                  else f"cut {C.TRIM_PCT:.0f}% of {coin} {pos['side']} ({amt:.6g} {coin})")
        if not live:
            self.store.log_action(coin, kind, "DRY RUN " + detail, False)
            return f"🐕 Dry run: would {detail}. Set CERB_LIVE=1 to let me act."
        try:
            if kind == "add_margin":
                res = self.ex.update_isolated_margin(amt, coin)
            else:
                amt = self.round_size(coin, amt)
                if amt <= 0:
                    return f"⚠️ {coin} position is too small to trim {C.TRIM_PCT:.0f}% of it."
                builder = {"b": C.BUILDER.lower(), "f": C.BUILDER_FEE} if C.BUILDER and C.BUILDER_FEE else None
                res = self.ex.market_close(coin, sz=amt, slippage=C.SLIPPAGE, builder=builder)
            ok = isinstance(res, dict) and res.get("status") == "ok" and "error" not in str(res.get("response", ""))
            self.store.log_action(coin, kind, f"{detail} -> {str(res)[:200]}", True)
            return (f"🐕 Done: {detail}." if ok else f"⚠️ Tried to {detail} but Hyperliquid said: {str(res)[:200]}")
        except Exception as e:
            self.store.log_action(coin, kind, f"{detail} -> error {e}", True)
            return f"⚠️ Tried to {detail} and it failed: {str(e)[:200]}"
