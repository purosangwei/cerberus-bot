"""Telegram layer, no network: cards render, buttons work, mute holds back growls but never bites."""
import os, sys, tempfile, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "TEST")
from cerberus import main as M

fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    fails += 0 if cond else 1

class Resp:
    def __init__(self, ok=True): self.ok = ok
    def json(self): return {"ok": self.ok, "result": []}
class FakeS:
    def __init__(self): self.calls = []
    def post(self, url, json=None, data=None, files=None, timeout=None):
        method = url.rsplit("/", 1)[1]
        self.calls.append((method, json or data, {k: v.read()[:8] for k, v in (files or {}).items()}))
        return Resp()
fake = FakeS(); M._S = fake; M.MKT = None  # market data is tested in test_edge.py

STATE = {"marginSummary": {"accountValue": "10000", "totalNtlPos": "60000"}, "crossMaintenanceMarginUsed": "3000",
         "withdrawable": "0", "assetPositions": [{"position": {"coin": "BTC", "szi": "1", "positionValue": "60000",
         "liquidationPx": "57900", "leverage": {"type": "cross", "value": 20}, "entryPx": "61000", "unrealizedPnl": "-1000"}}]}
M.fetch_state = lambda a: STATE
bot = M.Bot()
A = "0x" + "0" * 39 + "1"

def methods(): return [c[0] for c in fake.calls]

bot.handle(1, "/start")
ok("/start sends the welcome animation with buttons", methods() == ["sendAnimation"] and "reply_markup" in fake.calls[0][1])

fake.calls.clear(); bot.handle(1, f"/watch {A} main")
ok("/watch confirms then sends a status card", methods() == ["sendMessage", "sendPhoto"], methods())
ok("card is a real PNG", fake.calls[1][2]["photo"].startswith(b"\x89PNG"))

fake.calls.clear()
pos = {"coin": "BTC", "side": "LONG", "level": "warn", "dist_pct": 12.0, "liq_px": 57900, "mark": 60000,
       "lev": 20, "value": 60000, "pnl": -1000}
from cerberus.risk import assess
a = assess(STATE, 15, 8, 4, 50, 70, 85)
p = a["positions"][0]
bot.deliver([(1, "🛡 Watch · main\nBTC", {"kind": "alert", "pos": p, "wallet": "main"})])
ok("alert goes out as a photo with Status/Mute buttons", methods() == ["sendPhoto"] and "mute" in fake.calls[0][1]["reply_markup"])

fake.calls.clear()
bot.on_button({"id": "q1", "data": "mute", "message": {"chat": {"id": 1}}})
ok("mute button answers the tap", methods() == ["answerCallbackQuery"] and "Muted" in fake.calls[0][1]["text"])
fake.calls.clear()
warn = dict(p, level="warn"); bite = dict(p, level="critical")
bot.deliver([(1, "growl", {"kind": "alert", "pos": warn, "wallet": "main"}), (1, "plain recovery", None)])
ok("muted chat gets no growls or notes", methods() == [], methods())
bot.deliver([(1, "SHIELD", {"kind": "alert", "pos": bite, "wallet": "main"})])
ok("a bite still comes through while muted", methods() == ["sendPhoto"], methods())
bot.deliver([(2, "growl", {"kind": "alert", "pos": warn, "wallet": "x"})])
ok("mute is per chat", methods() == ["sendPhoto", "sendPhoto"], methods())

fake.calls.clear()
bot.on_button({"id": "q2", "data": "status", "message": {"chat": {"id": 1}}})
ok("status button sends the status card", methods() == ["sendPhoto", "answerCallbackQuery"], methods())

fake.calls.clear()
orig = M.cards.render_staged
M.cards.render_staged = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no chromium"))
bot.deliver([(3, "🛡 Brace · main", {"kind": "alert", "pos": dict(p, level="danger"), "wallet": "main"})])
ok("falls back to text if a card can't render", methods() == ["sendMessage"] and "Brace" in fake.calls[0][1]["text"], methods())
M.cards.render_staged = orig

fake.calls.clear(); bot.setup_profile()
ok("profile: commands, short description, description", methods() == ["setMyCommands", "setMyShortDescription", "setMyDescription"])


# ---- menu: buttons and images
fake.calls.clear(); bot.on_button({"id": "q3", "data": "guard", "message": {"chat": {"id": 5}, "message_id": 9}})
ok("Guard button sends the guard image", methods() == ["sendPhoto", "answerCallbackQuery"] and fake.calls[0][2]["photo"].startswith(b"\x89PNG"), methods())
fake.calls.clear(); bot.handle(5, "hello")
ok("non-address while waiting gets a gentle nudge", methods() == ["sendMessage"] and "40 characters" in fake.calls[0][1]["text"])
fake.calls.clear(); bot.handle(5, A + " degen")
ok("pasting an address starts guarding it", methods() == ["sendMessage", "sendPhoto"] and "degen" in fake.calls[0][1]["text"], methods())
fake.calls.clear(); bot.on_button({"id": "q4", "data": "lv:20,10,5", "message": {"chat": {"id": 5}, "message_id": 9}})
ok("level preset edits the image in place", methods() == ["editMessageMedia", "answerCallbackQuery"] and bot.levels_of(5) == (20, 10, 5), (methods(), bot.levels_of(5)))
fake.calls.clear(); bot.on_button({"id": "q5", "data": "wallets", "message": {"chat": {"id": 5}, "message_id": 10}})
kb = fake.calls[0][1]["reply_markup"]["inline_keyboard"]
ok("wallets list has status and remove buttons", methods()[0] == "sendMessage" and kb[0][1]["callback_data"] == "rm:" + A)
fake.calls.clear(); bot.on_button({"id": "q6", "data": "rm:" + A, "message": {"chat": {"id": 5}, "message_id": 10}})
ok("remove edits the list in place", methods() == ["editMessageText", "answerCallbackQuery"] and bot.store.watches(5) == [])
fake.calls.clear(); bot.on_button({"id": "q7", "data": "menu", "message": {"chat": {"id": 5}, "message_id": 11}})
ok("menu button sends the menu image with all buttons", methods()[0] == "sendPhoto" and len(fake.calls[0][1]["reply_markup"]) > 50)
fake.calls.clear(); bot.handle(6, A)
ok("pasting a bare address guards it", len(bot.store.watches(6)) == 1)
bot.on_button({"id": "q8", "data": "lv:10,5,2.5", "message": {"chat": {"id": 6}, "message_id": 1}})
bot.handle(6, "0x" + "2" * 40)
ok("preset applies to wallets added later", all(w["warn"] == 10 for w in bot.store.watches(6)))

print(f"\n{20 - fails}/20 passed"); sys.exit(1 if fails else 0)
