"""Icône « verre » : la tuile vient d'une génération Higgsfield (gpt_image_2_6, déc. 2026), enregistrée dans
assets/logo-verre-source.png. On repère la tuile orange sur le fond sombre, on la recadre, puis on rend
transparents les coins avec une forme arrondie (le contour suit la forme de la tuile générée).
Écrit le logo PNG (1024 px) et l'icône Windows (16 à 256 px)."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ASSETS = Path(__file__).resolve().parent
SOURCE = ASSETS / "logo-verre-source.png"
PNG_NAME, ICO_NAME = "logo.png", "app.ico"
N = 1024


def tile_box(img):
    """Cadre de la tuile : lignes et colonnes où l'orange occupe au moins la moitié de la largeur maximale
    (écarte le halo et l'ombre sous la tuile)."""
    a = np.asarray(img).astype(np.int16)
    orange = (a[..., 0] > 150) & (a[..., 0] - a[..., 2] > 70)
    cols, rows = orange.sum(axis=0), orange.sum(axis=1)
    xs = np.nonzero(cols > 0.5 * cols.max())[0]
    ys = np.nonzero(rows > 0.5 * rows.max())[0]
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def main():
    src = Image.open(SOURCE).convert("RGB")
    x0, y0, x1, y1 = tile_box(src)
    side = max(x1 - x0, y1 - y0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    inset = -side * 0.04                                     # un peu de marge : le masque suit la tuile
    box = (cx - side / 2 + inset, cy - side / 2 + inset, cx + side / 2 - inset, cy + side / 2 - inset)
    margin = int(N * 0.04)
    inner = N - 2 * margin
    tile = src.resize((inner, inner), Image.LANCZOS, box=box)

    # masque tiré de la tuile elle-même : le fond est presque noir, la tuile orange. On garde ce qui est
    # nettement rouge, on rogne 3 px pour enlever le liseré sombre du bord, puis on adoucit le contour.
    red = np.asarray(tile).astype(np.float32)[..., 0]
    alpha = np.clip((red - 120.0) / 50.0, 0.0, 1.0)
    mask = Image.fromarray((alpha * 255).astype(np.uint8), "L")
    mask = mask.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.GaussianBlur(1.2))

    out = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    piece = tile.convert("RGBA")
    piece.putalpha(mask)
    out.alpha_composite(piece, (margin, margin))

    out.save(ASSETS / PNG_NAME)
    small = out.filter(ImageFilter.UnsharpMask(radius=1, percent=40, threshold=2))
    small.save(ASSETS / ICO_NAME, sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    print("icône écrite :", ASSETS / PNG_NAME, ASSETS / ICO_NAME)


if __name__ == "__main__":
    main()
