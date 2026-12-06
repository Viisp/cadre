"""Réglages, stockés dans %APPDATA%\\Cadre (hors du dépôt)."""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))  # _MEIPASS : version installée
ASSETS = ROOT / "assets"
DATA = Path(os.environ.get("APPDATA", Path.home())) / "Cadre"
THUMBS = DATA / "thumbs"

DEFAULTS = {
    "hotkey_vk": 0x2D,          # Insert
    "hotkey_mods": 0,
    "hotkey_label": "Insert",
    "folder": str(Path.home() / "Pictures" / "Cadre"),
    "format": "png",            # png | jpg
    "autosave": True,           # chaque capture copiée est aussi rangée dans l'historique
    "color": "#f2542d",
    "width": 4,
    "tray_hint_shown": False,
}


class Config:
    def __init__(self):
        self.path = DATA / "config.json"
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        self.data = {**DEFAULTS, **saved}

    def __getitem__(self, key):
        return self.data[key]

    def set(self, key, value):
        self.data[key] = value
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def log(message):
    """Journal cadre.log dans le dossier de données : sous pythonw les erreurs sont invisibles, celui-ci les garde (200 Ko max)."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        path = DATA / "cadre.log"
        if path.exists() and path.stat().st_size > 200_000:
            path.replace(DATA / "cadre.old.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {message}\n")
    except OSError:
        pass
