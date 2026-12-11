# $CERBERUS: liquidation guard for Hyperliquid

🐕 Three heads, three warnings. Liquidation has to get past Cerberus first.

A Telegram bot that watches Hyperliquid perp positions and warns you before you
get liquidated. Watching is read-only: you give it a wallet address, never a key.
The bot owner can also turn on **auto-protect**, which trims a position that is
about to be liquidated, through a Hyperliquid API wallet that can trade but
cannot withdraw.

## What it does

- **Watch any wallet:** `/watch 0x… name`. Hyperliquid positions are public, so no keys are needed.
- **Three alert levels**, measured as the distance from the current price to the liquidation price:
  - 🟡 growl at 15% · 🟠 bark at 8% · 🔴 bite at 4%
  - Each person can change theirs: `/levels 20 10 5`.
- **Account-wide alert:** it also watches margin used against account value. Hyperliquid liquidates at 100%; alerts fire at 50%, 70% and 85%.
- **No spam:**
  - one alert per level change;
  - 🔴 repeats every 10 minutes while it stays critical;
  - "back to safe" only once a position clearly recovers (a 25% buffer, so it doesn't flap at a boundary);
  - "position closed" when it's gone.
- **`/status`** shows every position, its liquidation price and how far away it is.
- **Volatility-aware levels** (`cerberus/edge.py`): each coin's normal 2-hour swing (80th percentile of 2h ranges over the last week of hourly candles). Inside one swing of liquidation is at least a Bark, inside two at least a Growl, so wild coins warn earlier than the flat %. Alerts say "you're 1.4 swings away".
- **Cheapest fix across a cross account:** anchored on Hyperliquid's own liquidation price, it finds the smallest single cut (or an even trim of the whole book if no single cut is enough) and the top-up that gets the account back to the next level up, both for the worst coin on its own and for a market-wide move (each coin follows BTC by its beta from a week of hourly returns, top 10 positions; the rest count as 1:1).
- **Market-wide distance:** "a 4.7% BTC drop (alts following) liquidates the whole account", shown when it's under 30%.
- **`/test ETH long 20x`** wick test: every hour of the last 30 days as an entry, held 24h, isolated maths with the coin's maintenance rate (half the initial margin at max leverage). Gives the liquidation rate, the worst 24h wick and the highest leverage that survived 95% of holds.
- **Auto-protect** (owner only, off by default, dry run until you set `CERB_LIVE=1`). On a 🔴 alert for your own account it does one of two things:
  - cuts 25% of that position with a reduce-only market order (3% max slippage);
  - for isolated positions, adds a set amount of margin first, if you have it free.

  Limits: at most once per coin every 5 minutes, and at most 6 actions a day. It never touches anyone else's wallet.

## Run it

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # pinned; hyperliquid-python-sdk 0.24.1
python -m cerberus.main status 0xANY_ADDRESS   # quick report, no Telegram needed
cp .env.example .env                       # fill in, then: set -a; . ./.env; set +a
python -m cerberus.main bot
```

1. Create the bot with @BotFather and put its token in `TELEGRAM_BOT_TOKEN`.
2. Message your bot `/start`, then get your chat id (for example from @userinfobot) and set `CERB_OWNER_CHAT_ID`.

## Turning on auto-protect (your own account only)

1. On Hyperliquid go to **More → API** and create an API wallet. Approve it from your main wallet. API wallets can place orders but **cannot withdraw**.
2. Set these:
   - `CERB_ACCOUNT` = your main address
   - `CERB_AGENT_KEY` = the API wallet's private key (never your main key)
3. Leave `CERB_LIVE=0` at first. In Telegram send `/auto on`. Each 🔴 alert then also tells you what it *would* have done.
4. When you're happy, set `CERB_LIVE=1` and restart.

**Optional builder fee:** set `CERB_BUILDER` and `CERB_BUILDER_FEE` to add a fee to auto-trims. Your account must approve that builder on Hyperliquid first. This is where a $CERBERUS fee share would come from, once trades go through it.

## Tests

`python tests/test_edge.py` runs 20 checks on synthetic data for the volatility levels, the cheapest-fix solver (including that 1% less wouldn't be enough) and the wick test.

`python tests/test_cerberus.py` runs 18 checks with no network: risk maths, alert flow (thresholds, no repeats, 10-min critical repeat, hysteresis, recovery, closed positions) and auto-protect (off by default, dry run, cooldown, own account only, isolated margin first).

These also ran against live Hyperliquid:

- live status reports on real leaderboard accounts;
- a real alert firing on a live position;
- a signed order sent to Hyperliquid **testnet** from a fresh wallet. Testnet recognised the signer, which shows the signing and order format are correct. It was rejected only because that wallet has no account.

## Limits

- It checks every 20 seconds (`POLL_SEC`). A crash faster than that can still liquidate you, so it's a warning system, not insurance.
- The liquidation price comes from Hyperliquid itself. For cross margin it moves as your other positions move, which Cerberus picks up each cycle.
- Auto-trim sells at market. In a fast crash that can mean slippage up to the 3% cap, and the order fails if the price moves further than that.
- Auto-protect is single-account, for whoever runs the bot. Offering it to other users means each of them giving the bot an API key. That's a bigger trust and legal step: get advice first, especially in the UK.
- Perps are high-risk. Pitch Cerberus as a risk tool, never as protection from losses.

## In Telegram

- **Cards, not walls of text.** Alerts and `/status` arrive as Cerberus cards (Oxanium, green-blue). Each one has the full numbers in its caption, so they're readable in notifications and searchable.
- **`/start`** plays the animated welcome card.
- **Buttons** under every alert:
  - 📊 **Status** shows the full status card;
  - 🔕 **Mute 1h** silences growls and barks for that chat for an hour. **Bites always come through.**
- **Fallback:** if a card can't render, the same alert goes out as text, so a warning is never lost.
- **Profile:** on start-up the bot sets its command menu, short description and description. The profile photo is `cerberus/assets/profile.png`. Bots can't set their own photo, so upload it in @BotFather with `/setuserpic`.

## Deploy

It runs on Render as a Python web service (Starter plan, Frankfurt) with a 1 GB disk for its data. The build installs the requirements and downloads Chromium for the cards into the project folder. `render.yaml` describes exactly that service. Pushes to `main` deploy automatically.

1. In Render choose **New → Blueprint** and pick the repo, or create a Python web service with the build and start commands from `render.yaml`.
2. Add the 1 GB disk at `/opt/render/project/src/data`.
3. Fill in `TELEGRAM_BOT_TOKEN` and `CERB_OWNER_CHAT_ID` (your Telegram id; the bot tells you it if you send `/emojipack` before it's set).

Animated emoji: `python3 tools/make_emoji.py` redraws `cerberus/assets/emoji/*.webm` (needs Pillow and ffmpeg, only on your machine). With an owner set, the bot builds its custom emoji pack on first start, or on `/emojipack`.

## Live liquidation feed, storm mode, website

- **Feed:** Hyperliquid has no public market-wide liquidation feed, so Cerberus builds one: it streams the trade tape for the 30 busiest markets, groups fills by the taker, and checks big orders against that trader's fills, which carry a `liquidation` field. Biggest first, rate-limited (`FEED_CHECKS_PER_MIN`). Liquidations of `FEED_POST_MIN_USD` or more are posted as cards to `CERB_FEED_CHAT` (a channel the bot is admin of).
- **Storm mode:** BTC or ETH moving fast (`STORM_*`), or $5M+ caught in 10 minutes, turns it on for 30 minutes: alert levels x1.5 (earlier warnings) and wallet checks every 5 s.
- **Alerts** now carry the closing speed and time to liquidation, and the fix: margin to add, or % to cut, to get one level safer.
- **Website:** the bot's web server serves the landing page at `/` with live stats from `/api/stats` (no wallet addresses). Set `CERB_CA` to show the contract address.

Tests: `python tests/test_cerberus.py` (18 checks) and `python tests/test_telegram.py` (20 checks) run offline; `python tests/test_feed.py` needs the network.

## Auto-save (owner-only until public)
At 🔴 Bite, Cerberus closes part of the position through a Hyperliquid API (agent) wallet the user approves at app-cerber.us/link.
- Agent wallets can trade but never withdraw. The only order sent is a reduce-only IOC close (`market_close`).
- Agent keys are AES-GCM encrypted with `CERB_VAULT_KEY` (server env only). Lose that key = every user re-approves.
- Amount: Cerberus's cheapest fix for that coin, capped at the user's max (default 50%). 5 min cooldown per coin, 4 a day.
- `CERB_AUTOSAVE`: off | owner | on. Owner commands: `/autosave kill`, `/autosave unkill`.
- User commands: `/autosave [wallet]`, `on`, `off`, `max 50`, `forget`.
