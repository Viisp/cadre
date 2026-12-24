"""Lecture du texte : remise en lignes, puis lecture réelle d'une image en français. Demande rapidocr et onnxruntime."""
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from cadre.ocr import join_blocks, read_text

app = QApplication([])
ok = True


def check(name, cond, info=""):
    global ok
    ok = ok and bool(cond)
    print("OK   " if cond else "ÉCHEC", name, info)


check("lignes : ordre, espace et tabulation",
      join_blocks([(200, 1, 260, 21, "12 €"), (0, 40, 50, 60, "Total"), (40, 0, 90, 20, "noir"), (0, 0, 35, 20, "Café")]) == "Café noir\t12 €\nTotal")
check("rien à lire", join_blocks([]) == "")

LINES = ["Où êtes-vous allé cet été ?", "Ça m'a beaucoup plu, à bientôt.", "Écran, Échap, À propos", "Prix : 1 249,99 € (TVA 20 %)"]
for px, back, front in ((14, "#ffffff", "#222222"), (18, "#141414", "#ececec")):
    img = QImage(px * 32 + 1, px * 2 * len(LINES) + 20, QImage.Format_RGB32)      # largeur impaire : lignes de mémoire complétées
    img.fill(QColor(back))
    p = QPainter(img)
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    p.setFont(f)
    p.setPen(QColor(front))
    for i, line in enumerate(LINES):
        p.drawText(10, 10 + px * 2 * i, px * 31, px * 2, Qt.AlignVCenter, line)
    p.end()
    got = read_text(img)
    check(f"français, {px} px, fond {back}", got.replace(" ", "") == "\n".join(LINES).replace(" ", ""), repr(got))
blank = QImage(300, 200, QImage.Format_RGB32)
blank.fill(Qt.white)
check("image sans texte", read_text(blank) == "")
sys.exit(0 if ok else 1)
