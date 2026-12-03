"""Cerberus animated custom emoji: thin mint line icons on transparent, in the same style as GodLauncher's Halo set.

100x100 VP9 webm with alpha, 2 s loops, drawn at 4x and downscaled (Telegram's limits for custom emoji:
100x100, at most 3 s, at most 64 KB). Writes cerberus/assets/emoji/<key>.webm.

    python3 tools/make_emoji.py            # all icons
    python3 tools/make_emoji.py bell bite  # just these
"""
import math
import os
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFilter

S, K, FPS, N = 100, 4, 30, 60
C = S * K
MINT = (151, 252, 228); WHITE = (234, 248, 246); GROWL = (245, 200, 75); BARK = (255, 138, 61); BITE = (255, 77, 94)
LW = 14
OUT = os.path.join(os.path.dirname(__file__), "..", "cerberus", "assets", "emoji")


def canvas():
    return Image.new("RGBA", (C, C), (0, 0, 0, 0))


def glow(im, col, r=18, a=0.9):
    al = im.split()[3].filter(ImageFilter.GaussianBlur(r))
    g = Image.new("RGBA", im.size, col + (0,))
    g.putalpha(al.point(lambda v: int(v * a)))
    return Image.alpha_composite(g, im)


def lerp(a, b, t): return a + (b - a) * t
def ease(t): return 0.5 - 0.5 * math.cos(math.pi * t)
def wave(t, k=1): return 0.5 + 0.5 * math.sin(2 * math.pi * t * k)


def shield(t):
    """The Cerberus mark: a shield with three heads (dots) waking one after another."""
    im = canvas(); d = ImageDraw.Draw(im); p = wave(t)
    pts = [(200, 40), (340, 95), (330, 220), (200, 360), (70, 220), (60, 95), (200, 40)]
    d.line(pts, fill=MINT, width=LW, joint="curve")
    for i, (x, col) in enumerate(((150, GROWL), (200, BARK), (250, BITE))):
        on = ease(min(1, max(0, t * 3 - i * 0.6))) if t < 0.8 else ease((1 - t) / 0.2)
        r = 15 + 7 * on
        d.ellipse((x - r, 190 - r, x + r, 190 + r), fill=col + (int(110 + 145 * on),))
    return glow(im, MINT, 14 + 8 * p)


def dog(t):
    """A watchdog's head, ears pricking up."""
    im = canvas(); d = ImageDraw.Draw(im); prick = ease(wave(t))
    tilt = 40 * (1 - prick)
    d.line([(110, 190), (95, 70 + tilt), (175, 140)], fill=MINT, width=LW, joint="curve")   # left ear
    d.line([(290, 190), (305, 70 + tilt), (225, 140)], fill=MINT, width=LW, joint="curve")  # right ear
    d.arc((95, 120, 305, 340), 200, 340, fill=MINT, width=LW)                              # crown
    d.line([(110, 190), (130, 290), (200, 345), (270, 290), (290, 190)], fill=MINT, width=LW, joint="curve")
    d.ellipse((150, 205, 176, 231), fill=WHITE); d.ellipse((224, 205, 250, 231), fill=WHITE)  # eyes
    d.ellipse((180, 270, 220, 300), fill=WHITE)                                               # nose
    return glow(im, MINT, 14 + 8 * prick)


def status(t):
    im = canvas(); d = ImageDraw.Draw(im)
    for i, (x, h, col) in enumerate(((90, 0.4, MINT), (170, 0.65, MINT), (250, 0.5, GROWL), (330, 0.9, MINT))):
        g = ease(min(1, max(0, t * 2.2 - i * 0.25))) if t < 0.85 else 1
        hh = 270 * h * g
        if g > 0.05:
            d.rounded_rectangle((x - 26, 350 - hh, x + 26, 350), radius=10, fill=col)
    d.line([(40, 365), (370, 365)], fill=MINT + (110,), width=LW - 8)
    return glow(im, MINT, 10)


def wallet(t):
    im = canvas(); d = ImageDraw.Draw(im)
    u = t % 1.0; cy = lerp(20, 190, ease(min(1, u / 0.6)))
    a = 255 if u < 0.75 else int(255 * (1 - (u - 0.75) / 0.25))
    d.ellipse((160, cy - 40, 240, cy + 40), outline=GROWL + (a,), width=LW - 4)
    d.rounded_rectangle((50, 160, 350, 350), radius=30, outline=MINT, width=LW)
    d.line([(50, 210), (350, 210)], fill=MINT, width=LW - 6)
    d.ellipse((280, 255, 310, 285), fill=WHITE)
    return glow(im, MINT)


def levels(t):
    """Three sliders, one per head, settling at growl, bark and bite."""
    im = canvas(); d = ImageDraw.Draw(im)
    for i, (x, rest, col) in enumerate(((110, 150, GROWL), (200, 230, BARK), (290, 300, BITE))):
        d.line([(x, 60), (x, 340)], fill=MINT + (120,), width=LW - 6)
        y = rest + 55 * math.sin(2 * math.pi * (t + i * 0.18)) * (1 - ease(min(1, t * 1.4)))
        d.ellipse((x - 30, y - 30, x + 30, y + 30), outline=col, width=LW - 2, fill=col + (70,))
    return glow(im, MINT, 12)


def help_(t):
    im = canvas(); d = ImageDraw.Draw(im); bob = 14 * math.sin(2 * math.pi * t)
    d.ellipse((40, 40, 360, 360), outline=MINT, width=LW)
    d.arc((140, 95 + bob, 260, 215 + bob), 190, 400, fill=WHITE, width=LW + 2)
    d.line([(213, 206 + bob), (200, 225 + bob), (200, 260 + bob)], fill=WHITE, width=LW + 2, joint="curve")
    d.ellipse((186, 290 + bob, 214, 318 + bob), fill=WHITE)
    return glow(im, MINT)


def _bell(d, ang, col):
    cx, cy = 200, 70
    def rot(x, y):
        x, y = x - cx, y - cy
        c, s = math.cos(ang), math.sin(ang)
        return (cx + x * c - y * s, cy + x * s + y * c)
    body = [rot(*p) for p in [(120, 290), (130, 170), (160, 110), (200, 95), (240, 110), (270, 170), (280, 290), (120, 290)]]
    d.line(body, fill=col, width=LW, joint="curve")
    d.line([rot(95, 290), rot(305, 290)], fill=col, width=LW)
    cl = rot(200, 335)
    d.ellipse((cl[0] - 22, cl[1] - 22, cl[0] + 22, cl[1] + 22), fill=WHITE)


def bell(t):
    im = canvas(); d = ImageDraw.Draw(im)
    ang = 0.32 * math.sin(2 * math.pi * t * 2) * (1 - t * 0.6)
    _bell(d, ang, MINT)
    return glow(im, MINT, 14)


def mute(t):
    im = canvas(); d = ImageDraw.Draw(im)
    _bell(d, 0, MINT + (170,))
    u = ease(min(1, t / 0.45))
    d.line([(70, 70), (lerp(70, 330, u), lerp(70, 340, u))], fill=WHITE, width=LW + 2)
    return glow(im, MINT, 12)


def _dot(t, col, speed):
    im = canvas(); d = ImageDraw.Draw(im)
    for ph in (0, 0.5):
        u = (t * speed + ph) % 1.0; r = lerp(50, 175, u)
        d.ellipse((C / 2 - r, C / 2 - r, C / 2 + r, C / 2 + r), outline=col + (int(255 * (1 - u)),), width=LW - 4)
    d.ellipse((C / 2 - 56, C / 2 - 56, C / 2 + 56, C / 2 + 56), fill=col)
    return glow(im, col)


def safe(t): return _dot(t, MINT, 1)
def growl(t): return _dot(t, GROWL, 1)
def bark(t): return _dot(t, BARK, 2)
def bite(t): return _dot(t, BITE, 3)


def add(t):
    im = canvas(); d = ImageDraw.Draw(im); g = ease(min(1, t / 0.5)); a = (1 - g) * math.pi / 2
    d.ellipse((40, 40, 360, 360), outline=MINT + (int(110 + 80 * wave(t)),), width=LW - 6)
    for base in (0, math.pi / 2):
        x, y = 110 * g * math.cos(base + a), 110 * g * math.sin(base + a)
        d.line([(C / 2 - x, C / 2 - y), (C / 2 + x, C / 2 + y)], fill=MINT, width=LW + 4)
    return glow(im, MINT)


def clock(t):
    im = canvas(); d = ImageDraw.Draw(im)
    d.ellipse((40, 40, 360, 360), outline=MINT, width=LW)
    a = 2 * math.pi * t - math.pi / 2
    d.line([(C / 2, C / 2), (C / 2 + 120 * math.cos(a), C / 2 + 120 * math.sin(a))], fill=WHITE, width=LW)
    d.line([(C / 2, C / 2), (C / 2, C / 2 - 80)], fill=MINT, width=LW)
    d.ellipse((C / 2 - 16, C / 2 - 16, C / 2 + 16, C / 2 + 16), fill=WHITE)
    return glow(im, MINT)


ICONS = dict(shield=shield, dog=dog, status=status, wallet=wallet, levels=levels, help=help_, bell=bell, mute=mute,
             safe=safe, growl=growl, bark=bark, bite=bite, add=add, clock=clock)


def render(name, out_dir=OUT):
    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, f"_{name}")
    os.makedirs(tmp, exist_ok=True)
    for k in range(N):
        ICONS[name](k / N).resize((S, S), Image.LANCZOS).save(f"{tmp}/{k:03d}.png")
    out = os.path.join(out_dir, f"{name}.webm")
    for crf in (30, 36, 42, 48):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(FPS), "-i", f"{tmp}/%03d.png", "-c:v", "libvpx-vp9",
                        "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", str(crf), "-an", "-t", "2", out], check=True)
        if os.path.getsize(out) <= 60_000:
            break
    shutil.rmtree(tmp)
    return out, os.path.getsize(out)


if __name__ == "__main__":
    for n in (sys.argv[1:] or ICONS):
        print(n, render(n)[1])
