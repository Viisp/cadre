# Cadre

Capture d'écran pour Windows : une touche (par défaut **Insert**), tu choisis une zone ou une fenêtre à la souris, tu annotes, tu copies. Tout reste sur ton PC.

La vidéo (enregistrement d'écran, montage, sous-titres) est dans l'app à part [Bobine](https://github.com/Viisp/bobine) depuis décembre 2026.

## Fonctions

- **Raccourci global** (Insert, modifiable) : fonctionne depuis n'importe quelle application, même en plein jeu.
- **Zone ou fenêtre** : glisse pour choisir une zone, ou clique sur une fenêtre pour la prendre entière. Tous les écrans sont couverts.
- **Loupe de précision** pendant le choix : pixels agrandis, coordonnées et couleur sous le curseur.
- **Annotations en place** : crayon, surligneur, flèche, rectangle, cercle, texte, numéros, flou, et une loupe neutre que tu déplaces, redimensionnes en tirant son bord, et dont tu règles le zoom à la molette. Annuler / rétablir, couleurs, trois épaisseurs.
- **Ctrl+C** copie l'image **sans l'enregistrer**, **Ctrl+S** l'enregistre, **Ctrl+Shift+S** choisit l'emplacement, **Échap** ferme, double-clic ou **Entrée** copie.
- **Copier le texte** (Ctrl+T) : lit le texte de la zone (français, accents compris) et le met dans le presse-papiers, sans internet ([RapidOCR](https://github.com/RapidAI/RapidOCR), Apache 2.0).
- **Historique** : galerie de toutes tes captures, par jour, avec copie, ouverture dans le dossier et corbeille.
- Icône près de l'horloge, instance unique, lancement avec Windows.

## Installation

Python 3.11 ou plus récent, Windows 10/11.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install PySide6-Essentials pillow rapidocr onnxruntime
.\.venv\Scripts\pythonw main.py
```

Installeur : `build.ps1` (PyInstaller + Inno Setup 6) produit `installer\Output\Cadre-Setup-*.exe`.

## Données

Réglages et journal : `%APPDATA%\Cadre` (`config.json`, `cadre.log`). Captures : `Images\Cadre` par défaut, réglable.

## Tests

```powershell
.\.venv\Scripts\python tests\test_editor.py   # éditeur : sélection, outils, annuler, déplacer, copier
.\.venv\Scripts\python tests\test_core.py     # raccourci, conflits, historique, miniatures
.\.venv\Scripts\python tests\e2e_real.py      # réel : à lancer quand le PC est libre (simule souris et clavier)
```
