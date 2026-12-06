"""Enregistrement vidéo d'une zone de l'écran, avec ffmpeg (capture gdigrab). Encodage par la carte graphique quand c'est possible."""
import os
import re
import shutil
import socket
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .config import ROOT, log

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_encoder = {"name": None}
_mics = {"list": None}


def ffmpeg_path():
    """ffmpeg livré avec l'installeur, sinon celui du PATH. None si introuvable."""
    bundled = ROOT / "bin" / "ffmpeg.exe"
    return str(bundled) if bundled.exists() else shutil.which("ffmpeg")


def detect_encoder(force=False):
    """'h264_nvenc' si la carte NVIDIA sait encoder (aucune charge processeur pendant un jeu), sinon 'libx264'."""
    if _encoder["name"] and not force:
        return _encoder["name"]
    ff, name = ffmpeg_path(), "libx264"
    if ff:
        try:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                                "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True, timeout=15, creationflags=NO_WINDOW)
            if r.returncode == 0:
                name = "h264_nvenc"
        except (OSError, subprocess.TimeoutExpired):
            pass
    _encoder["name"] = name
    log(f"encodeur vidéo : {name}")
    return name


def encoder_args(name):
    if name == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "24", "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24"]


def list_mics():
    """Noms des micros (DirectShow) lus dans la sortie de ffmpeg ; liste vide si ffmpeg est introuvable."""
    ff = ffmpeg_path()
    if not ff:
        return []
    try:
        r = subprocess.run([ff, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], capture_output=True, text=True,
                           timeout=15, creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return []
    return list(dict.fromkeys(re.findall(r'"([^"]+)"\s+\(audio\)', r.stderr)))


def mics(refresh=False):
    """Micros disponibles, lus une fois puis gardés en mémoire."""
    if refresh or _mics["list"] is None:
        _mics["list"] = list_mics()
    return _mics["list"]


def build_command(ff, enc, fps, cursor, x, y, w, h, path, mic=None, mic_gain=1.0, port=None, sys_gain=1.0):
    """Ligne de commande ffmpeg : image de l'écran, micro (DirectShow) et son de l'ordinateur (flux local), mixés dans un seul MP4."""
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "gdigrab", "-framerate", str(fps),
           "-draw_mouse", "1" if cursor else "0", "-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}", "-i", "desktop"]
    inputs = []                                          # (indice d'entrée, volume)
    if mic:
        cmd += ["-f", "dshow", "-audio_buffer_size", "50", "-use_wallclock_as_timestamps", "1", "-i", f"audio={mic}"]
        inputs.append((len(inputs) + 1, mic_gain))
    if port:
        cmd += ["-f", "s16le", "-ar", "48000", "-ac", "2", "-use_wallclock_as_timestamps", "1", "-i", f"tcp://127.0.0.1:{port}?listen=1"]
        inputs.append((len(inputs) + 1, sys_gain))
    if inputs:
        # horodatage par l'horloge : micro et son de l'ordinateur restent calés sur l'image ; les trous sont comblés par du silence
        parts = [f"[{i}:a]volume={g:g},aresample=48000:async=1000[a{i}]" for i, g in inputs]
        if len(inputs) == 2:
            parts.append("[a1][a2]amix=inputs=2:duration=longest:normalize=0[aout]")
            out = "[aout]"
        else:
            out = f"[a{inputs[0][0]}]"
        cmd += ["-filter_complex", ";".join(parts), "-map", "0:v", "-map", out, "-c:a", "aac", "-b:a", "160k"]
    return cmd + [*encoder_args(enc), "-pix_fmt", "yuv420p", path]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Loopback(threading.Thread):
    """Capture le son de l'ordinateur (WASAPI loopback : ce que tu entends) et l'envoie à ffmpeg par une connexion locale."""

    def __init__(self, gain=1.0):
        super().__init__(daemon=True)
        self.gain, self.port = gain, free_port()
        self.ready, self.error = threading.Event(), None
        self.halt = threading.Event()
        self.sock = None

    def run(self):
        try:
            import numpy as np
            import soundcard as sc

            speaker = sc.default_speaker()
            source = sc.get_microphone(speaker.name, include_loopback=True)
            with source.recorder(samplerate=48000, channels=2, blocksize=1024) as rec:
                self.ready.set()                         # le périphérique s'est ouvert : ffmpeg peut démarrer
                for _ in range(100):                     # ffmpeg ouvre sa porte en quelques centaines de ms
                    if self.halt.is_set():
                        return
                    try:
                        self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=0.3)
                        break
                    except OSError:
                        time.sleep(0.1)
                if self.sock is None:
                    raise OSError("ffmpeg n'écoute pas")
                while not self.halt.is_set():
                    data = rec.record(numframes=1024)
                    self.sock.sendall((np.clip(data * self.gain, -1.0, 1.0) * 32767).astype("<i2").tobytes())
        except Exception as e:                           # ffmpeg qui se ferme, périphérique retiré…
            if not self.halt.is_set():
                self.error = str(e) or type(e).__name__
                log(f"son de l'ordinateur : {self.error}")
        finally:
            self.ready.set()
            self.close()

    def close(self):
        self.halt.set()
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass


def even(n):
    return max(2, n - n % 2)


def parse_duration(text):
    """Durée en secondes depuis la sortie de `ffmpeg -i fichier` (« Duration: 00:00:03.04 »), ou None."""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def media_duration(path):
    ff = ffmpeg_path()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=15,
                           creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_duration(r.stderr)


def video_frame(path, seconds=0.3):
    """Une image de la vidéo (octets PNG) pour la miniature, ou None."""
    ff = ffmpeg_path()
    if not ff:
        return None
    try:
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-ss", str(seconds), "-i", path, "-frames:v", "1",
                            "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout or None


class Recorder(QObject):
    stopped = Signal(str, float)        # chemin, durée en secondes
    failed = Signal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.proc = None
        self.path = None
        self.t0 = 0.0
        self.active = False
        self._thread = None
        self.loop = None
        self.audio = ""              # « micro + son », « micro », « son » ou vide
        self.notice = ""             # message à montrer si une source audio a dû être abandonnée

    def start(self, x, y, w, h, path):
        """Enregistre la zone (pixels physiques du bureau virtuel) vers `path`. Lève RuntimeError si impossible."""
        ff = ffmpeg_path()
        if not ff:
            raise RuntimeError("ffmpeg est introuvable")
        w, h = even(w), even(h)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        enc = detect_encoder()
        mic = self.cfg["rec_mic"] or None
        if mic and mic not in mics():
            log(f"micro « {mic} » introuvable : enregistrement sans micro")
            self.notice = f"Micro « {mic} » introuvable : enregistré sans micro."
            mic = None
        self.loop = None
        if self.cfg["rec_system"]:
            loop = Loopback(self.cfg["rec_sys_gain"])
            loop.start()
            loop.ready.wait(4)
            if loop.error or not loop.ready.is_set() or not loop.is_alive():
                log(f"son de l'ordinateur indisponible : {loop.error}")
                self.notice = "Son de l'ordinateur indisponible : enregistré sans."
                loop.close()
            else:
                self.loop = loop
        self.audio = " + ".join(t for t, on in (("micro", bool(mic)), ("son", self.loop is not None)) if on)
        cmd = build_command(ff, enc, self.cfg["fps"], self.cfg["cursor"], x, y, w, h, path, mic=mic, mic_gain=self.cfg["rec_mic_gain"],
                            port=self.loop.port if self.loop else None, sys_gain=self.cfg["rec_sys_gain"])
        log(f"enregistrement : {w}x{h} en ({x},{y}), {self.cfg['fps']} i/s, {enc}, audio : {self.audio or 'aucun'}")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.path, self.t0, self.active = path, time.time(), True
        self._stderr = []
        threading.Thread(target=lambda: self._stderr.append(self.proc.stderr.read()), daemon=True).start()
        self._poll = QTimer(self)                       # ffmpeg qui s'arrête seul = problème à signaler
        self._poll.setInterval(500)
        self._poll.timeout.connect(self._check)
        self._poll.start()

    def elapsed(self):
        return time.time() - self.t0 if self.active else 0.0

    def _check(self):
        if self.active and self.proc.poll() is not None:
            self.active = False
            self._poll.stop()
            err = b"".join(self._stderr).decode("utf-8", "replace").strip()
            log(f"ffmpeg s'est arrêté seul (code {self.proc.returncode}) : {err[-300:]}")
            self.failed.emit(err.splitlines()[-1] if err else "ffmpeg s'est arrêté")

    def stop(self):
        """Arrête proprement (touche q : ffmpeg termine le fichier MP4), sans bloquer l'interface."""
        if not self.active:
            return
        self.active = False
        self._poll.stop()
        duration = time.time() - self.t0
        proc, path = self.proc, self.path
        if self.loop:
            self.loop.close()                            # fin du flux audio, puis arrêt propre de ffmpeg

        def finish():
            try:
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            ok = os.path.exists(path) and os.path.getsize(path) > 1000
            log(f"enregistrement terminé : {'ok' if ok else 'ÉCHEC'} {duration:.1f} s {os.path.getsize(path) if os.path.exists(path) else 0} octets")
            (self.stopped if ok else self.failed).emit(*((path, duration) if ok else ("Le fichier vidéo est vide",)))

        self._thread = threading.Thread(target=finish, daemon=True)
        self._thread.start()

    def wait(self, timeout=12):
        """À la fermeture de l'app : laisse ffmpeg terminer proprement le fichier."""
        if self._thread:
            self._thread.join(timeout)
