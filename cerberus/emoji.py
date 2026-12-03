"""Cerberus's own animated custom emoji (assets/emoji/*.webm, made by tools/make_emoji.py).

The pack is created once under the owner's Telegram account (CERB_OWNER_CHAT_ID): by itself at start, or with
/emojipack. Its ids are saved on the disk (DATA_DIR/emoji.json). After that, every HTML message the bot sends has
its plain emoji swapped for the animated ones. Custom emoji in messages need the bot owner to have Telegram
Premium; if Telegram refuses them, the bot sends the plain version and stops trying until the next restart.
Button icons need a Fragment username, so buttons keep plain emoji.
"""
import json
import os
import threading

from . import config as C

ASSETS = os.path.join(os.path.dirname(__file__), "assets", "emoji")
IDS_PATH = os.path.join(C.DATA_DIR, "emoji.json")
ORDER = ["shield", "dog", "status", "wallet", "levels", "help", "bell", "mute", "safe", "growl", "bark", "bite", "add", "clock"]
PLAIN = {"shield": "🛡", "dog": "🐕", "status": "📊", "wallet": "👛", "levels": "🎚", "help": "❔", "bell": "🔔",
         "mute": "🔕", "safe": "🟢", "growl": "🟡", "bark": "🟠", "bite": "🔴", "add": "➕", "clock": "⏱"}
_state = {"loaded": False, "ids": {}, "on": True}
_lock = threading.Lock()


def ids():
    if not _state["loaded"]:
        try:
            with open(IDS_PATH) as f:
                _state["ids"] = json.load(f).get("ids") or {}
        except Exception:
            _state["ids"] = {}
        _state["loaded"] = True
    return _state["ids"]


def active():
    return _state["on"] and bool(ids())


def disable():
    _state["on"] = False


def swap(text):
    """Replace the plain emoji in an HTML message with the animated ones. Unchanged when there's no pack."""
    if not active():
        return text
    m = ids()
    for key, ch in PLAIN.items():
        i = m.get(key)
        if not i:
            continue
        tag = f'<tg-emoji emoji-id="{i}">{ch}</tg-emoji>'
        text = text.replace(ch + "️", ch).replace(ch, tag)
    return text


def em(key):
    return swap(PLAIN.get(key, ""))


def pack_name(bot_username):
    return f"cerberus_by_{bot_username}"


def ensure_pack(api, owner_id, force=False):
    """Create (or complete) the pack under owner_id and save the ids. api(method, data, files=None) -> dict."""
    with _lock:
        me = (api("getMe", {}).get("result") or {}).get("username")
        if not me:
            raise RuntimeError("getMe failed")
        name = pack_name(me)
        have = api("getStickerSet", {"name": name})
        stickers = ((have.get("result") or {}).get("stickers") or []) if have.get("ok") else []
        if not have.get("ok"):
            files, items = {}, []
            try:
                for n, key in enumerate(ORDER):
                    files[f"s{n}"] = open(os.path.join(ASSETS, f"{key}.webm"), "rb")
                    items.append({"sticker": f"attach://s{n}", "format": "video", "emoji_list": [PLAIN[key]]})
                r = api("createNewStickerSet", {"user_id": int(owner_id), "name": name, "title": "Cerberus",
                                                "sticker_type": "custom_emoji", "stickers": json.dumps(items)}, files=files)
            finally:
                for f in files.values():
                    f.close()
            if not r.get("ok"):
                raise RuntimeError("createNewStickerSet: " + str(r.get("description"))[:200])
        elif len(stickers) < len(ORDER) or force:
            for key in ORDER[len(stickers):]:
                with open(os.path.join(ASSETS, f"{key}.webm"), "rb") as f:
                    r = api("addStickerToSet", {"user_id": int(owner_id), "name": name,
                                                "sticker": json.dumps({"sticker": "attach://s", "format": "video", "emoji_list": [PLAIN[key]]})},
                            files={"s": f})
                if not r.get("ok"):
                    raise RuntimeError("addStickerToSet: " + str(r.get("description"))[:200])
        stickers = (api("getStickerSet", {"name": name}).get("result") or {}).get("stickers") or []
        m = {key: s.get("custom_emoji_id") for key, s in zip(ORDER, stickers) if s.get("custom_emoji_id")}
        os.makedirs(C.DATA_DIR, exist_ok=True)
        with open(IDS_PATH, "w") as f:
            json.dump({"pack": name, "ids": m}, f, indent=1)
        _state.update(loaded=True, ids=m, on=True)
        return name, m
