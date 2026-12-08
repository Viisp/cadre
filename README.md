# Cadre

Capture d'écran pour Windows : une touche (par défaut **Insert**), tu choisis une zone ou une fenêtre à la souris, tu annotes, tu copies. Tout reste sur ton PC.

## Fonctions

- **Raccourci global** (Insert, modifiable) : fonctionne depuis n'importe quelle application, même en plein jeu.
- **Zone ou fenêtre** : glisse pour choisir une zone, ou clique sur une fenêtre pour la prendre entière. Tous les écrans sont couverts.
- **Loupe de précision** pendant le choix : pixels agrandis, coordonnées et couleur sous le curseur.
- **Annotations en place** : crayon, surligneur, flèche, rectangle, cercle, texte, numéros, flou, et une loupe neutre que tu déplaces, redimensionnes en tirant son bord, et dont tu règles le zoom à la molette. Annuler / rétablir, couleurs, trois épaisseurs.
- **Ctrl+C** copie l'image **sans l'enregistrer**, **Ctrl+S** l'enregistre, **Ctrl+Maj+S** choisit l'emplacement, **Échap** ferme, double-clic ou **Entrée** copie.
- **Enregistrement vidéo de l'écran** (bouton et raccourci à part, Maj + Insert) : un écran, tous les écrans, ou une zone libre ou en 16:9, 9:16, 4:3, 1:1. MP4 encodé par la carte NVIDIA quand elle est là. Pensé pour la bureautique (démonstrations, tutoriels, réunions) : les jeux en plein écran ne sont pas pris en charge. La barre « Arrêter » n'apparaît jamais dans la vidéo. **Micro au choix** et volume réglable ; son de l'ordinateur en option (désactivé par défaut). Un petit « ding » signale le début et la fin (jamais enregistré).
- **Annotation pendant le film** (bouton « Annoter ») : crayon, surligneur, flèche, rectangle, cercle, texte, numéros, traits qui s'effacent seuls, zoom plein cadre. Les dessins sont dans la vidéo, la barre d'outils jamais.
- **Montage après chaque film** (mini timeline) : ciseau pour couper la vidéo et enlever des morceaux, **sous-titres automatiques** écrits sur le PC (carte graphique NVIDIA, sans internet une fois le modèle téléchargé) avec 4 styles TikTok (Rob Run, Un mot, Souligné, Documentaire), phrases à corriger, à déplacer à l'écran et sur la timeline, export incrusté ou fichier .srt, format TikTok 9:16.
- **Historique** : galerie de toutes tes captures et vidéos, par jour, avec copie, ouverture dans le dossier et corbeille.
- Icône près de l'horloge, instance unique, lancement avec Windows.

## Installation

Python 3.11 ou plus récent, Windows 10/11.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install PySide6-Essentials PySide6-Addons pillow numpy pyaudiowpatch faster-whisper
.\.venv\Scripts\pythonw main.py
```

Installeur : `build.ps1` (PyInstaller + Inno Setup 6, ffmpeg copié depuis le PC) produit `installer\Output\Cadre-Setup-*.exe`.

## Données

Réglages et journal : `%APPDATA%\Cadre` (`config.json`, `cadre.log`). Captures : `Images\Cadre` par défaut, réglable.

## Tests

```powershell
.\.venv\Scripts\python tests\test_editor.py   # éditeur : sélection, outils, annuler, déplacer, copier
.\.venv\Scripts\python tests\test_core.py     # raccourci, conflits, historique, miniatures
.\.venv\Scripts\python tests\e2e_real.py      # réel : à lancer quand le PC est libre (simule souris et clavier)
```
