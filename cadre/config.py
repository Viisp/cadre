"""Réglages, stockés dans %APPDATA%\\Cadre (hors du dépôt)."""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))  # _MEIPASS : version installée
ASSETS = ROOT / "assets"
DATA = Path(os.environ.get("APPDATA", Path.home())) / "Cadre"
OLD_FOLDER = str(Path.home() / "Pictures" / "Cadre")
# captures et vidéos sur D quand ce disque existe, pour ne pas remplir C
FOLDER = "D:\\Cadre" if os.path.isdir("D:\\") else OLD_FOLDER
THUMBS = DATA / "thumbs"

DEFAULTS = {
    "hotkey_vk": 0x2D,          # Insert
    "hotkey_mods": 0,
    "hotkey_label": "Insert",
    "folder": FOLDER,
    "format": "png",            # png | jpg (captures)
    "ask_where": True,          # chaque photo : fenêtre « Enregistrer sous » (dossier + nom) ; False = rangée seule dans le dossier
    "last_save_dir": "",        # dernier dossier choisi dans cette fenêtre
    "autosave": False,          # Ctrl+C copie seulement ; mettre True pour ranger aussi chaque copie dans l'historique
    "config_version": 3,
    "color": "#f2542d",
    "width": 4,
    "folds": {},
    "tabs": {},                 # onglet ouvert de chaque page de réglages
    "tray_hint_shown": False,
    "bobine_notice": False,     # message « La vidéo est dans Bobine » déjà montré
    "auto_update": False,       # mise à jour de Cadre : False = demander « Mettre à jour ? », True = toute seule
}


class Config:
    def __init__(self):
        self.path = DATA / "config.json"
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        self.data = {**DEFAULTS, **saved}
        if saved.get("config_version", 1) < 2:         # version 1 : Ctrl+C enregistrait aussi l'image ; ce n'est plus voulu
            self.data["autosave"] = False
            self.data["config_version"] = 2
        if self.data["config_version"] < 3:            # version 2 : dossier par défaut sur C (Images\Cadre) ; s'il n'a pas été changé, passer sur D
            if self.data["folder"] == OLD_FOLDER:
                self.data["folder"] = FOLDER
            self.data["config_version"] = 3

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
