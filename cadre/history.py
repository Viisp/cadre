"""Historique des captures : simplement le dossier d'images, avec des miniatures en cache."""
import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, Signal
from PySide6.QtGui import QImage, QImageReader

from .config import THUMBS

EXTS = {".png", ".jpg", ".jpeg"}
VIDEO_EXTS = {".mp4", ".mkv"}
THUMB_W, THUMB_H = 440, 270       # 2x la taille affichée, pour rester net sur écran dense


@dataclass
class Entry:
    path: str
    name: str
    mtime: float
    size: int


def list_entries(folder):
    try:
        names = os.scandir(folder)
    except OSError:
        return []
    out = []
    with names:
        for e in names:
            if e.is_file() and Path(e.name).suffix.lower() in EXTS:
                st = e.stat()
                out.append(Entry(e.path, e.name, st.st_mtime, st.st_size))
    return sorted(out, key=lambda x: x.mtime, reverse=True)


def thumb_path(entry):
    key = hashlib.sha1(f"{entry.path}|{entry.mtime}|{entry.size}".encode()).hexdigest()[:20]
    return THUMBS / f"{key}.jpg"


def make_thumb(image):
    return image.scaled(THUMB_W, THUMB_H, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def is_video(path):
    return Path(path).suffix.lower() in VIDEO_EXTS


def new_path(folder, ext):
    """Nom libre « Capture AAAA-MM-JJ HH-MM-SS.ext » dans le dossier (un numéro s'ajoute si deux arrivent la même seconde)."""
    os.makedirs(folder, exist_ok=True)
    stem = time.strftime("Capture %Y-%m-%d %H-%M-%S")
    path = Path(folder) / f"{stem}{ext}"
    n = 2
    while path.exists():
        path = Path(folder) / f"{stem} ({n}){ext}"
        n += 1
    return path


def save_capture(image, folder, fmt="png", path=None):
    """Enregistre la capture et sa miniature (au chemin donné, sinon un nom libre du dossier). Renvoie le chemin du fichier."""
    if path:
        path = Path(path)
        fmt = "jpg" if path.suffix.lower() in (".jpg", ".jpeg") else "png"
    else:
        path = new_path(folder, ".jpg" if fmt == "jpg" else ".png")
    if not image.save(str(path), "JPG" if fmt == "jpg" else "PNG", 92 if fmt == "jpg" else -1):
        raise OSError(f"Impossible d'écrire {path}")
    st = path.stat()
    THUMBS.mkdir(parents=True, exist_ok=True)
    make_thumb(image).save(str(thumb_path(Entry(str(path), path.name, st.st_mtime, st.st_size))), "JPG", 85)
    return str(path)


class _Signals(QObject):
    done = Signal(str, QImage)


class ThumbJob(QRunnable):
    """Charge ou fabrique une miniature hors du fil principal : la galerie ne se fige jamais."""

    def __init__(self, entry, signals):
        super().__init__()
        self.entry, self.signals = entry, signals

    def run(self):
        tp = thumb_path(self.entry)
        img = QImage(str(tp)) if tp.exists() else QImage()
        if img.isNull():
            reader = QImageReader(self.entry.path)
            size = reader.size()
            if size.isValid():
                size.scale(THUMB_W, THUMB_H, Qt.KeepAspectRatio)
                reader.setScaledSize(QSize(size))
            img = reader.read()
            if not img.isNull():
                THUMBS.mkdir(parents=True, exist_ok=True)
                img.save(str(tp), "JPG", 85)
        self.signals.done.emit(self.entry.path, img)


def new_signals():
    return _Signals()
