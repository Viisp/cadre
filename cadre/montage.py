"""Mini montage : couper le début et la fin d'une vidéo, ou en faire une version verticale 9:16 pour TikTok.
Tout passe par le ffmpeg livré avec Cadre ; ce module ne contient que les commandes et leur exécution (sans interface)."""
import os
import re
import subprocess
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .config import log
from .recorder import NO_WINDOW, detect_encoder, encoder_args, ffmpeg_path, is_hw

TIKTOK_W, TIKTOK_H = 1080, 1920
COPY_TOLERANCE = 0.05      # début à moins de 50 ms de zéro : simple copie, sans réencodage


def even(n):
    return max(2, int(n) - int(n) % 2)


def video_size(path):
    """(largeur, hauteur) de la vidéo lues dans la sortie de `ffmpeg -i`, ou None."""
    ff = ffmpeg_path()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=15,
                           creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_size(r.stderr)


def parse_size(text):
    m = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def crop_box(sw, sh, cx=0.5, cy=0.5):
    """Plus grand cadre 9:16 dans une vidéo sw x sh, centré au mieux sur (cx, cy) (fractions 0..1). Renvoie (x, y, w, h), pairs."""
    if sw * 16 >= sh * 9:                     # vidéo plus large que 9:16 (cas courant) : toute la hauteur, on choisit la bande
        h = even(sh)
        w = min(even(round(h * 9 / 16)), even(sw))
    else:                                     # vidéo plus haute que 9:16 : toute la largeur, on choisit la hauteur
        w = even(sw)
        h = min(even(round(w * 16 / 9)), even(sh))
    x = min(max(0, round(cx * sw - w / 2)), sw - w)
    y = min(max(0, round(cy * sh - h / 2)), sh - h)
    return x - x % 2, y - y % 2, w, h


def out_path(src, suffix):
    """« Capture … (coupé).mp4 » à côté de la vidéo d'origine ; un numéro s'ajoute si le nom est pris."""
    p = Path(src)
    path = p.with_name(f"{p.stem} ({suffix}).mp4")
    n = 2
    while path.exists():
        path = p.with_name(f"{p.stem} ({suffix} {n}).mp4")
        n += 1
    return str(path)


def _ts(t):
    return f"{max(0.0, t):.3f}"


def trim_command(ff, src, start, end, dst, enc="libx264"):
    """Copie coupée. Début à zéro : simple copie des données (instantané, aucune perte). Sinon la vidéo est réencodée
    (rapide avec la carte NVIDIA) : une copie ne peut couper que sur une image clé, parfois plusieurs secondes avant."""
    dur = _ts(end - start)
    base = [ff, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1", "-loglevel", "error"]
    if start <= COPY_TOLERANCE:
        return base + ["-i", src, "-t", dur, "-map", "0", "-c", "copy", "-movflags", "+faststart", dst]
    return base + ["-ss", _ts(start), "-i", src, "-t", dur, "-map", "0:v:0", "-map", "0:a?",
                   *encoder_args(enc, "h264", "high"), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                   "-movflags", "+faststart", dst]


def tiktok_command(ff, src, start, end, box, dst, enc="libx264"):
    """Version verticale 1080x1920 : le cadre `box` (x, y, w, h) choisi dans l'image, agrandi ou réduit à la taille TikTok."""
    x, y, w, h = box
    vf = f"crop={w}:{h}:{x}:{y},scale={TIKTOK_W}:{TIKTOK_H}:flags=lanczos,setsar=1"
    return [ff, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1", "-loglevel", "error",
            "-ss", _ts(start), "-i", src, "-t", _ts(end - start), "-map", "0:v:0", "-map", "0:a?", "-vf", vf,
            *encoder_args(enc, "h264", "high"), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", dst]


class Export(QObject):
    """Lance un export en arrière-plan. progress : 0..1. done : chemin du fichier. failed : message."""
    progress = Signal(float)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, src, start, end, box=None):
        super().__init__()
        self.src, self.start_t, self.end_t, self.box = src, start, end, box
        self.proc = None
        self.cancelled = False

    def run(self):
        ff = ffmpeg_path()
        if not ff:
            self.failed.emit("ffmpeg est introuvable")
            return
        threading.Thread(target=self._work, args=(ff,), daemon=True).start()

    def _command(self, ff, enc):
        if self.box:
            self.dst = out_path(self.src, "TikTok")
            return tiktok_command(ff, self.src, self.start_t, self.end_t, self.box, self.dst, enc)
        self.dst = out_path(self.src, "coupé")
        return trim_command(ff, self.src, self.start_t, self.end_t, self.dst, enc)

    def _attempt(self, cmd):
        log("montage : " + " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]))
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        errors = []
        threading.Thread(target=lambda: errors.extend(l.decode("utf-8", "replace").strip() for l in self.proc.stderr),
                         daemon=True).start()
        total = max(0.1, self.end_t - self.start_t)
        for raw in self.proc.stdout:
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("out_time_us=") and line[12:].isdigit():
                self.progress.emit(min(1.0, int(line[12:]) / 1e6 / total))
        self.proc.wait()
        return self.proc.returncode == 0 and os.path.exists(self.dst) and os.path.getsize(self.dst) > 1000, errors

    def _work(self, ff):
        enc = detect_encoder()
        ok, errors = self._attempt(self._command(ff, enc))
        if not ok and not self.cancelled and is_hw(enc):          # carte occupée ou pilote capricieux : le processeur prend le relais
            log(f"montage : échec avec {enc}, nouvel essai sur le processeur : {' '.join(errors)[-300:]}")
            self._remove()
            ok, errors = self._attempt(self._command(ff, "libx264"))
        if self.cancelled:
            self._remove()
            return
        if ok:
            log(f"montage terminé : {self.dst}")
            self.done.emit(self.dst)
        else:
            self._remove()
            msg = next((e for e in reversed(errors) if e), "ffmpeg s'est arrêté")
            log(f"montage échoué : {' '.join(errors)[-300:]}")
            self.failed.emit(msg)

    def _remove(self):
        try:
            if getattr(self, "dst", None) and os.path.exists(self.dst):
                os.remove(self.dst)
        except OSError:
            pass

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
