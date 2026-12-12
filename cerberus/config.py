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
TICK_SEC = _f("TICK_SEC", 2.5)                              # the monitor wakes this often; each wallet has its own schedule
MONITOR_FETCH_PER_MIN = _f("MONITOR_FETCH_PER_MIN", 300)    # real wallet checks a minute (weight 2 each); users come before the feed
FETCH_THREADS = int(_f("FETCH_THREADS", 8))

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

# ---- live liquidation feed + storm mode ----
FEED_CHAT = os.environ.get("CERB_FEED_CHAT", "")          # channel/group id or @username to post liquidations to
FEED_POST_MIN_USD = _f("FEED_POST_MIN_USD", 250_000)       # post liquidations at least this big
FEED_POST_GAP_SEC = _f("FEED_POST_GAP_SEC", 20)            # at most one post every N seconds (biggest waiting goes first)
FEED_QUIET_SEC = _f("FEED_QUIET_SEC", 45 * 60)
FEED_QUIET_CHECK_MIN_USD = _f("FEED_QUIET_CHECK_MIN_USD", 5_000)   # in a quiet spell, also check orders this big
FEED_QUIET_POST_MIN_USD = _f("FEED_QUIET_POST_MIN_USD", 10_000)    # and post the biggest liquidation at least this big             # no post for this long: post the biggest liquidation since
FEED_CHECK_MIN_USD = _f("FEED_CHECK_MIN_USD", 25_000)      # taker orders at least this big get checked
FEED_CHECKS_PER_MIN = int(_f("FEED_CHECKS_PER_MIN", 20))   # Hyperliquid info calls per minute for the feed
FEED_COINS = int(_f("FEED_COINS", 30))                     # busiest markets to watch
STORM_BTC_5M = _f("STORM_BTC_5M", 1.2)                     # % move that turns storm mode on
STORM_BTC_15M = _f("STORM_BTC_15M", 2.5)
STORM_ETH_5M = _f("STORM_ETH_5M", 1.8)
STORM_ETH_15M = _f("STORM_ETH_15M", 3.5)
STORM_LIQ_10M_USD = _f("STORM_LIQ_10M_USD", 5_000_000)     # or this much liquidated in 10 min
STORM_HOLD_MIN = _f("STORM_HOLD_MIN", 30)                  # stays on this long after the last trigger
STORM_FACTOR = _f("STORM_FACTOR", 1.5)                     # alert levels x this in a storm (alerts come earlier)
STORM_POLL_SEC = _f("STORM_POLL_SEC", 5)                   # check wallets this often in a storm
ETA_MIN_SPEED = _f("ETA_MIN_SPEED", 0.05)                  # %/min closing speed before we show an ETA
SITE_CA = os.environ.get("CERB_CA", "")                    # contract address shown on the site, once launched
SITE_CHAIN = os.environ.get("CERB_CHAIN", "BSC")
HQ_CHAT = os.environ.get("CERB_HQ_CHAT", "-1005660227254")       # Cerberus HQ (@CerberusERC20), the announcement channel
HQ_INTRO_MSG = int(os.environ.get("CERB_HQ_INTRO_MSG", "7"))     # its pinned intro, which says "contract address coming soon"
UW_PIN_MSG = int(os.environ.get("CERB_UW_PIN_MSG", "94"))        # The Underworld's pinned welcome
