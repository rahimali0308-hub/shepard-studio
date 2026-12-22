"""Generates assets/shepard.ico + shepard.png  (run:  python make_icon.py  - needs: pip install pillow)"""
import math
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 1024
OUT = Path(__file__).resolve().parent.parent / "assets"
OUT.mkdir(exist_ok=True)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(c1, c2):
    g = Image.new("RGB", (S, S))
    px = g.load()
    for y in range(S):
        for x in range(S):
            px[x, y] = lerp(c1, c2, (x * 0.35 + y * 0.65) / S)
    return g


def arc_points(cx, cy, r, a0, a1, n=240):
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def stroke(mask, pts, w):
    d = ImageDraw.Draw(mask)
    r = w / 2
    for x, y in pts:
        d.ellipse((x - r, y - r, x + r, y + r), fill=255)


# --- background: rounded square, purple gradient + soft top highlight
bg = gradient((139, 92, 246), (76, 29, 149))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((24, 24, S - 24, S - 24), radius=230, fill=255)
icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
icon.paste(bg, (0, 0), mask)
hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(hl).ellipse((-200, -520, S + 200, 420), fill=(255, 255, 255, 34))
icon = Image.alpha_composite(icon, Image.composite(hl, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))

# --- the "S": two stacked arcs
W = 112
cx, ur, lr = 500, 138, 138
ucy, lcy = 395, 395 + 2 * ur - 4
s_mask = Image.new("L", (S, S), 0)
stroke(s_mask, arc_points(cx, ucy, ur, -32, -270), W)      # upper arc (counter-clockwise)
stroke(s_mask, arc_points(cx, lcy, lr, -90, 148), W)       # lower arc (clockwise)

sh_alpha = ImageChops.offset(s_mask.filter(ImageFilter.GaussianBlur(26)), 0, 16).point(lambda v: int(v * 0.55))
shadow = Image.new("RGBA", (S, S), (20, 5, 60, 0))
shadow.putalpha(sh_alpha)
icon = Image.alpha_composite(icon, shadow)
white = Image.new("RGBA", (S, S), (255, 255, 255, 255))
icon = Image.composite(white, icon, s_mask)

# --- warm "hot flash" spark (top right)
def star(cx, cy, r, inner=0.28):
    pts = []
    for i in range(8):
        a = math.radians(-90 + i * 45)
        rr = r if i % 2 == 0 else r * inner
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts

glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(glow).polygon(star(770, 258, 175), fill=(255, 170, 70, 255))
glow = glow.filter(ImageFilter.GaussianBlur(30))
icon = Image.alpha_composite(icon, glow)
sp = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(sp).polygon(star(770, 258, 150), fill=(255, 196, 96, 255))
ImageDraw.Draw(sp).polygon(star(770, 258, 88, 0.34), fill=(255, 243, 214, 255))
icon = Image.alpha_composite(icon, sp)

icon.resize((512, 512), Image.LANCZOS).save(OUT / "shepard.png")
sizes = [16, 24, 32, 48, 64, 128, 256]
icon.save(OUT / "shepard.ico", sizes=[(s, s) for s in sizes])
print("saved", OUT)
