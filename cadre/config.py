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
    "rec_container": "mp4",     # mp4 | mkv (vidéos)
    "autosave": False,          # Ctrl+C copie seulement ; mettre True pour ranger aussi chaque copie dans l'historique
    "config_version": 3,
    "color": "#f2542d",
    "width": 4,
    "rec_hotkey_vk": 0x2D,      # Maj + Insert : enregistrer l'écran
    "rec_hotkey_mods": 0x4,
    "rec_hotkey_label": "Maj + Insert",
    "rec_target": "zone",       # screen | all | zone
    "rec_screen": 0,
    "rec_window_exe": "",       # « Une fenêtre » : programme choisi (ex. RobRun.exe), retrouvé à chaque film
    "rec_window_title": "",
    "rec_ratio": "free",        # free | 16:9 | 9:16 | 4:3 | 1:1
    "rec_mic": "",              # nom du micro (DirectShow), vide = aucun
    "rec_system": False,        # son de l'ordinateur : désactivé par défaut (la capture loopback peut perturber certaines cartes audio virtuelles)
    "rec_mic_gain": 1.0,
    "rec_sys_gain": 1.0,
    "rec_outputs": [],          # sorties enregistrées (noms Windows), vide = sortie par défaut
    "rec_sounds": True,         # petits sons au début et à la fin de l'enregistrement
    "fps": 60,                  # images par seconde de l'enregistrement vidéo : 30 | 60 | 120
    "rec_quality": "normal",    # light | normal | high | max (qualité constante, comme OBS)
    "rec_height": 0,            # définition maximale : 0 (celle de l'écran) | 1080 | 720
    "rec_codec": "h264",        # h264 (lu partout) | hevc (H.265, fichiers environ deux fois plus légers)
    "rec_audio_kbps": 160,      # qualité du son : 128 | 160 | 320
    "cursor": True,             # montrer le curseur dans la vidéo
    "rec_hint": "dot",          # barre rangée pendant l'enregistrement : dot (point rouge) | line (liseré) | off (barre toujours là)
    "rec_open_montage": True,   # après un enregistrement, ouvrir la fenêtre « Couper la vidéo »
    "replay_on": False,         # replay : garder en continu les dernières secondes de l'écran
    "replay_seconds": 30,
    "replay_hotkey_vk": 0x7A,   # F11 : enregistrer le replay (choix de Tom)
    "replay_hotkey_mods": 0,
    "replay_hotkey_label": "F11",
    "folds": {},
    "tabs": {},                 # onglet ouvert de chaque page de réglages                # sections des réglages ouvertes / fermées
    "cam_device": "",           # caméra (webcam) affichée à l'écran, vide = la première trouvée
    "cam_mirror": True,
    "cam_on": False,
    "cam_frac": [0.73, 0.69, 0.25],  # place de la caméra dans la vidéo [x, y, largeur] en fractions de l'image
    "cam_square": False,        # caméra en carré (sinon dans son format, 16:9 en général)
    "rec_output_gains": {},     # mélangeur : volume de chaque sortie son {nom ("" = par défaut): gain}
    "rec_mutes": {},            # mélangeur : sources coupées {"@mic" ou nom de sortie: True}
    "preview_hotkey_vk": 0x75,  # F6 : montrer / cacher l'aperçu
    "preview_hotkey_mods": 0,
    "preview_hotkey_label": "F6",
    "cam_delay": 0,             # décalage caméra / voix en ms (positif : caméra retardée), comme OBS            # caméra affichée : gardée d'un lancement à l'autre
    "rec_preview": True,        # pendant l'enregistrement : fenêtre d'aperçu (image, chrono, micro)
    "preview_geom": [],         # place et taille de la fenêtre d'aperçu [x, y, l, h]
    "tray_hint_shown": False,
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
        if self.data.get("replay_hotkey_label") == "Shift + F10":     # ancien raccourci par défaut (1.2.38) : F11
            self.data.update(replay_hotkey_vk=0x7A, replay_hotkey_mods=0, replay_hotkey_label="F11")
        if saved.get("config_version", 1) < 2:         # version 1 : Ctrl+C enregistrait aussi l'image ; ce n'est plus voulu
            self.data["autosave"] = False
            self.data["config_version"] = 2
        if self.data["config_version"] < 3:            # version 2 : dossier par défaut sur C (Images\Cadre) ; s'il n'a pas été changé, passer sur D
            if self.data["folder"] == OLD_FOLDER:
                self.data["folder"] = FOLDER
            self.data["config_version"] = 3
        # réglés une fois pour toutes (page Enregistrer simplifiée, 10 déc. 2026) : plus de choix dans l'app
        self.data.update(rec_codec="h264", rec_audio_kbps=160, rec_hint="dot", rec_sounds=True)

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
