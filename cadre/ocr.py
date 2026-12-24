"""Lecture du texte d'une capture (RapidOCR), hors ligne : les modèles sont livrés avec l'app, rien ne sort du PC."""
import threading

from PySide6.QtCore import QObject, QRunnable, Signal
from PySide6.QtGui import QImage

_lock = threading.Lock()


def _to_array(image):
    import numpy as np
    img = image.convertToFormat(QImage.Format_BGR888)           # RapidOCR attend du BGR, comme OpenCV
    flat = np.frombuffer(img.constBits(), np.uint8, img.sizeInBytes())
    return flat.reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3].reshape(img.height(), img.width(), 3).copy()


def join_blocks(blocks):
    """Remet les morceaux lus (gauche, haut, droite, bas, texte) en lignes. Grand écart sur une ligne = tabulation (tableaux)."""
    lines = []
    for b in sorted(blocks, key=lambda b: (b[1] + b[3]) / 2):
        ref = lines[-1][0] if lines else None
        if ref and min(b[3], ref[3]) - max(b[1], ref[1]) > 0.5 * min(b[3] - b[1], ref[3] - ref[1]):
            lines[-1].append(b)
        else:
            lines.append([b])
    out = []
    for line in lines:
        line.sort(key=lambda b: b[0])
        text = line[0][4]
        for left, right in zip(line, line[1:]):
            text += ("\t" if right[0] - left[2] > 1.5 * (right[3] - right[1]) else " ") + right[4]
        out.append(text)
    return "\n".join(out).replace("nº", "n°")


def read_text(image):
    """Texte de l'image, "" si elle n'en contient pas. Bloquant (une seconde environ) : à appeler hors du fil de l'interface.
    Le moteur n'est pas gardé en mémoire entre deux lectures : Cadre tourne en permanence."""
    with _lock:
        from rapidocr import RapidOCR
        engine = RapidOCR(params={
            "Global.use_cls": False,          # ce tri « ligne à l'envers » retournait parfois des lignes droites, lues n'importe comment
            "Global.max_side_len": 4096,      # par défaut 2000 : une capture de deux écrans serait réduite et illisible
            "Global.log_level": "critical",
        })
        r = engine(_to_array(image))
    if not r.txts:
        return ""
    return join_blocks([(min(p[0] for p in box), min(p[1] for p in box), max(p[0] for p in box), max(p[1] for p in box), t)
                        for box, t in zip(r.boxes.tolist(), r.txts) if t.strip()])


class _Signals(QObject):
    done = Signal(str, str)                   # texte, erreur


class ReadJob(QRunnable):
    def __init__(self, image):
        super().__init__()
        self.image = image
        self.signals = _Signals()

    def run(self):
        try:
            text, error = read_text(self.image), ""
        except Exception as e:
            text, error = "", f"{type(e).__name__}: {e}"
        self.signals.done.emit(text, error)


def self_test(out_path):
    """Contrôle de la version fabriquée (Cadre.exe --test-lecture sortie.txt), lancé par build.ps1 avant toute publication."""
    import traceback

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QPainter
    expected = "Déjà payé à Noël"
    try:
        img = QImage(420, 80, QImage.Format_RGB32)
        img.fill(Qt.white)
        p = QPainter(img)
        f = QFont("Segoe UI")
        f.setPixelSize(24)
        p.setFont(f)
        p.setPen(Qt.black)
        p.drawText(20, 48, expected)
        p.end()
        got = read_text(img)
        message = "OK" if got.replace(" ", "") == expected.replace(" ", "") else f"lu : {got!r}"
    except Exception:
        message = traceback.format_exc()
    with open(out_path, "w", encoding="utf-8") as file:
        file.write(message)
    return 0 if message == "OK" else 1
