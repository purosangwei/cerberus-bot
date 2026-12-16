"""$AEGIS: liquidation guard for Hyperliquid, Binance Futures and Aster, in Telegram.

  python -m cerberus.main status <address>   # print a position report, no Telegram needed
  python -m cerberus.main bot                # run the Telegram bot + monitor (needs TELEGRAM_BOT_TOKEN)
"""
import html
import html as _html
import json
import os
import re
import sys
import tempfile
import threading
import time
import traceback

import requests

from . import config as C
from . import cards
from .monitor import check, enrich, short, status_text
from . import edge
from .risk import market_line
from . import tgformat
from . import emoji
from .liqfeed import Feed
from .risk import assess
from .protect import Protector
from . import autosave as AS
from . import holders as HOLD
from . import binance as BN
from . import aster as AST
from .store import Store

ASSETS = os.path.join(os.path.dirname(__file__), "assets")
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
_S = requests.Session()


def info(payload):
    return _S.post(C.API_URL + "/info", json=payload, timeout=15).json()


MKT = edge.Market(info)


_BNK = None   # Binance key store, set up with the bot
_ASK = None   # Aster key store
_ATR = None   # Aster auto-save wallets


def keyed(address):
    """A venue reached through a read-only API key (Binance, Aster), not a Hyperliquid address."""
    return BN.is_binance(address) or AST.is_aster(address)


def fetch_state(address):
    if BN.is_binance(address):
        return _BNK.fetch_state(address)
    if AST.is_aster(address):
        return _ASK.fetch_state(address)
    r = _S.post(C.API_URL + "/info", json={"type": "clearinghouseState", "user": address}, timeout=15)
    r.raise_for_status()
    st = r.json()
    # Unified / portfolio-margin accounts keep the money in the spot balance, so the perps summary reads $0.
    # Then the account value is the spot USDC plus the positions' open profit (spot read at most once a minute).
    try:
        cross = float((st.get("crossMarginSummary") or {}).get("accountValue") or 0)
        if cross <= 0 and st.get("assetPositions"):
            hit = _SPOT.get(address)
            if not hit or time.time() - hit[0] > 60:
                sp = _S.post(C.API_URL + "/info", json={"type": "spotClearinghouseState", "user": address}, timeout=15).json()
                usdc = sum(float(b.get("total") or 0) for b in sp.get("balances", []) if b.get("coin") == "USDC")
                hit = _SPOT[address] = (time.time(), usdc)
            if hit[1] > 0:
                upnl = sum(float((a.get("position") or {}).get("unrealizedPnl") or 0) for a in st["assetPositions"])
                st["accountValueTotal"] = hit[1] + upnl
    except Exception:
        pass
    return st


_SPOT = {}


HELP = """🛡  <b>A E G I S</b>
<i>Perps risk layer.</i>
Hyperliquid · Binance Futures · Aster

<blockquote>🔵  <b>WATCH</b>   ·  {0:g}% from liquidation
🟠  <b>BRACE</b>     ·  {1:g}%
🔴  <b>SHIELD</b>      ·  {2:g}%  ·  ignores mute</blockquote>

<b>▸ Start</b>
Hyperliquid  /watch <code>0xYourAddress name</code>
Binance  /binance  <i>(read-only API key)</i>
Aster  /aster  <i>(read-only API wallet)</i>
<i>Read-only monitoring. Alerts are free.</i>

<b>▸ Holders are shielded</b>
Hold {3:g}% of $AEGIS for automated de-risking. At 🔴 Shield, Aegis places a reduce-only order sized to restore a safe margin buffer. /autosave
<i>Reduce-only. No withdrawal permissions.</i>

<b>▸ Commands</b>
<pre>/status          positions now
/list            monitored wallets
/levels 15 8 4   set your alerts
/test ETH long 20x  stress test
/unwatch name    stop monitoring
/autosave        holders: de-risking
/binance forget  delete your Binance key
/aster forget    unlink Aster</pre>

<b>▸ Links</b>
<a href="https://underaegis.xyz">Website</a>  ·  <a href="https://x.com/AegisPerps">X</a>  ·  <a href="https://t.me/AegisHQ">HQ</a>  ·  <a href="https://t.me/AegisLiquidations">Live liqs</a>

<code>polls every 20s · risk tooling, not insurance</code>"""


DESCRIPTION = ("🛡 Aegis is a perps risk layer.\n\nLiquidation monitoring for Hyperliquid, Binance Futures and Aster.\n\n"
               "Hyperliquid: /watch your wallet address. No keys.\n"
               "Binance: /binance, read-only API key.\nAster: /aster, read-only API wallet.\n\n"
               "🔵 Watch at 15% from liquidation\n🟠 Brace at 8%\n🔴 Shield at 4%\n\n"
               "Alerts are free. Holders (0.1% of $AEGIS) are shielded: at Shield, Aegis places a reduce-only order sized to restore a safe margin buffer.\n\n"
               "🌐 underaegis.xyz\n𝕏 @AegisPerps\n💬 @AegisHQ\n⚡️ @AegisLiquidations")
assert len(DESCRIPTION) <= 512, len(DESCRIPTION)  # Telegram refuses longer, silently keeping the old text

def _b(text, data, style=None):
    # style: "success" (green), "primary" (blue) or "danger" (red); none = Telegram's default grey
    b = {"text": text, "callback_data": data}
    if style:
        b["style"] = style
    return b


MAIN_KB = {"inline_keyboard": [
    [_b("🛡  Monitor a wallet", "guard", "success")],
    [_b("📊  Status", "status", "primary"), _b("👛  Wallets", "wallets")],
    [_b("⚙️  Levels", "levels"), _b("❔  Help", "help")]]}
BACK_KB = {"inline_keyboard": [[_b("◂  Menu", "menu")]]}
GUARD_KB = {"inline_keyboard": [[_b("🟨  Binance", "binance"), _b("✴️  Aster", "aster")], [_b("◂  Menu", "menu")]]}
ALERT_KB = {"inline_keyboard": [[_b("📊  Status", "status", "primary"), _b("🔕  Mute 1h", "mute")], [_b("◂  Menu", "menu")]]}
PRESETS = [("Early", (20, 10, 5), "success"), ("Default", (15, 8, 4), "primary"), ("Late", (10, 5, 2.5), "danger")]

WELCOME = ("🛡  <b>A E G I S</b>\n<i>Perps risk layer.</i>\n\n"
           "Liquidation monitoring for Hyperliquid, Binance Futures and Aster. Alerts are free.\n"
           "🔴 <b>Holders are shielded</b> through automated de-risking: as liquidation nears, Aegis places a reduce-only order sized to restore a safe margin buffer.\n\n"
           "Select an option to begin.")
MENU = "🛡  <b>A E G I S</b>  ·  <i>menu</i>"


def uk_time():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Europe/London")).strftime("%H:%M UK")


SITE = os.path.join(os.path.dirname(__file__), "site")
_TYPES = {".html": "text/html; charset=utf-8", ".woff2": "font/woff2", ".webm": "video/webm", ".png": "image/png",
          ".jpg": "image/jpeg", ".json": "application/json", ".mp4": "video/mp4"}


_WICK = {}            # (coin, side, lev) -> (time, result)
_WICK_FETCHES = []    # times of uncached candle pulls, to stay well inside Hyperliquid's limits


def _wick_api(coin, side, lev):
    coin, side = coin.strip().upper()[:20], side.lower()
    try:
        lev = float(lev)
    except ValueError:
        return 400, {"error": "Leverage should be a number."}
    MKT.max_lev("BTC")
    if coin not in MKT._meta[1]:
        return 404, {"error": f"{coin or 'That coin'} isn't on Hyperliquid."}
    mx = MKT.max_lev(coin)
    if side not in ("long", "short"):
        side = "long"
    if not 1 <= lev <= mx:
        return 400, {"error": f"{coin} goes from 1x to {mx:g}x.", "max": mx}
    key = (coin, side, round(lev, 1))
    hit = _WICK.get(key)
    if hit and time.time() - hit[0] < 600:
        return 200, hit[1]
    if (coin, 30) not in MKT._candles:
        now = time.time()
        _WICK_FETCHES[:] = [t for t in _WICK_FETCHES if now - t < 60]
        if len(_WICK_FETCHES) >= 20:
            return 429, {"error": "Busy right now. Try again in a minute."}
        _WICK_FETCHES.append(now)
    cs = MKT.candles(coin, days=30)
    if len(cs) < 48:
        return 503, {"error": "Couldn't get price history just now."}
    r = edge.wick_test(cs, side, lev, MKT.mm(coin), 24, mx)
    r.update({"coin": coin, "side": side, "lev": lev, "max": mx})
    if len(_WICK) > 2000:
        _WICK.clear()
    _WICK[key] = (time.time(), r)
    return 200, r


def _health_server(port, bot=None):
    """Health checks, plus the landing page (/), live stats (/api/stats) and its assets."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype, cache="no-store"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(body)))
            if self.path.startswith(("/assets/", "/api/stats", "/api/test", "/api/coins")):
                self.send_header("Access-Control-Allow-Origin", "*")   # public data and media, readable from the preview site
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            try:
                if path in ("/", "/index.html"):
                    with open(os.path.join(SITE, "index.html"), "rb") as f:
                        return self._send(200, f.read(), _TYPES[".html"], "public, max-age=60")
                if path == "/link":
                    with open(os.path.join(SITE, "link.html"), "rb") as f:
                        return self._send(200, f.read(), _TYPES[".html"])
                if path == "/api/link":
                    from urllib.parse import parse_qs
                    t = parse_qs(self.path.partition("?")[2]).get("t", [""])[0]
                    tok = bot.saver.read_token(t) if bot and AS._vault() and AS.ENABLED != "off" else None
                    if not tok:
                        return self._send(400, json.dumps({"error": "This link has expired. Send /autosave in the bot for a new one."}).encode(), _TYPES[".json"])
                    return self._send(200, json.dumps({"address": tok["address"], "agent": tok["agent"], "name": tok["name"],
                                                       "chain": "Testnet" if C.NETWORK == "testnet" else "Mainnet"}).encode(), _TYPES[".json"])
                if path == "/api/stats":
                    st = bot.feed.snapshot() if bot else {}
                    st.update(bot=(bot.username if bot else ""), ca=(bot.ca() if bot else C.SITE_CA), chain=C.SITE_CHAIN)
                    for e in st.get("recent", []):
                        e.pop("user", None)  # no wallet addresses on the public page
                    if st.get("biggest"):
                        st["biggest"] = {k: v for k, v in st["biggest"].items() if k != "user"}
                    return self._send(200, json.dumps(st).encode(), _TYPES[".json"])
                if path == "/api/coins":
                    MKT.max_lev("BTC")
                    coins = sorted(MKT._meta[1].items(), key=lambda kv: kv[0])
                    return self._send(200, json.dumps([{"coin": c, "max": m} for c, m in coins]).encode(), _TYPES[".json"], "public, max-age=600")
                if path == "/api/test":
                    from urllib.parse import parse_qs
                    q = {k: v[0] for k, v in parse_qs(self.path.partition("?")[2]).items()}
                    code, body = _wick_api(q.get("coin", ""), q.get("side", "long"), q.get("lev", ""))
                    return self._send(code, json.dumps(body).encode(), _TYPES[".json"])
                if path.startswith("/assets/"):
                    rel = os.path.normpath(path[len("/assets/"):]).lstrip("/")
                    full = os.path.join(ASSETS, rel)
                    if ".." not in rel and os.path.isfile(full) and os.path.splitext(full)[1] in _TYPES:
                        with open(full, "rb") as f:
                            data = f.read()
                        ctype = _TYPES[os.path.splitext(full)[1]]
                        rng = self.headers.get("Range", "")
                        if rng.startswith("bytes="):  # Safari only plays video served in ranges
                            a, _, b = rng[6:].split(",")[0].partition("-")
                            n = len(data)
                            start = int(a) if a else max(0, n - int(b or 0))
                            end = min(int(b), n - 1) if a and b else n - 1
                            if start >= n or start > end:
                                self.send_response(416); self.send_header("Content-Range", f"bytes */{n}"); self.end_headers(); return
                            body = data[start:end + 1]
                            self.send_response(206)
                            self.send_header("Content-Type", ctype)
                            self.send_header("Content-Range", f"bytes {start}-{end}/{n}")
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Access-Control-Allow-Origin", "*")
                            self.send_header("Cache-Control", "public, max-age=86400")
                            self.send_header("Content-Length", str(len(body)))
                            self.end_headers()
                            if self.command != "HEAD":
                                self.wfile.write(body)
                            return
                        return self._send(200, data, ctype, "public, max-age=86400")
                if path == "/health":
                    return self._send(200, b"aegis ok", "text/plain")
                return self._send(404, b"not found", "text/plain")
            except Exception:
                traceback.print_exc()
                return self._send(500, b"error", "text/plain")

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if path != "/api/link" or not bot or n > 4096:
                    return self._send(404, b"not found", "text/plain")
                d = json.loads(self.rfile.read(n) or b"{}")
                with bot.lock:
                    code, body, chat = bot.saver.finish_link(str(d.get("t", "")), d.get("action"), d.get("signature") or {}, d.get("nonce"))
                if chat:
                    bot.send(chat, "🟢 <b>De-risking is on.</b> At 🔴 Shield, Aegis "
                                   "places a reduce-only order sized to restore a safe margin buffer. /autosave to change or stop.", html=True)
                return self._send(code, json.dumps(body).encode(), _TYPES[".json"])
            except Exception:
                traceback.print_exc()
                return self._send(500, json.dumps({"error": "Something went wrong. Try the link again."}).encode(), _TYPES[".json"])

        def log_message(self, *a):
            pass
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


class Bot:
    def __init__(self):
        self.store = Store()
        self.lock = threading.Lock()
        self.protector = Protector(self.store)
        self.saver = AS.AutoSave(self.store)
        global _BNK
        _BNK = BN.Keys(self.store)
        global _ASK
        _ASK = AST.Keys(self.store)
        global _ATR
        _ATR = AST.Traders(self.store)
        for r in self.store.db.execute("select rowid, address from watches where address like 'as:%' and label='Aster'").fetchall():
            k = _ASK.get(r["address"])
            if k:
                self.store.db.execute("update watches set label=? where rowid=?", (f"{k[0][:6]}…{k[0][-4:]}", r["rowid"]))
        self.store.db.commit()
        self.api = f"https://api.telegram.org/bot{C.TELEGRAM_BOT_TOKEN}"
        self.post_queue, self.post_lock = [], threading.Lock()
        self.username = ""
        self.feed = Feed(self.store, on_liq=self.on_liq, on_storm=self.on_storm, store_lock=self.lock)
        self.apply_ca_menu()   # Buy and Chart in the menu once the coin is live

    def send(self, chat, text, kb=None, html=False, fancy=True):
        # everything goes out as HTML so the animated emoji can be swapped in; plain text is escaped first
        if not html:
            text = _html.escape(text)
        tries = emoji.variants(text, kb, fancy)
        for v in tries:
            t, k = v[0], v[1]
            try:
                body = {"chat_id": chat, "text": t, "disable_web_page_preview": True, "parse_mode": "HTML"}
                if k:
                    body["reply_markup"] = k
                r = _S.post(self.api + "/sendMessage", json=body, timeout=15)
                if r.ok and r.json().get("ok"):
                    emoji.settle(tries[0], v)
                    return
                print("send failed", chat, r.status_code, r.text[:200], flush=True)
            except Exception as e:
                print("send error", chat, repr(e)[:200], flush=True)

    def tg(self, method, data, files=None):
        """Raw Bot API call for the emoji pack (multipart when uploading files)."""
        try:
            if files:
                r = _S.post(f"{self.api}/{method}", data=data, files=files, timeout=120)
            else:
                r = _S.post(f"{self.api}/{method}", json=data, timeout=30)
            return r.json()
        except Exception as e:
            return {"ok": False, "description": str(e)}

    def build_emoji(self, chat=None, force=False):
        try:
            name, m = emoji.ensure_pack(self.tg, C.OWNER_CHAT_ID, force=force)
            print("emoji pack", name, len(m), flush=True)
            with self.lock:
                self.store.put("emoji_art", emoji.art_hash())
                self.store.commit()
            if chat:
                self.send(chat, f"🛡  <b>Emoji pack ready</b> · {len(m)} animated icons\nhttps://t.me/addemoji/{name}", BACK_KB, html=True)
        except Exception as e:
            traceback.print_exc()
            if chat:
                self.send(chat, f"Couldn't build the emoji pack: {e}"[:300])

    def _send_file(self, method, field, chat, path, caption, kb=None, html=False, fancy=True):
        caption = caption[:1000] if html else _html.escape(caption[:1000])
        tries = emoji.variants(caption, kb, fancy)
        for v in tries:
            data = {"chat_id": str(chat), "caption": v[0], "parse_mode": "HTML"}
            if v[1]:
                data["reply_markup"] = json.dumps(v[1])
            with open(path, "rb") as fh:
                r = _S.post(f"{self.api}/{method}", data=data, files={field: fh}, timeout=60)
            if r.ok and r.json().get("ok"):
                emoji.settle(tries[0], v)
                return True
            print(method, "failed", chat, r.status_code, r.text[:200], flush=True)
        return False

    def send_card(self, chat, html_doc, caption, kb=None, tag=None, html=False):
        """Render a card on the film's stage and send it as a photo; fall back to plain text if rendering fails."""
        try:
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "card.png")
                if tag:
                    cards.render_staged(html_doc, path, *tag, scale=1.5)
                else:
                    cards.render(html_doc, path, scale=1.5)
                if self._send_file("sendPhoto", "photo", chat, path, caption, kb, html=html):
                    return
        except Exception:
            traceback.print_exc()
        self.send(chat, caption, kb, html=html)

    def send_welcome(self, chat):
        path = os.path.join(ASSETS, "welcome.mp4")
        try:
            if os.path.exists(path) and self._send_file("sendAnimation", "animation", chat, path, WELCOME, MAIN_KB, html=True):
                return
        except Exception:
            traceback.print_exc()
        self.send(chat, WELCOME, MAIN_KB, html=True)

    # ---------------------------------------------------------------- menu screens (image + buttons)
    def panel(self, name, html_fn):
        return cards.render_cached(name, html_fn(), os.path.join(C.DATA_DIR, "img_aegis"))

    def send_photo(self, chat, path, caption, kb):
        try:
            if self._send_file("sendPhoto", "photo", chat, path, caption, kb, html=True):
                return
        except Exception:
            traceback.print_exc()
        self.send(chat, caption, kb, html=True)

    def screen(self, chat, which):
        if which == "menu":
            return self.send_photo(chat, os.path.join(ASSETS, "menu.jpg"), MENU, MAIN_KB)
        if which == "guard":
            with self.lock:
                self.store.put(f"await:{chat}", "watch")
            return self.send_photo(chat, self.panel("guard", cards.guard_panel),
                                   "👛  Paste your Hyperliquid address below\n<code>0xYourAddress name</code>\n\nOn Binance Futures or Aster? Tap below.", GUARD_KB)
        if which == "help":
            return self.send(chat, HELP.format(*self.levels_of(chat), HOLD.HOLD_PCT), BACK_KB, html=True)
        if which in ("levels", "how"):  # "how" = the old Heads button, still on older menus in chats
            lv = self.levels_of(chat)
            return self.send_photo(chat, self.levels_img(lv), self.levels_caption(lv), self.levels_kb(lv))
        if which == "wallets":
            text, kb = self.wallets_view(chat)
            if text is None:
                return self.screen(chat, "guard")
            return self.send(chat, text, kb, html=True)

    def levels_of(self, chat):
        with self.lock:
            ws = self.store.watches(chat)
            pref = self.store.get(f"levels:{chat}")
        if ws:
            return (ws[0]["warn"], ws[0]["danger"], ws[0]["critical"])
        if pref:
            return tuple(float(x) for x in pref.split(","))
        return (C.WARN_PCT, C.DANGER_PCT, C.CRITICAL_PCT)

    def levels_img(self, lv):
        return cards.render_cached("levels2_" + "_".join(f"{x:g}" for x in lv), cards.levels_panel(*lv), os.path.join(C.DATA_DIR, "img_aegis"))

    def levels_caption(self, lv):
        return f"🎚  Alerts at <b>{lv[0]:g}%</b> · <b>{lv[1]:g}%</b> · <b>{lv[2]:g}%</b> from liquidation.\nPick a preset, or send <code>/levels 12 6 3</code>"

    def levels_kb(self, lv):
        row = []
        for n, v, style in PRESETS:
            on = tuple(float(x) for x in v) == tuple(lv)
            row.append(_b(("● " if on else "") + n, "lv:" + ",".join(f"{x:g}" for x in v), style))
        return {"inline_keyboard": [row, [_b("◂  Menu", "menu")]]}

    def wallets_view(self, chat):
        with self.lock:
            ws = self.store.watches(chat)
        if not ws:
            return None, None
        lines = ["<b>👛  Monitored</b>", ""]
        rows = []
        for w in ws:
            name = short(w["address"], w["label"])
            lines.append(f"<b>{html.escape(name)}</b>  <code>{w['address'][:6]}…{w['address'][-4:]}</code>")
            rows.append([_b(f"📊  {name}", "st:" + w["address"], "primary"), _b("✖  Remove", "rm:" + w["address"], "danger")])
        rows.append([_b("➕  Add wallet", "guard", "success"), _b("◂  Menu", "menu")])
        return "\n".join(lines), {"inline_keyboard": rows}

    def edit_photo(self, chat, msg_id, path, caption, kb):
        try:
            tries = emoji.variants(caption, kb)
            for v in tries:
                media = {"type": "photo", "media": "attach://p", "caption": v[0], "parse_mode": "HTML"}
                with open(path, "rb") as fh:
                    r = _S.post(self.api + "/editMessageMedia", data={"chat_id": str(chat), "message_id": str(msg_id),
                                "media": json.dumps(media), "reply_markup": json.dumps(v[1])}, files={"p": fh}, timeout=60)
                if r.ok:
                    emoji.settle(tries[0], v)
                    return True
            return False
        except Exception:
            traceback.print_exc()
            return False

    def watch(self, chat, address, label=""):
        with self.lock:
            if len(self.store.watches(chat)) >= 10:
                return self.send(chat, "You can guard up to 10 wallets. Remove one first.", BACK_KB)
            self.store.add_watch(chat, address, label)
            pref = self.store.get(f"levels:{chat}")
            if pref:
                self.store.set_levels(chat, *(float(x) for x in pref.split(",")))
            self.store.put(f"await:{chat}", "")
            w = [x for x in self.store.watches(chat) if x["address"] == address.lower()][0]
        self.send(chat, f"🛡  <b>Guarding {html.escape(short(address.lower(), label))}.</b>\nI'll warn you as positions near liquidation.", html=True)
        self.send_status(chat, w)

    def send_status(self, chat, w):
        return self.status_all(chat, [w])

    @staticmethod
    def venue_of(addr):
        return "Aster" if AST.is_aster(addr) else "Binance" if BN.is_binance(addr) else "Hyperliquid"

    def status_all(self, chat, ws):
        """One answer for all wallets: a card for each wallet with open positions, and every other wallet folded into
        one short list on the last message. A dead Aster link (Aegis's API wallet no longer authorised) is removed."""
        cards_out, quiet = [], []
        for w in ws[:10]:
            name, addr = short(w["address"], w["label"]), w["address"]
            try:
                state = fetch_state(addr)
            except AST.AsterError as e:
                if "recognise" in str(e) or "isn't linked" in str(e):
                    with self.lock:
                        self.store.remove_watch(chat, addr)
                    if _ASK.get(addr) is not None or _ASK.agent_of(addr):
                        _ASK.forget(addr)
                    print("aster link dropped, unwatched", addr, flush=True)
                    quiet.append(f"🗑 {name} · Aster no longer recognises it, so I've removed it")
                else:
                    quiet.append(f"⚪ {name} · {self.venue_of(addr)} · couldn't reach it just now")
                continue
            except Exception:
                quiet.append(f"⚪ {name} · {self.venue_of(addr)} · couldn't reach it just now")
                continue
            a = assess(state, w["warn"], w["danger"], w["critical"], C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
            if not a["positions"]:
                quiet.append(f"⚪ {name} · {self.venue_of(addr)} · no positions · {tgformat._money(a['account']['value'])}")
                continue
            enrich(a, w, MKT)
            cap = tgformat.status_caption(a["account"], a["positions"], name)
            extra = [x for x in [market_line(a["account"])] + [edge.fix_text(p["fix"]) if p.get("fix") and "cut" in p["fix"] else ""
                                                              for p in a["positions"][:1]] if x]
            if extra:
                cap += "\n\n" + "\n".join(tgformat._e(x) for x in extra)
            cards_out.append((a, name, cap))
        tail = ("\n\n" + "\n".join(html.escape(q, quote=False) for q in quiet)) if quiet else ""
        if not cards_out:
            n = len([q for q in quiet if q.startswith("⚪")])
            head = "No open positions." if n else ""
            if not quiet:
                return self.send(chat, "Not watching anything yet. /watch 0xYourAddress", BACK_KB)
            return self.send(chat, (head + tail).strip(), ALERT_KB, html=True)
        for k, (a, name, cap) in enumerate(cards_out):
            last = k == len(cards_out) - 1
            self.send_card(chat, cards.status_card(a["account"], a["positions"], name, uk_time()),
                           cap + (tail if last else ""), ALERT_KB if last else None,
                           cards.status_tag(a["account"], a["positions"]), html=True)

    def wick_test(self, chat, args):
        """/test ETH long 20x — would this trade have survived the last 30 days of wicks?"""
        usage = "Try: /test ETH long 20x"
        coin = side = None
        lev = None
        for a in args:
            al = a.lower().rstrip("x")
            if a.lower() in ("long", "short"):
                side = a.lower()
            elif al.replace(".", "", 1).isdigit():
                lev = float(al)
            elif coin is None:
                coin = a.upper()
        if not coin or not lev:
            return self.send(chat, usage)
        side = side or "long"
        mx = MKT.max_lev(coin)
        if coin not in MKT._meta[1]:
            return self.send(chat, f"I can't find {coin} on Hyperliquid. {usage}")
        if not 1 <= lev <= mx:
            return self.send(chat, f"{coin} goes up to {mx:g}x on Hyperliquid.")
        cs = MKT.candles(coin, days=30)
        if len(cs) < 48:
            return self.send(chat, "Couldn't get enough price history just now. Try again in a minute.")
        r = edge.wick_test(cs, side, lev, MKT.mm(coin), 24, mx)
        verdict = ("🟢 Survived every 24h hold" if r["rate"] == 0 else
                   f"{'🔴' if r['rate'] > 0.25 else '🟠' if r['rate'] > 0.05 else '🔵'} Liquidated in {r['rate'] * 100:.0f}% of 24h holds")
        safe = (f"Survives 95% of holds at <b>{r['safe_lev']}x</b> or less" if r["safe_lev"] >= 1
                else "Even 1x got caught in 5%+ of holds")
        txt = (f"🛡  <b>Stress test · {coin} {side} {lev:g}x</b>\n"
               f"<i>Every hour of the last 30 days as an entry, held for 24h</i>\n\n"
               f"{verdict}\n"
               f"Worst 24h wick against you: <b>{r['worst_pct']:.1f}%</b>\n"
               f"{safe}")
        return self.send(chat, txt, BACK_KB, html=True)

    def muted(self, chat):
        with self.lock:
            return float(self.store.get(f"mute:{chat}", 0) or 0) > time.time()

    # ---------------------------------------------------------------- commands
    def handle(self, chat, text, msg_id=None):
        parts = text.strip().split()
        if not parts:
            return
        cmd, args = parts[0].split("@")[0].lower(), parts[1:]
        owner = C.OWNER_CHAT_ID and str(chat) == str(C.OWNER_CHAT_ID)
        with self.lock:
            waiting = self.store.get(f"await:{chat}") == "watch"
        if cmd == "/start":
            if owner and not emoji.ids():   # Telegram only lets a bot make a pack for someone who has started it
                threading.Thread(target=self.build_emoji, daemon=True).start()
            return self.send_welcome(chat)
        if cmd == "/help":
            return self.screen(chat, "help")
        if cmd == "/menu":
            return self.screen(chat, "menu")
        with self.lock:
            key_wait = self.store.get(f"await:{chat}") or ""
        if key_wait in ("binance", "aster") and not cmd.startswith("/"):
            return (self.binance_link if key_wait == "binance" else self.aster_link)(chat, parts, msg_id)
        if key_wait in ("binance", "aster"):   # any command cancels waiting for a key
            with self.lock:
                self.store.put(f"await:{chat}", "")
        if cmd == "/binance":
            return self.binance_cmd(chat, args)
        if cmd == "/aster":
            return self.aster_cmd(chat, args)
        if cmd == "/ca":
            return self.ca_cmd(chat)
        if cmd == "/setca":
            if not owner:
                return self.send(chat, "I don't know that one.", MAIN_KB)
            return threading.Thread(target=self.setca, args=(chat, args), daemon=True).start()
        if not cmd.startswith("/") and ADDR.match(parts[0]):  # pasted an address
            return self.watch(chat, parts[0], " ".join(parts[1:])[:24])
        if waiting and not cmd.startswith("/"):
            return self.send(chat, "That doesn't look like a Hyperliquid address. It's 0x followed by 40 characters.", BACK_KB)
        if cmd == "/watch":
            if not args or not ADDR.match(args[0]):
                return self.screen(chat, "guard")
            return self.watch(chat, args[0], " ".join(args[1:])[:24])
        if cmd == "/list":
            return self.screen(chat, "wallets")
        if cmd == "/levels" and not args:
            return self.screen(chat, "levels")
        with self.lock:
            if cmd == "/unwatch":
                if not args:
                    return self.send(chat, "Which one? /unwatch <address or name>")
                n = self.store.remove_watch(chat, args[0])
                left = {w["address"] for w in self.store.watches(chat)}
                _BNK.prune(chat, left)   # unwatched Binance -> key deleted
                for i in _ASK.for_chat(chat):   # unwatched Aster -> Aegis forgets its API wallet
                    if i not in left and _ASK.get(i):
                        _ASK.forget(i)
                return self.send(chat, "Stopped watching it." if n else "I wasn't watching that.")
            if cmd == "/status":
                ws = self.store.watches(chat)
                if args:
                    k = args[0].lower()
                    ws = [w for w in ws if w["address"] == k or w["label"].lower() == k]
                if not ws:
                    return self.send(chat, "Not watching that. /watch 0xYourAddress")
                return self.status_all(chat, ws)
            if cmd == "/levels":
                try:
                    a, b, c = (float(x) for x in args[:3])
                    assert 0 < c < b < a <= 90
                except Exception:
                    return self.send(chat, "Send three numbers, biggest first, e.g. /levels 15 8 4")
                self.store.set_levels(chat, a, b, c)
                self.store.put(f"levels:{chat}", f"{a:g},{b:g},{c:g}")
                return self.send(chat, f"Alerts set at {a:g}% / {b:g}% / {c:g}% from liquidation.", BACK_KB)
            if cmd == "/test":
                return self.wick_test(chat, args)
            if cmd == "/emojipack":
                if not C.OWNER_CHAT_ID:
                    return self.send(chat, f"Your Telegram id is <code>{chat}</code>. Set it as CERB_OWNER_CHAT_ID on Render, then send /emojipack again.", html=True)
                if not owner:
                    return self.send(chat, "I don't know that one.", MAIN_KB)
                threading.Thread(target=self.build_emoji, args=(chat, bool(args and args[0] == "force")), daemon=True).start()
                return self.send(chat, "🛡  Building the emoji pack…")
            if cmd in ("/autosave", "/auto"):
                return self.autosave_cmd(chat, args, owner)
            return self.send(chat, "I don't know that one.", MAIN_KB)

    # ---------------------------------------------------------------- contract address (launch day)
    def ca(self):
        return (self.store.get("ca") or C.SITE_CA or "").strip()

    def holder_ok(self, addr):
        """In holders mode, auto-save only acts for wallets holding enough $AEGIS. Tells the owner of the wallet once a day
        when a save was skipped because they don't hold, so it never silently does nothing."""
        if AS.ENABLED != "holders":
            return True
        rule = self.saver.rule(addr)
        if not rule or not rule["on_"]:
            return True                                    # nothing would happen anyway
        if C.OWNER_CHAT_ID and str(rule["chat_id"]) == str(C.OWNER_CHAT_ID):
            return True
        ca = self.ca()
        if ca and HOLD.is_holder(self.hold_addr(addr), ca):
            return True
        key = f"holdnote:{addr.lower()}"
        if time.time() - float(self.store.get(key) or 0) > 86400:
            with self.lock:
                self.store.put(key, time.time())
            self.send(rule["chat_id"], f"🔴 Shield hit; de-risking skipped: <code>{_html.escape(short(addr))}</code> no longer holds "
                                       f"{HOLD.HOLD_PCT:g}% of $AEGIS. Your alerts keep coming.", html=True)
        return False

    @staticmethod
    def hold_addr(addr):
        """The BSC wallet whose $AEGIS counts for this guarded account: the address itself, or an Aster login."""
        if AST.is_aster(addr):
            k = _ASK.get(addr)
            return k[0] if k and AST.ADDR.match(k[0]) else ""
        return addr

    @staticmethod
    def ca_links(ca):
        return f"https://flap.sh/bnb/{ca.lower()}", f"https://gmgn.ai/bsc/token/{ca}"

    def ca_row(self, ca):
        buy, chart = self.ca_links(ca)
        return [{"text": "🔵  Buy $AEGIS", "url": buy}, {"text": "📈  Chart", "url": chart}]

    def apply_ca_menu(self):
        """Adds the Buy and Chart row to the bot's main menu, once there's a contract address."""
        ca = self.ca()
        rows = [r for r in MAIN_KB["inline_keyboard"] if not (r and "url" in r[0] and ("flap.sh/bnb/" in r[0]["url"] or "outputCurrency=" in r[0]["url"]))]
        if ca:
            rows.insert(1, self.ca_row(ca))
        MAIN_KB["inline_keyboard"] = rows

    def ca_cmd(self, chat):
        ca = self.ca()
        if not ca:
            return self.send(chat, "$AEGIS isn't live yet. Follow @AegisHQ for the launch.", MAIN_KB)
        return self.send(chat, f"🛡  <b>$AEGIS</b> on BSC\n<code>{ca}</code>\n\nTap the address to copy it.",
                         {"inline_keyboard": [self.ca_row(ca)]}, html=True)

    def setca(self, chat, args):
        """Owner only. One message on launch day: site, bot menu, HQ intro, HQ launch post (pinned) and the Breach pin."""
        ca = (args[0] if args else "").strip()
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", ca):
            return self.send(chat, "Send it like this:\n<code>/setca 0x…</code>\n(0x and 40 characters)", html=True)
        first = not self.ca()
        with self.lock:
            self.store.put("ca", ca)
        self.apply_ca_menu()
        done = ["✅ Website shows it now", "✅ Bot menu has Buy and Chart"]
        row = self.ca_row(ca)
        code = f"<code>{ca}</code>"

        def step(label, r):
            done.append(("✅ " if r.get("ok") else "⚠️ ") + label + ("" if r.get("ok") else f": {str(r.get('description', ''))[:120]}"))
            return r

        # HQ intro: "coming soon" becomes the address
        intro = ("🛡 <b>Aegis</b>\n<i>Hold the line.</i>\n\n"
                 "Aegis is a perps risk layer. It monitors Hyperliquid, Binance Futures and Aster positions and alerts at "
                 "🔵 15%, 🟠 8% and 🔴 4% from liquidation, each with the smallest fix that restores headroom.\n\n"
                 f"<b>Alerts are free. Holders are shielded</b> through automated de-risking: hold {HOLD.HOLD_PCT:g}% of $AEGIS and at 🔴 Shield, Aegis "
                 "places a reduce-only order sized to restore a safe margin buffer. Reduce-only, no withdrawal permissions.\n\n"
                 f"<b>$AEGIS</b> on BSC\n{code}\n\n"
                 "🤖 @AegisLiqBot\n⚡️ Live liquidations: @AegisLiquidations\n𝕏 @AegisPerps\n🌐 underaegis.xyz")
        r = self.tg("editMessageCaption", {"chat_id": C.HQ_CHAT, "message_id": C.HQ_INTRO_MSG, "caption": intro, "parse_mode": "HTML",
                    "reply_markup": {"inline_keyboard": [row, [{"text": "🛡 Monitor a wallet", "url": "https://t.me/AegisLiqBot?start=hq"}],
                                     [{"text": "Website", "url": "https://underaegis.xyz/"}, {"text": "𝕏 @AegisPerps", "url": "https://x.com/AegisPerps"}]]}})
        if "not modified" in str(r.get("description", "")):
            r = {"ok": True}
        step("HQ intro updated", r)

        # HQ launch post, pinned with a notification. A second /setca (a typo fixed) edits it instead of posting again.
        post = (f"🛡 <b>$AEGIS is live on BSC</b>\n<i>Perps risk layer.</i>\n\n{code}\n\n"
                "<b>Alerts are free. Holders are shielded.</b>\n"
                "Aegis monitors Hyperliquid, Binance Futures and Aster positions and alerts at 🔵 15%, 🟠 8% and 🔴 4% from liquidation. "
                f"Holders of {HOLD.HOLD_PCT:g}% of $AEGIS get automated de-risking: at 🔴 Shield, Aegis "
                "places a reduce-only order sized to restore a safe margin buffer. Reduce-only, no withdrawal permissions.")
        kb = {"inline_keyboard": [row, [{"text": "🛡 Monitor a wallet", "url": "https://t.me/AegisLiqBot?start=hq"}]]}
        old = self.store.get("hq_launch_msg")
        if old:
            r = self.tg("editMessageCaption", {"chat_id": C.HQ_CHAT, "message_id": int(old), "caption": post, "parse_mode": "HTML", "reply_markup": kb})
            if "not modified" in str(r.get("description", "")):
                r = {"ok": True}
            step("HQ launch post corrected", r)
        else:
            img = os.path.join(ASSETS, "og.jpg")
            with open(img, "rb") as fh:
                r = self.tg("sendPhoto", {"chat_id": C.HQ_CHAT, "caption": post, "parse_mode": "HTML", "reply_markup": json.dumps(kb)}, files={"photo": fh})
            if r.get("ok"):
                mid = r["result"]["message_id"]
                with self.lock:
                    self.store.put("hq_launch_msg", mid)
                step("HQ launch post sent", r)
                step("HQ launch post pinned", self.tg("pinChatMessage", {"chat_id": C.HQ_CHAT, "message_id": mid, "disable_notification": False}))
            else:
                step("HQ launch post", r)

        # Breach pinned welcome: add the address and a Buy row
        uw = ("The Breach.\nLive feed of large Hyperliquid liquidations.\n"
              "Monitor your own positions with @AegisLiqBot: alerts at 15%, 8% and 4% from liquidation, Hyperliquid, Binance Futures and Aster.\n\n"
              f"<b>Alerts are free. Holders are shielded</b> through automated de-risking: hold {HOLD.HOLD_PCT:g}% of $AEGIS and at 🔴 Shield, Aegis "
              "places a reduce-only order sized to restore a safe margin buffer.\n\n"
              f"<b>$AEGIS</b> on BSC\n{code}")
        r = self.tg("editMessageText", {"chat_id": C.FEED_CHAT, "message_id": C.UW_PIN_MSG, "text": uw, "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                    "reply_markup": {"inline_keyboard": [row, [{"text": "🛡 Monitor a wallet", "url": "https://t.me/AegisLiqBot?start=underworld"}]]}})
        if "not modified" in str(r.get("description", "")):
            r = {"ok": True}
        step("Breach pin updated", r)
        self.setup_profile()
        done.append("✅ /ca added to the command menu")
        head = "🛡  <b>Launch posted</b>" if first else "🛡  <b>Address updated everywhere</b>"
        self.send(chat, f"{head}\n{code}\n\n" + "\n".join(done), {"inline_keyboard": [row]}, html=True)

    def autosave_cmd(self, chat, args, owner):
        sub = args[0].lower() if args else ""
        if owner and sub in ("kill", "unkill"):
            self.saver.killed = sub == "kill"
            return self.send(chat, "🛑 Auto-save stopped for everyone." if self.saver.killed else "Auto-save running again.")
        if not AS.available(chat):
            return self.send(chat, "🛡 <b>Automated de-risking is coming soon.</b>\nAt 🔴 Shield, Aegis "
                                   "places a reduce-only order sized to restore a safe margin buffer. You approve it once from your own "
                                   "wallet. Reduce-only, no withdrawal permissions.", BACK_KB, html=True)
        ws = self.store.watches(chat)
        if not ws:
            return self.send(chat, "Guard a wallet first: /watch 0xYourAddress", BACK_KB)
        key = (args[1] if sub in ("on", "off", "max", "link", "forget") and len(args) > 1 else
               (args[0] if sub not in ("on", "off", "max", "link", "forget") and args else "")).lower()
        hl = [w for w in ws if not BN.is_binance(w["address"])]          # auto-save acts on Hyperliquid and Aster
        pick = [w for w in ws if key and (w["address"] == key or w["label"].lower() == key)] or ([] if key else hl if len(hl) == 1 else [])
        if len(pick) != 1:
            if not hl:
                return self.send(chat, "Auto-save works on Hyperliquid and Aster. Guard one with /watch 0xYourAddress or /aster", BACK_KB)
            kb = [[_b(f"🛡  {short(w['address'], w['label'])}", f"as:{w['label'] or w['address']}"[:64])] for w in hl[:8]]
            return self.send(chat, "🛡 <b>Auto-save</b> · which wallet?", {"inline_keyboard": kb + [[_b("◂  Menu", "menu")]]}, html=True)
        w = pick[0]
        if BN.is_binance(w["address"]):
            return self.send(chat, "Auto-save works on Hyperliquid and Aster. Binance stays alerts-only, on purpose.", BACK_KB)
        if AST.is_aster(w["address"]):
            return self.aster_autosave(chat, w, sub, args, owner)
        addr, name = w["address"], short(w["address"], w["label"])
        if AS.ENABLED == "holders" and not owner and sub not in ("off", "forget"):
            ca = self.ca()
            if not ca:
                return self.send(chat, "🛡 <b>Auto-save opens to $AEGIS holders at launch.</b>\nAlerts stay free for everyone. "
                                       "Follow @AegisHQ for the launch.", BACK_KB, html=True)
            held = HOLD.held_pct(addr, ca)
            if not HOLD.is_holder(addr, ca):
                have = "" if held is None else f"\nThis wallet holds {held:.3f}% right now."
                return self.send(chat, f"🛡 <b>Auto-save is for $AEGIS holders.</b>\n"
                                       f"Hold at least {HOLD.HOLD_PCT:g}% of the supply in <code>{_html.escape(short(addr))}</code> on BSC "
                                       f"(the same address as your Hyperliquid wallet), then send /autosave again.{have}\n\n"
                                       f"Alerts stay free either way.", {"inline_keyboard": [self.ca_row(ca), [_b("◂  Menu", "menu")]]}, html=True)
        rule, ag = self.saver.rule(addr), self.saver.agent(addr)
        linked = bool(ag and ag["approved"])
        if sub == "target" and args[1:]:
            t = args[-1].lower().rstrip("%")
            if t in ("default", "brace", "auto"):
                self.saver.set(addr, target_pct=None)
                return self.send(chat, "Saves will land past Brace with a buffer (Brace × 1.25). Your max % still wins.")
            try:
                v = float(t)
                assert 2 <= v <= 50
            except Exception:
                return self.send(chat, "Use /autosave target 12 (% from liquidation, 2 to 50), or /autosave target default.")
            self.saver.set(addr, target_pct=v)
            return self.send(chat, f"Saves will aim to land {v:g}% from liquidation. Your max % per save still wins.")
        if sub == "max" and args[1:]:
            try:
                v = float(args[-1].rstrip("%"))
                assert 5 <= v <= 100
            except Exception:
                return self.send(chat, "Use /autosave max 50 (between 5 and 100).")
            self.saver.set(addr, max_pct=v)
            return self.send(chat, f"Auto-save will close at most {v:g}% of a position at a time.")
        if sub in ("on", "off") and linked:
            self.saver.set(addr, on_=1 if sub == "on" else 0)
            return self.send(chat, f"Auto-save {'on' if sub == 'on' else 'off'} for {name}.")
        if sub == "forget":
            self.saver.forget(addr)
            return self.send(chat, f"Done. Aegis deleted its key for {name}. To be thorough, remove the "
                                   f"\"aegis\" API wallet in Hyperliquid too (More › API).")
        if linked and sub != "link":
            on = rule and rule["on_"]
            return self.send(chat, f"🛡 <b>Auto-save · {_html.escape(name)}</b>\n"
                                   f"{'🟢 On' if on else '⚪ Off'} · at 🔴 Shield, lands {('%g%%' % rule['target_pct']) if rule['target_pct'] else 'past Brace'} · closes up to {rule['max_pct']:g}% · "
                                   f"max {rule['per_day']} a day\n\n"
                                   f"/autosave {'off' if on else 'on'} · /autosave max 50 · /autosave target 12 · /autosave forget",
                             BACK_KB, html=True)
        link = self.saver.start_link(chat, addr)
        kb = {"inline_keyboard": [[{"text": "🔑  Approve in your wallet", "url": link}], [_b("◂  Menu", "menu")]]}
        return self.send(chat, f"🛡 <b>Auto-save for {_html.escape(name)}</b>\n\n"
                               "When a position hits 🔴 Shield, Aegis closes just enough of it to pull you back.\n\n"
                               "<blockquote>You approve a Aegis API wallet from your own wallet. API wallets can only "
                               "trade, never withdraw, and Aegis only ever sends reduce-only orders.</blockquote>\n"
                               "The link works for 30 minutes.", kb, html=True)

    def aster_autosave(self, chat, w, sub, args, owner):
        i, name = w["address"], short(w["address"], w["label"])
        if AST.SAVE == "off" or (AST.SAVE == "owner" and not owner):
            return self.send(chat, "🛡 <b>Auto-save on Aster is coming soon.</b>\nYour Aster alerts are live now. On Hyperliquid, "
                                   "holders already get auto-save.", BACK_KB, html=True)
        login = _ASK.get(i)
        if not login:
            return self.send(chat, "Link this Aster account again first: /aster", BACK_KB)
        if sub == "forget":
            agent = _ATR.forget(i)
            self.saver.set(i, on_=0)
            return self.send(chat, "Done. Aegis deleted its auto-save wallet for this Aster account." +
                             (f"\nAlso delete it on Aster (API Management › Pro API):\n<code>{agent}</code>" if agent else ""),
                             BACK_KB, html=True)
        if AS.ENABLED == "holders" and not owner and sub != "off":
            ca = self.ca()
            hold = self.hold_addr(i)
            if not hold:
                return self.send(chat, "🛡 <b>Auto-save is for $AEGIS holders</b>, checked on the wallet you log in to Aster "
                                       "with. Solana logins can't hold $AEGIS on BSC, so link an EVM (0x) Aster login for auto-save.",
                                 BACK_KB, html=True)
            if not ca or not HOLD.is_holder(hold, ca):
                held = HOLD.held_pct(hold, ca) if ca else None
                have = "" if held is None else f"\nThis wallet holds {held:.3f}% right now."
                return self.send(chat, f"🛡 <b>Auto-save is for $AEGIS holders.</b>\nHold at least {HOLD.HOLD_PCT:g}% of the "
                                       f"supply in <code>{_html.escape(short(hold))}</code> on BSC (your Aster login), then send "
                                       f"/autosave again.{have}\n\nAlerts stay free either way.",
                                 {"inline_keyboard": ([self.ca_row(ca)] if ca else []) + [[_b("◂  Menu", "menu")]]}, html=True)
        rule, linked = self.saver.rule(i), bool(_ATR.key(i))
        if sub == "target" and args[1:]:
            t = args[-1].lower().rstrip("%")
            if t in ("default", "brace", "auto"):
                self.saver.set(i, target_pct=None)
                return self.send(chat, "Saves will land past Brace with a buffer (Brace × 1.25). Your max % still wins.")
            try:
                v = float(t)
                assert 2 <= v <= 50
            except Exception:
                return self.send(chat, "Use /autosave target 12 (% from liquidation, 2 to 50), or /autosave target default.")
            self.saver.set(i, target_pct=v)
            return self.send(chat, f"Saves will aim to land {v:g}% from liquidation. Your max % per save still wins.")
        if sub == "max" and args[1:]:
            try:
                v = float(args[-1].rstrip("%"))
                assert 5 <= v <= 100
            except Exception:
                return self.send(chat, "Use /autosave max 50 (between 5 and 100).")
            self.saver.set(i, max_pct=v)
            return self.send(chat, f"Auto-save will close at most {v:g}% of a position at a time.")
        if sub in ("on", "off") and linked:
            self.saver.set(i, on_=1 if sub == "on" else 0)
            return self.send(chat, f"Auto-save {'on' if sub == 'on' else 'off'} for {name} on Aster.")
        if linked and rule:
            on = rule["on_"]
            return self.send(chat, f"🛡 <b>Auto-save · {_html.escape(name)} · Aster</b>\n"
                                   f"{'🟢 On' if on else '⚪ Off'} · at 🔴 Shield, lands {('%g%%' % rule['target_pct']) if rule['target_pct'] else 'past Brace'} · closes up to {rule['max_pct']:g}% · "
                                   f"max {rule['per_day']} a day\n\n"
                                   f"/autosave {'off' if on else 'on'} · /autosave max 50 · /autosave target 12 · /autosave forget", BACK_KB, html=True)
        agent = _ATR.pending(i, chat)
        return self.send(chat, f"🛡 <b>Auto-save for {_html.escape(name)} on Aster</b>\n\n"
                               "When a position hits 🔴 Shield, Aegis closes just enough of it to pull you back.\n\n"
                               "1. Aster › API Management › <b>Pro API</b> › <b>Authorise New API Wallet</b>\n"
                               "2. Name it Aegis Save and paste this address:\n"
                               f"<code>{agent}</code>\n"
                               "3. Tick <b>Read</b> and <b>Perps trading</b>. Leave Spot and Withdrawal off. Days: MAX.\n"
                               "4. Authorise, then tap Check.\n\n"
                               "<blockquote>This is a separate wallet from your alerts one. Aegis refuses it if it can withdraw "
                               "or trade spot, and only ever sends reduce-only orders that shrink a position you already have.</blockquote>",
                         {"inline_keyboard": [[_b("✅  Check", "ac:" + i, "success")], [_b("◂  Menu", "menu")]]}, html=True)

    def aster_autosave_check(self, chat, i):
        login = _ASK.get(i)
        try:
            if not login:
                raise AST.AsterError("Link this Aster account again first: /aster")
            _ATR.approve(i, login[0])
        except AST.AsterError as e:
            print("aster autosave refused:", str(e)[:90], flush=True)
            return self.send(chat, f"⚠️ {e}", {"inline_keyboard": [[_b("✅  Check again", "ac:" + i, "success")], [_b("◂  Menu", "menu")]]})
        except Exception:
            traceback.print_exc()
            return self.send(chat, "Couldn't reach Aster just now. Tap Check again in a minute.",
                             {"inline_keyboard": [[_b("✅  Check again", "ac:" + i, "success")]]})
        self.saver.db.execute("insert into autosave (address, chat_id, on_) values (?,?,1) "
                              "on conflict(address) do update set on_=1, chat_id=excluded.chat_id", (i, str(chat)))
        self.saver.db.commit()
        print("aster autosave on", i, flush=True)
        rule = self.saver.rule(i)
        return self.send(chat, f"🛡 <b>Auto-save is on for Aster.</b>\nAt 🔴 Shield, Aegis closes up to {rule['max_pct']:g}% of the "
                               f"position to pull you back. Max {rule['per_day']} a day.\n\n/autosave max 50 · /autosave off",
                         BACK_KB, html=True)

    # ---------------------------------------------------------------- Binance futures (read-only keys)
    def binance_cmd(self, chat, args):
        if not BN.available(chat, C.OWNER_CHAT_ID):
            return self.send(chat, "🟨 <b>Binance Futures is coming soon.</b>", BACK_KB, html=True)
        sub = args[0].lower() if args else ""
        mine = _BNK.for_chat(chat)
        if sub == "forget":
            for i in mine:
                _BNK.forget(i)
                self.store.remove_watch(chat, i)
            return self.send(chat, "Done. Aegis deleted your Binance key" + ("s" if len(mine) > 1 else "") +
                             ". Delete it in Binance too (Account › API Management).", BACK_KB)
        with self.lock:
            self.store.put(f"await:{chat}", "binance")
            self.store.commit()
        return self.send(chat, "🟨 <b>Guard your Binance Futures</b>\n\n"
                               "1. Binance › Account › <b>API Management</b> › Create API › System generated\n"
                               "2. Tick <b>only</b> “Enable Reading”. Nothing else.\n"
                               "3. Send me the <b>API key</b> and <b>secret</b> in one message, with a space between.\n\n"
                               "<blockquote>Read-only keys can't trade, withdraw or move anything. Aegis refuses any key "
                               "that can. I delete your message the moment I've read it and store the key encrypted.</blockquote>\n"
                               "USDⓈ-M futures only for now. /binance forget removes it.", BACK_KB, html=True)

    def binance_link(self, chat, parts, msg_id):
        if msg_id:   # get the secret out of the chat history straight away
            try:
                self.tg("deleteMessage", {"chat_id": chat, "message_id": msg_id})
            except Exception:
                pass
        toks = [t for t in parts if len(t) >= 32]
        if len(toks) != 2:
            return self.send(chat, "I need the API key and the secret in one message, with a space between. "
                                   "Send them again, or /menu to stop.", BACK_KB)
        key, secret = toks
        try:
            BN.check_key(key, secret)
        except BN.BinanceError as e:
            return self.send(chat, f"⚠️ {e}", BACK_KB)
        except Exception:
            traceback.print_exc()
            return self.send(chat, "Couldn't reach Binance just now. Try again in a minute.", BACK_KB)
        with self.lock:
            if len(self.store.watches(chat)) >= 10:
                self.store.put(f"await:{chat}", "")
                return self.send(chat, "You can guard up to 10 wallets. Remove one first.", BACK_KB)
            i = _BNK.add(chat, key, secret)
        self.watch(chat, i, "Binance")

    # ---------------------------------------------------------------- Aster perps (read-only keys)
    def aster_cmd(self, chat, args):
        if not AST.available(chat, C.OWNER_CHAT_ID):
            return self.send(chat, "🛡 <b>Aster is coming soon.</b>\nAlerts for Aster perps are on the way.", BACK_KB, html=True)
        sub = args[0].lower() if args else ""
        if sub == "raw" and C.OWNER_CHAT_ID and str(chat) == str(C.OWNER_CHAT_ID):
            for i in _ASK.for_chat(chat):
                k = _ASK.get(i)
                if k:
                    try:
                        r = AST.raw(*k)
                        parts = [("positionRisk", r.pop("positionRisk", None))] + list(r.items())
                    except Exception as e:
                        parts = [("error", repr(e))]
                    for name, part in parts:
                        txt = name + "\n" + json.dumps(part, separators=(",", ":"))[:3800]
                        self.send(chat, f"<pre>{html.escape(txt)}</pre>", html=True, fancy=False)
            return
        if sub == "forget":
            mine = _ASK.for_chat(chat)
            gone = [_ASK.agent_of(i) for i in mine]
            for i in mine:
                _ASK.forget(i)
                self.store.remove_watch(chat, i)
            tail = ("\n\nAlso delete it on Aster (API Management › Pro API):\n" +
                    "\n".join(f"<code>{g}</code>" for g in gone if g)) if gone else ""
            return self.send(chat, "Done. Aegis has deleted its Aster API wallet." + tail, BACK_KB, html=True)
        with self.lock:
            _, agent = _ASK.pending(chat)
            self.store.put(f"await:{chat}", "aster")
            self.store.commit()
        return self.send(chat, "🛡 <b>Guard your Aster perps</b>\n\n"
                               "1. Aster › API Management › <b>Pro API</b> › <b>Authorise New API Wallet</b>\n"
                               "2. Name it Aegis and paste this address:\n"
                               f"<code>{agent}</code>\n"
                               "3. Tick <b>Read</b> only, set Days Valid to MAX, Authorise.\n"
                               "4. Send me the wallet address you log in to Aster with (0x… or Solana).\n\n"
                               "<blockquote>Aegis made this API wallet and keeps its key. You never send a private key. "
                               "Read only means it can see your positions and nothing else. Aegis checks this and "
                               "refuses it if it can trade or withdraw.</blockquote>\n"
                               "/aster forget removes it.", BACK_KB, html=True)

    def aster_link(self, chat, parts, msg_id):
        user = next((t for t in parts if AST.is_login(t)), "")
        tok = parts[0] if parts else ""
        if not user and (len(tok) > 60 or (tok.lower().startswith("0x") and len(tok) > 42)):   # a private key: delete, never use
            try:
                self.tg("deleteMessage", {"chat_id": chat, "message_id": msg_id})
            except Exception:
                pass
            return self.send(chat, "⚠️ That looked like a private key, so I deleted it and didn't keep it. "
                                   "Never send a private key. I only need the wallet address you log in to Aster with.",
                             BACK_KB)
        try:
            with self.lock:
                if len(self.store.watches(chat)) >= 10:
                    self.store.put(f"await:{chat}", "")
                    return self.send(chat, "You can guard up to 10 wallets. Remove one first.", BACK_KB)
            i = _ASK.link(chat, user)
            print("aster linked", i, flush=True)
        except AST.AsterError as e:
            print("aster link refused:", str(e)[:90], flush=True)
            return self.send(chat, f"⚠️ {e}", BACK_KB)
        except Exception:
            traceback.print_exc()
            return self.send(chat, "Couldn't reach Aster just now. Try again in a minute.", BACK_KB)
        self.watch(chat, i, f"{user[:6]}…{user[-4:]}")

    def on_button(self, cq):
        chat = (cq.get("message") or {}).get("chat", {}).get("id")
        data = cq.get("data", "")
        note = ""
        msg_id = (cq.get("message") or {}).get("message_id")
        if chat is not None:
            if data in ("menu", "guard", "how", "help", "levels", "wallets"):
                self.screen(chat, data)
            elif data == "binance":
                self.binance_cmd(chat, [])
            elif data == "aster":
                self.aster_cmd(chat, [])
            elif data.startswith("ac:"):
                self.answer(cq, "Checking with Aster…")
                return self.aster_autosave_check(chat, data[3:])
            elif data.startswith("as:"):
                self.autosave_cmd(chat, [data[3:]], bool(C.OWNER_CHAT_ID) and str(chat) == str(C.OWNER_CHAT_ID))
            elif data == "status" or data.startswith("st:"):
                with self.lock:
                    ws = self.store.watches(chat)
                if data.startswith("st:"):
                    ws = [w for w in ws if w["address"] == data[3:]]
                if not ws:
                    self.screen(chat, "guard")
                else:
                    # answer the tap now, then fetch and draw the cards off the update loop: a card takes a few
                    # seconds, and until the tap is answered the button just spins and every other update waits
                    self.answer(cq, "Checking your positions…")
                    threading.Thread(target=lambda: self.status_all(chat, ws), daemon=True).start()
                    return
            elif data.startswith("rm:"):
                with self.lock:
                    self.store.remove_watch(chat, data[3:])
                note = "Removed."
                text, kb = self.wallets_view(chat)
                tries = emoji.variants(text or "Nothing on guard now.", kb or MAIN_KB)
                for v in tries:
                    try:
                        r = _S.post(self.api + "/editMessageText", json={"chat_id": chat, "message_id": msg_id, "parse_mode": "HTML",
                                    "text": v[0], "reply_markup": v[1]}, timeout=15)
                        if r.ok and r.json().get("ok"):
                            emoji.settle(tries[0], v)
                            break
                    except Exception:
                        pass
            elif data.startswith("lv:"):
                lv = tuple(float(x) for x in data[3:].split(","))
                with self.lock:
                    self.store.set_levels(chat, *lv)
                    self.store.put(f"levels:{chat}", data[3:])
                note = f"Alerts at {lv[0]:g}% · {lv[1]:g}% · {lv[2]:g}%"
                if not self.edit_photo(chat, msg_id, self.levels_img(lv), self.levels_caption(lv), self.levels_kb(lv)):
                    self.screen(chat, "levels")
            elif data == "mute":
                with self.lock:
                    self.store.put(f"mute:{chat}", time.time() + 3600)
                note = "Muted for 1 hour. Shield alerts still come through."
        self.answer(cq, note)

    def answer(self, cq, note=""):
        try:
            _S.post(self.api + "/answerCallbackQuery", json={"callback_query_id": cq["id"], "text": note}, timeout=10)
        except Exception:
            pass

    def setup_profile(self):
        """Commands menu and the text people see before they press Start."""
        try:
            _S.post(self.api + "/setMyCommands", json={"commands": [
                {"command": "menu", "description": "Open the Aegis menu"},
                {"command": "watch", "description": "Guard a wallet: /watch 0x… name"},
                {"command": "status", "description": "Your positions and distance to liquidation"},
                {"command": "list", "description": "Wallets I'm guarding"},
                {"command": "levels", "description": "Alert levels: presets, or /levels 15 8 4"},
                {"command": "test", "description": "Wick test a trade: /test ETH long 20x"},
                {"command": "binance", "description": "Guard Binance Futures with a read-only key"},
                {"command": "aster", "description": "Guard Aster perps with a read-only API wallet"},
                {"command": "ca", "description": "$AEGIS contract address"},
                {"command": "unwatch", "description": "Stop guarding a wallet"},
                {"command": "help", "description": "How Aegis works"}]}, timeout=15)
            _S.post(self.api + "/setMyShortDescription", json={"short_description": "Perps risk layer. Free liquidation alerts. Holders get automated de-risking. underaegis.xyz"}, timeout=15)
            r = _S.post(self.api + "/setMyDescription", json={"description": DESCRIPTION}, timeout=15)
            if not r.json().get("ok"):
                print("[bot] setMyDescription refused:", r.text[:200])
        except Exception:
            traceback.print_exc()

    # ---------------------------------------------------------------- loops
    def deliver(self, msgs):
        for chat, text, card in msgs:
            # mute silences growl and bark for an hour; a bite always comes through
            if self.muted(chat) and not (card and card["pos"]["level"] == "critical"):
                continue
            if card:
                p = card["pos"]
                self.send_card(chat, cards.alert_card(p, card["wallet"], uk_time()), text, ALERT_KB,
                               cards.tag_for(p["level"], p["dist_pct"]))
            else:
                self.send(chat, text)

    # ---------------------------------------------------------------- live liquidation feed
    def proof(self, addr, pos, msg):
        """A real save, posted anonymously to the live feed, plus a ready-to-post X draft for the owner.
        No address, no exact size: coin, side, leverage, a rounded size and how far liquidation moved."""
        if not msg.startswith("🛡 <b>De-risked"):
            return
        try:
            m = re.search(r"Liquidation is now ([\d.]+)% away", msg)
            was, now = pos.get("dist_pct"), (float(m.group(1)) if m else None)
            venue = "Aster" if AST.is_aster(addr) else "Hyperliquid"
            size = tgformat.usd_short(pos.get("value") or 0)
            lev = f" {pos['lev']:g}x" if pos.get("lev") else ""
            moved = (f"{was:.1f}% → {now:.1f}% from liquidation" if was is not None and now is not None
                     else f"{was:.1f}% from liquidation, de-risked" if was is not None else "de-risked at Shield")
            line = f"{pos['coin']} {pos['side']}{lev} · {size} · {venue}"
            public = C.FEED_CHAT and (pos.get("value") or 0) >= float(os.environ.get("CERB_PROOF_MIN", "500") or 500)
            cap = (f"🛡 <b>Aegis saved a position</b>\n{line}\n🔴 {moved}\n\n"
                   "<i>Holders are shielded: at Shield, Aegis places a reduce-only order sized to restore a safe margin buffer.</i>")
            draft = (f"Aegis just saved a {pos['coin']} {pos['side']}{lev} ({size}) on {venue}.\n\n{moved}.\n\n"
                     "Alerts are free. Holders are shielded.\n@AegisLiqBot")
            chat = (self.saver.rule(addr) or {}).get("chat_id")
            lv = self.levels_of(chat) if chat else None
            levels = (lv["warn"], lv["danger"], lv["critical"]) if isinstance(lv, dict) else tuple(lv) if lv else (15, 8, 4)
        except Exception:
            traceback.print_exc()
            return

        def post():
            path = None
            try:
                path = os.path.join(tempfile.gettempdir(), f"save-{int(time.time() * 1000)}.jpg")
                cm = re.search(r"closed (\d+)%", msg)
                cards.render_save(cards.save_doc(pos["coin"], pos["side"], pos.get("lev"), size, venue, was, now, levels,
                                                 cut_pct=int(cm.group(1)) if cm else None,
                                                 when=time.strftime("%H:%M UTC", time.gmtime())), path)
            except Exception:
                traceback.print_exc()
                path = None
            if public:
                if not (path and self._send_file("sendPhoto", "photo", C.FEED_CHAT, path, cap, self.feed_kb(), html=True, fancy=False)):
                    self.send(C.FEED_CHAT, cap, self.feed_kb(), html=True)
            if C.OWNER_CHAT_ID:
                head = f"📣 <b>Proof post ready for X</b>\n<pre>{html.escape(draft)}</pre>"
                if not (path and self._send_file("sendPhoto", "photo", C.OWNER_CHAT_ID, path, head, None, html=True, fancy=False)):
                    self.send(C.OWNER_CHAT_ID, head, html=True, fancy=False)
        threading.Thread(target=post, daemon=True).start()

    def on_liq(self, ev):
        with self.post_lock:
            self.quiet_pool = [e for e in getattr(self, "quiet_pool", []) if e["t"] >= ev["t"] - C.FEED_QUIET_SEC * 1000] + [ev]
            if ev["usd"] >= C.FEED_POST_MIN_USD * (0.6 if self.feed.storm() else 1):
                self.post_queue.append(ev)

    def on_storm(self, why):
        print("storm mode on:", why, flush=True)
        if C.FEED_CHAT:
            self.send(C.FEED_CHAT, f"⛈  <b>Storm mode on</b> · {html.escape(why)}\nAegis is checking every {C.STORM_POLL_SEC:g}s "
                                   f"and warning earlier.", self.feed_kb(), html=True, fancy=False)

    def feed_kb(self):
        u = self.username or "AegisLiqBot"
        return {"inline_keyboard": [[{"text": "🛡  Guard your wallet", "url": f"https://t.me/{u}?start=feed"}]]}

    def poster_loop(self):
        while True:
            time.sleep(C.FEED_POST_GAP_SEC)
            if not C.FEED_CHAT:
                continue
            with self.post_lock:
                cut = time.time() * 1000 - 5 * 60 * 1000
                self.post_queue = [e for e in self.post_queue if e["t"] >= cut]
                last = getattr(self, "last_post", 0)
                if not last:   # survives restarts, so a deploy doesn't reset the quiet timer
                    with self.lock:
                        last = float(self.store.get("feed_last_post", 0) or 0) or (time.time() - C.FEED_QUIET_SEC)
                self.last_post = last
                self.feed.quiet = time.time() - last >= C.FEED_QUIET_SEC / 2
                pool = [e for e in getattr(self, "quiet_pool", []) if e["t"] >= last * 1000 and e["usd"] >= C.FEED_QUIET_POST_MIN_USD]
                if self.post_queue:
                    ev = max(self.post_queue, key=lambda e: e["usd"])
                    self.post_queue.remove(ev)
                elif pool and time.time() - last >= C.FEED_QUIET_SEC:
                    # quiet market: nothing big enough for a while, so post the biggest of the window
                    ev = max(pool, key=lambda e: e["usd"])
                    self.quiet_pool = []
                else:
                    continue
                self.last_post = time.time()
                with self.lock:
                    self.store.put("feed_last_post", self.last_post)
                    self.store.commit()
            try:
                st = self.feed.snapshot()
                cap = tgformat.liq_caption(ev, st)
                with tempfile.TemporaryDirectory() as d:
                    path = os.path.join(d, "liq.png")
                    try:
                        cards.render_staged(cards.liq_card(ev, st, uk_time()), path, *cards.liq_tag(ev), scale=1.5)
                        ok = self._send_file("sendPhoto", "photo", C.FEED_CHAT, path, cap, self.feed_kb(), html=True, fancy=False)
                    except Exception:
                        traceback.print_exc()
                        ok = False
                print("feed post", ev["coin"], ev["side"], round(ev["usd"]), "card" if ok else "card failed, sending text", flush=True)
                if not ok:
                    self.send(C.FEED_CHAT, cap, self.feed_kb(), html=True, fancy=False)
            except Exception:
                traceback.print_exc()

    def monitor_loop(self):
        """Each wallet on its own schedule (5 s near liquidation, up to 2 min when flat), fetched in parallel
        outside the lock, within a fixed budget of Hyperliquid calls. Backs off if Hyperliquid says slow down."""
        from concurrent.futures import ThreadPoolExecutor
        from . import monitor as M
        pool = ThreadPoolExecutor(C.FETCH_THREADS)
        pause_until = 0.0
        while True:
            t0 = time.time()
            storm = self.feed.storm()
            try:
                if t0 >= pause_until:
                    budget = max(1, int(C.MONITOR_FETCH_PER_MIN * C.TICK_SEC / 60))
                    with self.lock:
                        addrs = M.due(self.store, t0, budget, mids=dict(self.feed.mids), storm=storm)
                    states, limited = {}, False

                    def get(a):
                        try:
                            return a, fetch_state(a), None
                        except Exception as e:
                            return a, None, e
                    for a, st, err in pool.map(get, addrs):
                        if st is not None:
                            states[a] = st
                        elif err is not None and "429" in str(err):
                            limited = True
                    if limited:
                        pause_until = time.time() + 15
                        print("monitor: Hyperliquid rate limit, pausing 15 s", flush=True)

                    def cached(a):
                        if a not in states:
                            raise RuntimeError("not fetched")
                        return states[a]
                    if states:
                        with self.lock:
                            msgs, crit = check(self.store, cached, factor=C.STORM_FACTOR if storm else 1.0, mkt=MKT,
                                               only=set(states))
                        self.deliver(msgs)
                        for addr, pos in crit:
                            wd = float(states[addr].get("withdrawable") or 0)
                            with self.lock:
                                note = self.protector.maybe_act(addr, pos, wd)
                            if note and C.OWNER_CHAT_ID:
                                self.send(C.OWNER_CHAT_ID, note)
                            try:
                                if not self.holder_ok(addr):
                                    continue
                                if AST.is_aster(addr):
                                    saved = AST.maybe_save(self.saver, _ATR, _ASK, addr, pos)
                                else:
                                    with self.lock:
                                        saved = self.saver.maybe_save(addr, pos)
                                if saved:
                                    self.send(saved[0], saved[1], html=True)
                                    self.proof(addr, pos, saved[1])
                            except Exception:
                                traceback.print_exc()
            except Exception:
                traceback.print_exc()
            time.sleep(max(0.2, C.TICK_SEC - (time.time() - t0)))

    def run(self):
        if not C.TELEGRAM_BOT_TOKEN:
            sys.exit("Set TELEGRAM_BOT_TOKEN first (create a bot with @BotFather).")
        self.setup_profile()
        try:
            self.username = (self.tg("getMe", {}).get("result") or {}).get("username", "")
        except Exception:
            pass
        threading.Thread(target=self.feed.run, daemon=True).start()
        threading.Thread(target=self.poster_loop, daemon=True).start()
        threading.Thread(target=self.monitor_loop, daemon=True).start()
        if self.username and self.store.get("tg_bot") != self.username:
            # a different bot token than last run: its update ids start fresh, and its emoji pack is its own
            self.store.put("tg_offset", 0)
            self.store.put("tg_bot", self.username)
            self.store.commit()
            if emoji.saved_pack() and emoji.saved_pack() != emoji.pack_name(self.username):
                emoji.reset()
        if C.OWNER_CHAT_ID and not emoji.ids():  # first start with an owner set: make the animated emoji pack
            threading.Thread(target=self.build_emoji, daemon=True).start()
        elif C.OWNER_CHAT_ID and self.store.get("emoji_art") != emoji.art_hash():  # artwork changed: swap the icons in place
            threading.Thread(target=self.build_emoji, kwargs={"force": True}, daemon=True).start()
        if os.environ.get("PORT"):  # hosted as a web service: answer health checks
            threading.Thread(target=_health_server, args=(int(os.environ["PORT"]), self), daemon=True).start()
        offset = int(self.store.get("tg_offset", 0) or 0)
        print("Aegis running on", C.NETWORK, flush=True)
        if C.FEED_CHAT:
            try:
                fc = _S.get(self.api + "/getChat", params={"chat_id": C.FEED_CHAT}, timeout=15).json()
                print("feed chat:", repr(C.FEED_CHAT), "->", (fc.get("result") or {}).get("title") or fc.get("description"), flush=True)
            except Exception as e:
                print("feed chat check failed", repr(e)[:120], flush=True)
        else:
            print("feed chat: not set (CERB_FEED_CHAT)", flush=True)
        threading.Thread(target=lambda: print("poster alive", flush=True), daemon=True).start()
        if BN.ENABLED != "off":
            threading.Thread(target=lambda: print("binance reachable:", BN.ping(), flush=True), daemon=True).start()
        if AST.ENABLED != "off":
            threading.Thread(target=lambda: print("aster reachable:", AST.ping(), flush=True), daemon=True).start()
        while True:
            try:
                r = _S.get(self.api + "/getUpdates", params={"timeout": 25, "offset": offset}, timeout=35).json()
                for u in r.get("result", []):
                    offset = u["update_id"] + 1
                    m = u.get("message") or {}
                    if m.get("text"):
                        self.handle(m["chat"]["id"], m["text"], m.get("message_id"))
                    cq = u.get("callback_query")
                    if cq:
                        self.on_button(cq)
                self.store.put("tg_offset", offset)
            except Exception:
                traceback.print_exc()
                time.sleep(3)


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "status":
        addr = sys.argv[2]
        w = {"warn": C.WARN_PCT, "danger": C.DANGER_PCT, "critical": C.CRITICAL_PCT, "label": ""}
        print(status_text(fetch_state(addr), w, addr.lower()))
    elif len(sys.argv) >= 2 and sys.argv[1] == "bot":
        Bot().run()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
