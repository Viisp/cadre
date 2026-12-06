"""Génère logo.png et app.ico. Si logo-source.jpg existe (logo Higgsfield), il est recadré et recoloré comme pour GrabBox ;
sinon, logo provisoire dessiné en code : tuile vermillon, cadre de sélection blanc avec ses poignées."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

OUT = Path(__file__).parent
ACCENT = np.array([242, 84, 45], dtype=np.float32)
N = 1024


def from_source(path):
    src = Image.open(path).convert("RGB")
    a = np.asarray(src).astype(np.int16)
    solid = (a[..., 0] > 200) & (a[..., 1] < 130) & (a[..., 2] < 100)
    cols = np.nonzero(solid.sum(axis=0) > 0.5 * solid.sum(axis=0).max())[0]
    rows = np.nonzero(solid.sum(axis=1) > 0.5 * solid.sum(axis=1).max())[0]
    inset = 6
    left, right, top, bottom = cols.min() + inset, cols.max() - inset, rows.min() + inset, rows.max() - inset
    side = min(right - left, bottom - top)
    tile = src.crop((left, top, left + side, top + side)).resize((N, N), Image.LANCZOS)
    px = np.asarray(tile).astype(np.float32)
    base_blue = float(np.median(px[N // 16: N // 8, N // 16: N // 8, 2]))
    t = np.clip((px[..., 2] - base_blue) / (255.0 - base_blue), 0, 1)[..., None]
    return Image.fromarray((ACCENT + (255.0 - ACCENT) * t).astype(np.uint8), "RGB").convert("RGBA")


def drawn():
    ss = 2
    im = Image.new("RGBA", (N * ss, N * ss), tuple(int(v) for v in ACCENT) + (255,))
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = 250 * ss, 290 * ss, 774 * ss, 734 * ss
    d.rectangle((x0, y0, x1, y1), outline="white", width=44 * ss)
    for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
        r = 46 * ss
        d.rectangle((hx - r, hy - r, hx + r, hy + r), fill=tuple(int(v) for v in ACCENT) + (255,), outline="white", width=26 * ss)
    return im.resize((N, N), Image.LANCZOS)


source = OUT / "logo-source.jpg"
tile = from_source(source) if source.exists() else drawn()
mask = Image.new("L", (N * 4, N * 4), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, N * 4 - 1, N * 4 - 1], radius=int(0.2 * N * 4), fill=255)
tile.putalpha(mask.resize((N, N), Image.LANCZOS))
tile.resize((256, 256), Image.LANCZOS).save(OUT / "logo.png")
tile.save(OUT / "app.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("logo :", "source Higgsfield" if source.exists() else "provisoire (dessiné en code)")
