"""$CERBERUS: liquidation guard for Hyperliquid and Binance Futures, in Telegram.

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
from .store import Store

ASSETS = os.path.join(os.path.dirname(__file__), "assets")
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
_S = requests.Session()


def info(payload):
    return _S.post(C.API_URL + "/info", json=payload, timeout=15).json()


MKT = edge.Market(info)


_BNK = None   # Binance key store, set up with the bot


def fetch_state(address):
    if BN.is_binance(address):
        return _BNK.fetch_state(address)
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


HELP = """🛡  <b>C E R B E R U S</b>
<i>Don't wake up liquidated.</i>
Hyperliquid &amp; Binance Futures

<blockquote>🟡  <b>GROWL</b>   ·  {0:g}% from liquidation
🟠  <b>BARK</b>     ·  {1:g}%
🔴  <b>BITE</b>      ·  {2:g}%  ·  ignores mute</blockquote>

<b>▸ Start</b>
Hyperliquid  /watch <code>0xYourAddress name</code>
Binance  /binance  <i>(read-only API key)</i>
<i>Alerts are read-only and free.</i>

<b>▸ Holders get saved</b>
Hold {3:g}% of $CERBERUS and at 🔴 Bite Cerberus closes just enough of your Hyperliquid position to pull you back. /autosave
<i>Reduce-only. It can never withdraw.</i>

<b>▸ Commands</b>
<pre>/status          positions now
/list            wallets on guard
/levels 15 8 4   set your alerts
/test ETH long 20x  wick test
/unwatch name    stop guarding
/autosave        holders: auto-save
/binance forget  delete your Binance key</pre>

<b>▸ Links</b>
<a href="https://app-cerber.us">Website</a>  ·  <a href="https://x.com/cerberuShield">X</a>  ·  <a href="https://t.me/CerberusERC20">Chat</a>  ·  <a href="https://t.me/CerberusUnderworld">Live liqs</a>

<code>checks every 20s · a warning, not insurance</code>"""


DESCRIPTION = ("🐕 Don't wake up liquidated.\n\nCerberus guards your Hyperliquid and Binance Futures positions.\n\n"
               "Hyperliquid: /watch your wallet address. No keys.\n"
               "Binance: /binance with a read-only API key.\n\n"
               "🟡 Growl at 15% from liquidation\n🟠 Bark at 8%\n🔴 Bite at 4%\n\n"
               "Alerts are free. Holders get saved: hold 0.1% of $CERBERUS and at Bite it closes just enough of your Hyperliquid position to pull you back.\n\n"
               "🌐 app-cerber.us\n𝕏 x.com/cerberuShield\n💬 @CerberusERC20\n⚡️ @CerberusUnderworld")
assert len(DESCRIPTION) <= 512, len(DESCRIPTION)  # Telegram refuses longer, silently keeping the old text

def _b(text, data, style=None):
    # style: "success" (green), "primary" (blue) or "danger" (red); none = Telegram's default grey
    b = {"text": text, "callback_data": data}
    if style:
        b["style"] = style
    return b


MAIN_KB = {"inline_keyboard": [
    [_b("🛡  Guard a wallet", "guard", "success")],
    [_b("📊  Status", "status", "primary"), _b("👛  Wallets", "wallets")],
    [_b("⚙️  Levels", "levels"), _b("❔  Help", "help")]]}
BACK_KB = {"inline_keyboard": [[_b("◂  Menu", "menu")]]}
GUARD_KB = {"inline_keyboard": [[_b("🟨  Binance", "binance")], [_b("◂  Menu", "menu")]]}
ALERT_KB = {"inline_keyboard": [[_b("📊  Status", "status", "primary"), _b("🔕  Mute 1h", "mute")], [_b("◂  Menu", "menu")]]}
PRESETS = [("Early", (20, 10, 5), "success"), ("Default", (15, 8, 4), "primary"), ("Late", (10, 5, 2.5), "danger")]

WELCOME = ("🛡  <b>C E R B E R U S</b>\n<i>Don't wake up liquidated.</i>\n\n"
           "Liquidation alerts for Hyperliquid and Binance Futures, free for everyone.\n"
           "🔴 <b>Hold $CERBERUS and it also saves you:</b> at Bite it closes just enough of your position to pull you back.\n\n"
           "Tap a button to start.")
MENU = "🛡  <b>C E R B E R U S</b>  ·  <i>menu</i>"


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
                    return self._send(200, b"cerberus ok", "text/plain")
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
                    bot.send(chat, "🟢 <b>Auto-save is on.</b> If a position hits 🔴 Bite, Cerberus will close just enough "
                                   "of it to pull you back. /autosave to change or stop.", html=True)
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
        return cards.render_cached(name, html_fn(), os.path.join(C.DATA_DIR, "img"))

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
                                   "👛  Paste your Hyperliquid address below\n<code>0xYourAddress name</code>\n\nOn Binance Futures? Tap Binance.", GUARD_KB)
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
        return cards.render_cached("levels2_" + "_".join(f"{x:g}" for x in lv), cards.levels_panel(*lv), os.path.join(C.DATA_DIR, "img"))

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
        lines = ["<b>👛  On guard</b>", ""]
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
        name = short(w["address"], w["label"])
        try:
            state = fetch_state(w["address"])
        except Exception:
            return self.send(chat, name + (": couldn't reach Binance just now." if BN.is_binance(w["address"]) else ": couldn't reach Hyperliquid just now."))
        a = assess(state, w["warn"], w["danger"], w["critical"], C.ACCT_WARN, C.ACCT_DANGER, C.ACCT_CRITICAL)
        if not a["positions"]:
            return self.send(chat, status_text(state, w, w["address"]), ALERT_KB)
        enrich(a, w, MKT)
        cap = tgformat.status_caption(a["account"], a["positions"], name)
        extra = [x for x in [market_line(a["account"])] + [edge.fix_text(p["fix"]) if p.get("fix") and "cut" in p["fix"] else ""
                                                          for p in a["positions"][:1]] if x]
        if extra:
            cap += "\n\n" + "\n".join(tgformat._e(x) for x in extra)
        self.send_card(chat, cards.status_card(a["account"], a["positions"], name, uk_time()),
                       cap, ALERT_KB,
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
                   f"{'🔴' if r['rate'] > 0.25 else '🟠' if r['rate'] > 0.05 else '🟡'} Liquidated in {r['rate'] * 100:.0f}% of 24h holds")
        safe = (f"Survives 95% of holds at <b>{r['safe_lev']}x</b> or less" if r["safe_lev"] >= 1
                else "Even 1x got caught in 5%+ of holds")
        txt = (f"🛡  <b>Wick test · {coin} {side} {lev:g}x</b>\n"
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
            bn_wait = self.store.get(f"await:{chat}") == "binance"
        if bn_wait and not cmd.startswith("/"):
            return self.binance_link(chat, parts, msg_id)
        if bn_wait:   # any command cancels waiting for a key
            with self.lock:
                self.store.put(f"await:{chat}", "")
        if cmd == "/binance":
            return self.binance_cmd(chat, args)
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
                _BNK.prune(chat, {w["address"] for w in self.store.watches(chat)})   # unwatched Binance -> key deleted
                return self.send(chat, "Stopped watching it." if n else "I wasn't watching that.")
            if cmd == "/status":
                ws = self.store.watches(chat)
                if args:
                    k = args[0].lower()
                    ws = [w for w in ws if w["address"] == k or w["label"].lower() == k]
                if not ws:
                    return self.send(chat, "Not watching that. /watch 0xYourAddress")
                for w in ws[:5]:
                    self.send_status(chat, w)
                return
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
        """In holders mode, auto-save only acts for wallets holding enough $CERBERUS. Tells the owner of the wallet once a day
        when a save was skipped because they don't hold, so it never silently does nothing."""
        if AS.ENABLED != "holders":
            return True
        rule = self.saver.rule(addr)
        if not rule or not rule["on_"]:
            return True                                    # nothing would happen anyway
        if C.OWNER_CHAT_ID and str(rule["chat_id"]) == str(C.OWNER_CHAT_ID):
            return True
        ca = self.ca()
        if ca and HOLD.is_holder(addr, ca):
            return True
        key = f"holdnote:{addr.lower()}"
        if time.time() - float(self.store.get(key) or 0) > 86400:
            with self.lock:
                self.store.put(key, time.time())
            self.send(rule["chat_id"], f"🔴 Bite hit and auto-save stayed off: <code>{_html.escape(short(addr))}</code> no longer holds "
                                       f"{HOLD.HOLD_PCT:g}% of $CERBERUS. Your alerts keep coming.", html=True)
        return False

    @staticmethod
    def ca_links(ca):
        return f"https://pancakeswap.finance/swap?chain=bsc&outputCurrency={ca}", f"https://dexscreener.com/bsc/{ca}"

    def ca_row(self, ca):
        buy, chart = self.ca_links(ca)
        return [{"text": "🟡  Buy $CERBERUS", "url": buy}, {"text": "📈  Chart", "url": chart}]

    def apply_ca_menu(self):
        """Adds the Buy and Chart row to the bot's main menu, once there's a contract address."""
        ca = self.ca()
        rows = [r for r in MAIN_KB["inline_keyboard"] if not (r and "url" in r[0] and "outputCurrency=" in r[0]["url"])]
        if ca:
            rows.insert(1, self.ca_row(ca))
        MAIN_KB["inline_keyboard"] = rows

    def ca_cmd(self, chat):
        ca = self.ca()
        if not ca:
            return self.send(chat, "$CERBERUS isn't live yet. Follow @CerberusERC20 for the launch.", MAIN_KB)
        return self.send(chat, f"🛡  <b>$CERBERUS</b> on BSC\n<code>{ca}</code>\n\nTap the address to copy it.",
                         {"inline_keyboard": [self.ca_row(ca)]}, html=True)

    def setca(self, chat, args):
        """Owner only. One message on launch day: site, bot menu, HQ intro, HQ launch post (pinned) and the Underworld pin."""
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
        intro = ("🛡 <b>Cerberus</b>\n<i>Don't wake up liquidated.</i>\n\n"
                 "Cerberus watches your Hyperliquid and Binance Futures positions and warns you on Telegram before you're liquidated: "
                 "🟡 Growl at 15%, 🟠 Bark at 8%, 🔴 Bite at 4%, with the cheapest fix every time.\n\n"
                 f"<b>Alerts are free. Holders get saved:</b> hold {HOLD.HOLD_PCT:g}% of $CERBERUS and at 🔴 Bite Cerberus closes just enough "
                 "of your Hyperliquid position to pull you back. Reduce-only, it can never withdraw.\n\n"
                 f"<b>$CERBERUS</b> on BSC\n{code}\n\n"
                 "🤖 @CerberusShieldBot\n⚡️ Live liquidations: @CerberusUnderworld\n𝕏 @cerberuShield\n🌐 app-cerber.us")
        r = self.tg("editMessageCaption", {"chat_id": C.HQ_CHAT, "message_id": C.HQ_INTRO_MSG, "caption": intro, "parse_mode": "HTML",
                    "reply_markup": {"inline_keyboard": [row, [{"text": "🛡 Guard your wallet", "url": "https://t.me/CerberusShieldBot?start=hq"}],
                                     [{"text": "Website", "url": "https://app-cerber.us/"}, {"text": "X", "url": "https://x.com/cerberuShield"}]]}})
        if "not modified" in str(r.get("description", "")):
            r = {"ok": True}
        step("HQ intro updated", r)

        # HQ launch post, pinned with a notification. A second /setca (a typo fixed) edits it instead of posting again.
        post = (f"🛡 <b>$CERBERUS is live on BSC</b>\n<i>Don't wake up liquidated.</i>\n\n{code}\n\n"
                "<b>Alerts are free. Holders get saved.</b>\n"
                "Cerberus warns anyone at 🟡 15%, 🟠 8% and 🔴 4% from liquidation on Hyperliquid and Binance Futures. "
                f"Hold {HOLD.HOLD_PCT:g}% of $CERBERUS and at 🔴 Bite it also acts: it closes just enough of your Hyperliquid "
                "position to pull you back. Reduce-only, and it can never withdraw.")
        kb = {"inline_keyboard": [row, [{"text": "🛡 Guard your wallet", "url": "https://t.me/CerberusShieldBot?start=hq"}]]}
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

        # Underworld pinned welcome: add the address and a Buy row
        uw = ("Welcome to The Underworld.\nEvery big liquidation on Hyperliquid lands here, live.\n"
              "Cerberus guards the gate: guard your Hyperliquid wallet or Binance Futures account with @CerberusShieldBot "
              "and get warned at 15%, 8% and 4% before you're next.\n\n"
              f"<b>Alerts are free. Holders get saved:</b> hold {HOLD.HOLD_PCT:g}% of $CERBERUS and at 🔴 Bite Cerberus closes just enough "
              "of your Hyperliquid position to pull you back.\n\n"
              f"<b>$CERBERUS</b> on BSC\n{code}")
        r = self.tg("editMessageText", {"chat_id": C.FEED_CHAT, "message_id": C.UW_PIN_MSG, "text": uw, "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                    "reply_markup": {"inline_keyboard": [row, [{"text": "🛡 Guard your wallet", "url": "https://t.me/CerberusShieldBot?start=underworld"}],
                                     [{"text": "Website", "url": "https://app-cerber.us/"}]]}})
        if "not modified" in str(r.get("description", "")):
            r = {"ok": True}
        step("Underworld pin updated", r)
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
            return self.send(chat, "🛡 <b>Auto-save is coming soon.</b>\nWhen your position hits 🔴 Bite, Cerberus will close "
                                   "just enough of it to pull you back from liquidation. You approve it once from your own "
                                   "wallet, it can only ever reduce, and it can't withdraw a cent.", BACK_KB, html=True)
        ws = self.store.watches(chat)
        if not ws:
            return self.send(chat, "Guard a wallet first: /watch 0xYourAddress", BACK_KB)
        key = (args[1] if sub in ("on", "off", "max", "link", "forget") and len(args) > 1 else
               (args[0] if sub not in ("on", "off", "max", "link", "forget") and args else "")).lower()
        hl = [w for w in ws if not BN.is_binance(w["address"])]          # auto-save acts on Hyperliquid only
        pick = [w for w in ws if key and (w["address"] == key or w["label"].lower() == key)] or ([] if key else hl if len(hl) == 1 else [])
        if len(pick) != 1:
            if not hl:
                return self.send(chat, "Auto-save works on Hyperliquid wallets only. Guard one with /watch 0xYourAddress", BACK_KB)
            kb = [[_b(f"🛡  {short(w['address'], w['label'])}", f"as:{w['label'] or w['address']}"[:64])] for w in hl[:8]]
            return self.send(chat, "🛡 <b>Auto-save</b> · which wallet?", {"inline_keyboard": kb + [[_b("◂  Menu", "menu")]]}, html=True)
        w = pick[0]
        if BN.is_binance(w["address"]):
            return self.send(chat, "Auto-save works on Hyperliquid wallets only. Binance keys here are read-only, on purpose.", BACK_KB)
        addr, name = w["address"], short(w["address"], w["label"])
        if AS.ENABLED == "holders" and not owner and sub not in ("off", "forget"):
            ca = self.ca()
            if not ca:
                return self.send(chat, "🛡 <b>Auto-save opens to $CERBERUS holders at launch.</b>\nAlerts stay free for everyone. "
                                       "Follow @CerberusERC20 for the launch.", BACK_KB, html=True)
            held = HOLD.held_pct(addr, ca)
            if not HOLD.is_holder(addr, ca):
                have = "" if held is None else f"\nThis wallet holds {held:.3f}% right now."
                return self.send(chat, f"🛡 <b>Auto-save is for $CERBERUS holders.</b>\n"
                                       f"Hold at least {HOLD.HOLD_PCT:g}% of the supply in <code>{_html.escape(short(addr))}</code> on BSC "
                                       f"(the same address as your Hyperliquid wallet), then send /autosave again.{have}\n\n"
                                       f"Alerts stay free either way.", {"inline_keyboard": [self.ca_row(ca), [_b("◂  Menu", "menu")]]}, html=True)
        rule, ag = self.saver.rule(addr), self.saver.agent(addr)
        linked = bool(ag and ag["approved"])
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
            return self.send(chat, f"Done. Cerberus deleted its key for {name}. To be thorough, remove the "
                                   f"\"cerberus\" API wallet in Hyperliquid too (More › API).")
        if linked and sub != "link":
            on = rule and rule["on_"]
            return self.send(chat, f"🛡 <b>Auto-save · {_html.escape(name)}</b>\n"
                                   f"{'🟢 On' if on else '⚪ Off'} · closes up to {rule['max_pct']:g}% at 🔴 Bite · "
                                   f"max {rule['per_day']} a day\n\n"
                                   f"/autosave {'off' if on else 'on'} · /autosave max 50 · /autosave forget",
                             BACK_KB, html=True)
        link = self.saver.start_link(chat, addr)
        kb = {"inline_keyboard": [[{"text": "🔑  Approve in your wallet", "url": link}], [_b("◂  Menu", "menu")]]}
        return self.send(chat, f"🛡 <b>Auto-save for {_html.escape(name)}</b>\n\n"
                               "When a position hits 🔴 Bite, Cerberus closes just enough of it to pull you back.\n\n"
                               "<blockquote>You approve a Cerberus API wallet from your own wallet. API wallets can only "
                               "trade, never withdraw, and Cerberus only ever sends reduce-only orders.</blockquote>\n"
                               "The link works for 30 minutes.", kb, html=True)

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
            return self.send(chat, "Done. Cerberus deleted your Binance key" + ("s" if len(mine) > 1 else "") +
                             ". Delete it in Binance too (Account › API Management).", BACK_KB)
        with self.lock:
            self.store.put(f"await:{chat}", "binance")
            self.store.commit()
        return self.send(chat, "🟨 <b>Guard your Binance Futures</b>\n\n"
                               "1. Binance › Account › <b>API Management</b> › Create API › System generated\n"
                               "2. Tick <b>only</b> “Enable Reading”. Nothing else.\n"
                               "3. Send me the <b>API key</b> and <b>secret</b> in one message, with a space between.\n\n"
                               "<blockquote>Read-only keys can't trade, withdraw or move anything. Cerberus refuses any key "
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
            elif data.startswith("as:"):
                self.autosave_cmd(chat, [data[3:]], bool(C.OWNER_CHAT_ID) and str(chat) == str(C.OWNER_CHAT_ID))
            elif data == "status":
                with self.lock:
                    ws = self.store.watches(chat)
                if not ws:
                    self.screen(chat, "guard")
                for w in ws[:5]:
                    self.send_status(chat, w)
            elif data.startswith("st:"):
                with self.lock:
                    ws = [w for w in self.store.watches(chat) if w["address"] == data[3:]]
                for w in ws:
                    self.send_status(chat, w)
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
                note = "Muted for 1 hour. Bites still come through."
        try:
            _S.post(self.api + "/answerCallbackQuery", json={"callback_query_id": cq["id"], "text": note}, timeout=10)
        except Exception:
            pass

    def setup_profile(self):
        """Commands menu and the text people see before they press Start."""
        try:
            _S.post(self.api + "/setMyCommands", json={"commands": [
                {"command": "menu", "description": "Open the Cerberus menu"},
                {"command": "watch", "description": "Guard a wallet: /watch 0x… name"},
                {"command": "status", "description": "Your positions and distance to liquidation"},
                {"command": "list", "description": "Wallets I'm guarding"},
                {"command": "levels", "description": "Alert levels: presets, or /levels 15 8 4"},
                {"command": "test", "description": "Wick test a trade: /test ETH long 20x"},
                {"command": "binance", "description": "Guard Binance Futures with a read-only key"},
                {"command": "ca", "description": "$CERBERUS contract address"},
                {"command": "unwatch", "description": "Stop guarding a wallet"},
                {"command": "help", "description": "How Cerberus works"}]}, timeout=15)
            _S.post(self.api + "/setMyShortDescription", json={"short_description": "Don't wake up liquidated. Free liquidation alerts. Hold $CERBERUS and it saves you at Bite. app-cerber.us"}, timeout=15)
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
    def on_liq(self, ev):
        with self.post_lock:
            self.quiet_pool = [e for e in getattr(self, "quiet_pool", []) if e["t"] >= ev["t"] - C.FEED_QUIET_SEC * 1000] + [ev]
            if ev["usd"] >= C.FEED_POST_MIN_USD * (0.6 if self.feed.storm() else 1):
                self.post_queue.append(ev)

    def on_storm(self, why):
        print("storm mode on:", why, flush=True)
        if C.FEED_CHAT:
            self.send(C.FEED_CHAT, f"⛈  <b>Storm mode on</b> · {html.escape(why)}\nCerberus is checking every {C.STORM_POLL_SEC:g}s "
                                   f"and warning earlier.", self.feed_kb(), html=True, fancy=False)

    def feed_kb(self):
        u = self.username or "CerberusShieldBot"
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
                                with self.lock:
                                    saved = self.saver.maybe_save(addr, pos)
                                if saved:
                                    self.send(saved[0], saved[1], html=True)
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
        print("Cerberus running on", C.NETWORK, flush=True)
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
