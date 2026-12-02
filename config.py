"""Settings, all from environment variables (see .env.example)."""
import os


def _f(name, default):
    v = os.environ.get(name)
    return float(v) if v not in (None, "") else default


NETWORK = os.environ.get("HL_NETWORK", "mainnet")          # mainnet | testnet
API_URL = "https://api.hyperliquid-testnet.xyz" if NETWORK == "testnet" else "https://api.hyperliquid.xyz"

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
OWNER_CHAT_ID = os.environ.get("CERB_OWNER_CHAT_ID", "")   # only this chat can use auto-protect
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "data"))
POLL_SEC = _f("POLL_SEC", 20)

# default alert levels: distance from mark price to liquidation price, in %
WARN_PCT = _f("WARN_PCT", 15)
DANGER_PCT = _f("DANGER_PCT", 8)
CRITICAL_PCT = _f("CRITICAL_PCT", 4)
# account-wide: maintenance margin used / account value (liquidation happens at 100%)
ACCT_WARN = _f("ACCT_WARN", 50)
ACCT_DANGER = _f("ACCT_DANGER", 70)
ACCT_CRITICAL = _f("ACCT_CRITICAL", 85)
REPEAT_CRITICAL_MIN = _f("REPEAT_CRITICAL_MIN", 10)   # re-ping while still critical

# ---- auto-protect (owner only, off until both set) ----
AGENT_KEY = os.environ.get("CERB_AGENT_KEY", "")         # Hyperliquid API wallet: can trade, cannot withdraw
ACCOUNT = os.environ.get("CERB_ACCOUNT", "")             # the main account the agent trades for
LIVE = os.environ.get("CERB_LIVE", "0") == "1"           # 0 = dry run: say what it would do, send nothing
TRIM_PCT = _f("TRIM_PCT", 25)                             # cut this % of a critical position
ADD_MARGIN_USD = _f("ADD_MARGIN_USD", 0)                  # for isolated positions: add this much margin first
ACTION_COOLDOWN_MIN = _f("ACTION_COOLDOWN_MIN", 5)
MAX_ACTIONS_PER_DAY = int(_f("MAX_ACTIONS_PER_DAY", 6))
SLIPPAGE = _f("SLIPPAGE", 0.03)
# optional builder code (fee on trims; the account must approve it on Hyperliquid first)
BUILDER = os.environ.get("CERB_BUILDER", "")
BUILDER_FEE = int(_f("CERB_BUILDER_FEE", 0))             # tenths of a basis point, e.g. 10 = 0.01%
