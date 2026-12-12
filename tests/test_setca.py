"""/setca: owner only, validates, updates site value, menu, HQ intro, HQ launch post (pinned once), Underworld pin; a rerun edits."""
import os, sys, tempfile, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "TEST")
os.environ["CERB_OWNER_CHAT_ID"] = "42"
from cerberus import main as M
fails = 0
def ok(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra); fails += 0 if cond else 1
class R:
    ok = True
    def json(self): return {"ok": True, "result": []}
class S:
    def __init__(self): self.calls = []
    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append((url.rsplit("/", 1)[1], json or data)); return R()
M._S = S(); M.MKT = None
bot = M.Bot(); tg = []
def fake_tg(method, data, files=None):
    tg.append((method, data))
    return {"ok": True, "result": {"message_id": 555}} if method == "sendPhoto" else {"ok": True}
bot.tg = fake_tg
CA = "0x" + "ab" * 20
bot.setca = (lambda f: (lambda chat, args: f(chat, args)))(bot.setca)
# run synchronously
M.threading.Thread = type("T", (), {"__init__": lambda s, target=None, args=(), kwargs=None, daemon=None: setattr(s, "f", lambda: target(*args, **(kwargs or {}))), "start": lambda s: s.f()})
bot.handle(7, f"/setca {CA}")
ok("non-owner is refused", not tg and bot.ca() == "")
bot.handle(42, "/setca 0x123")
ok("bad address is refused", not tg and bot.ca() == "")
bot.handle(42, f"/setca {CA}")
m = [x[0] for x in tg]
ok("HQ intro, launch post, pin, Underworld", m == ["editMessageCaption", "sendPhoto", "pinChatMessage", "editMessageText"], m)
ok("site value set", bot.ca() == CA)
ok("intro has the address, no 'coming soon'", CA in tg[0][1]["caption"] and "coming soon" not in tg[0][1]["caption"])
ok("pin notifies", tg[2][1]["disable_notification"] is False and tg[2][1]["message_id"] == 555)
ok("Underworld keeps its text and gains the address", "Welcome to The Underworld." in tg[3][1]["text"] and CA in tg[3][1]["text"])
ok("menu has Buy row", any("outputCurrency=" + CA in b.get("url", "") for r in M.MAIN_KB["inline_keyboard"] for b in r))
tg.clear(); CA2 = "0x" + "cd" * 20; bot.handle(42, f"/setca {CA2}")
m = [x[0] for x in tg]
ok("rerun edits the launch post instead of posting again", m == ["editMessageCaption", "editMessageCaption", "editMessageText"], m)
ok("menu shows only the new address", sum("outputCurrency=" in b.get("url", "") for r in M.MAIN_KB["inline_keyboard"] for b in r) == 1 and CA2 in json.dumps(M.MAIN_KB))
M._S.calls.clear(); bot.handle(9, "/ca")
ok("/ca answers anyone with the address", M._S.calls and CA2 in M._S.calls[-1][1]["text"])
sys.exit(1 if fails else 0)
