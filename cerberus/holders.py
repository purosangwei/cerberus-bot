"""$AEGIS holder check for auto-save.

Alerts are free for everyone. Auto-save (Aegis closing part of a position at Shield) is for holders: the guarded
Hyperliquid address must hold at least HOLD_PCT of the $AEGIS supply on BSC. Hyperliquid addresses are ordinary
EVM addresses, so the same wallet on BSC is the one that has to hold. Read straight from a public BSC node.
"""
import os
import time

import requests

BSC_RPC = [u for u in os.environ.get("CERB_BSC_RPC", "https://bsc-dataseed.bnbchain.org,https://bsc-rpc.publicnode.com").split(",") if u]
HOLD_PCT = float(os.environ.get("CERB_HOLD_PCT", "0.1") or 0.1)      # % of supply needed for auto-save
TTL = 600                                                             # re-check a wallet at most every 10 minutes

_cache = {}


def _call(to, data):
    for url in BSC_RPC:
        try:
            r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                         "params": [{"to": to, "data": data}, "latest"]}, timeout=8).json()
            if r.get("result") not in (None, "0x"):
                return int(r["result"], 16)
        except Exception:
            continue
    return None


def held_pct(address, ca):
    """Share of the $AEGIS supply this address holds on BSC, in %. None when the chain can't be read."""
    if not ca:
        return None
    key = (address.lower(), ca.lower())
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    bal = _call(ca, "0x70a08231" + address.lower().replace("0x", "").rjust(64, "0"))    # balanceOf
    sup = _call(ca, "0x18160ddd")                                                       # totalSupply
    pct = None if bal is None or not sup else bal * 100 / sup
    if pct is not None:
        _cache[key] = (time.time(), pct)
        return pct
    # BSC node unreachable: use the last balance we read (up to a day old), so a holder isn't skipped at Shield
    # because of a hiccup. A wallet that sold still loses access once the chain can be read again.
    if hit and time.time() - hit[0] < 86400:
        return hit[1]
    return None


def is_holder(address, ca):
    p = held_pct(address, ca)
    return p is not None and p + 1e-12 >= HOLD_PCT
