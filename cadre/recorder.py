"""Enregistrement vidéo d'une zone de l'écran, avec ffmpeg. Encodage par la carte graphique quand c'est possible.
Capture : « duplication du bureau » (ddagrab, comme OBS) quand la zone tient sur un seul écran : l'image reste sur la carte
graphique jusqu'à l'encodeur, sans freiner un jeu. Sinon (zone à cheval sur deux écrans), ancienne capture GDI (gdigrab)."""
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
_job = {"handle": None}


def _bind_to_app(proc):
    """Lie ffmpeg à Cadre (objet tâche Windows « tuer à la fermeture ») : si Cadre disparaît, ffmpeg s'arrête au lieu de filmer
    seul indéfiniment. Le MP4 fragmenté reste lisible jusqu'à la dernière seconde écrite."""
    import ctypes
    from ctypes import wintypes

    k = ctypes.windll.kernel32
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.OpenProcess.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    if _job["handle"] is None:
        class Limits(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", wintypes.DWORD), ("c", ctypes.c_size_t),
                        ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD),
                        ("h", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("basic", Limits), ("io", ctypes.c_uint64 * 6), ("p", ctypes.c_size_t * 4)]

        job = k.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.flags = 0x2000                         # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        _job["handle"] = job                             # jamais fermé : Windows le ferme quand Cadre s'arrête
    h = k.OpenProcess(0x0100 | 0x0001, False, proc.pid)  # SET_QUOTA | TERMINATE
    if h:
        ok = k.AssignProcessToJobObject(_job["handle"], h)
        k.CloseHandle(h)
        return bool(ok)
    return False
_encoder = {"name": None}
_dda = {"ok": None}
_mics = {"list": None}
_tqs = {"ok": None}


def queue_args(n):
    """-thread_queue_size n devant une entrée, si ce ffmpeg le connaît encore : les versions 9.1 et suivantes l'ont retiré des
    entrées (elles gèrent leurs files d'attente seules) et refusent tout l'enregistrement s'il est là."""
    if _tqs["ok"] is None:
        ff, ok = ffmpeg_path(), False
        if ff:
            try:
                ok = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-thread_queue_size", "8", "-i",
                                     "anullsrc", "-t", "0.01", "-f", "null", "-"], capture_output=True, timeout=15,
                                    creationflags=NO_WINDOW).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                pass
        _tqs["ok"] = ok
    return ["-thread_queue_size", str(n)] if _tqs["ok"] else []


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


def dxgi_outputs():
    """Écrans vus par la duplication du bureau, dans l'ordre de ddagrab (output_idx) : [(gauche, haut, droite, bas, rotation)].
    Lus sur la carte graphique par défaut, celle qu'ouvre ffmpeg. Liste vide si impossible."""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    class Desc(ctypes.Structure):
        _fields_ = [("name", wintypes.WCHAR * 32), ("rect", wintypes.RECT), ("attached", wintypes.BOOL),
                    ("rotation", ctypes.c_int), ("monitor", wintypes.HANDLE)]

    def call(obj, index, *args, restype=ctypes.c_long, argtypes=()):
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0][index])
        return fn(obj, *args)

    out = []
    try:
        iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))  # IDXGIFactory1
        factory = ctypes.c_void_p()
        if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
            return []
        adapter = ctypes.c_void_p()
        if call(factory, 12, 0, ctypes.byref(adapter), argtypes=(ctypes.c_uint, ctypes.c_void_p)) == 0:   # EnumAdapters1(0)
            i = 0
            while True:
                output = ctypes.c_void_p()
                if call(adapter, 7, i, ctypes.byref(output), argtypes=(ctypes.c_uint, ctypes.c_void_p)) != 0:  # EnumOutputs
                    break
                d = Desc()
                if call(output, 7, ctypes.byref(d), argtypes=(ctypes.c_void_p,)) == 0:                     # GetDesc
                    r = d.rect
                    out.append((r.left, r.top, r.right, r.bottom, d.rotation))
                call(output, 2, restype=ctypes.c_ulong)                                                     # Release
                i += 1
            call(adapter, 2, restype=ctypes.c_ulong)
        call(factory, 2, restype=ctypes.c_ulong)
    except (OSError, AttributeError, ValueError):
        return []
    return out


def dda_target(x, y, w, h, outputs=None):
    """(output_idx, décalage x, décalage y) si la zone tient entière sur un seul écran non pivoté, sinon None."""
    for i, (left, top, right, bottom, rot) in enumerate(dxgi_outputs() if outputs is None else outputs):
        if rot in (0, 1) and left <= x and top <= y and x + w <= right and y + h <= bottom:
            return i, x - left, y - top
    return None


def detect_dda(enc, force=False):
    """La duplication du bureau marche-t-elle ici avec cet encodeur (ffmpeg 6+, Windows 8+, carte compatible) ? Testé une fois.
    Vérifie aussi si l'image peut être réduite sur la carte graphique (scale_d3d11), pour les définitions 1080p / 720p."""
    if _dda["ok"] is not None and not force:
        return _dda["ok"]
    ff, ok = ffmpeg_path(), False
    _dda["gpu_scale"] = False

    def probe(vf):
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "ddagrab=framerate=30:video_size=256x256",
                            "-frames:v", "5", *vf, *encoder_args(enc), "-f", "null", "-"],
                           capture_output=True, timeout=20, creationflags=NO_WINDOW)
        return r.returncode == 0, r.stderr.decode("utf-8", "replace").strip()[-200:]

    if ff and dxgi_outputs():
        try:
            ok, err = probe([] if is_hw(enc) else ["-vf", "hwdownload,format=bgra", "-pix_fmt", "yuv420p"])
            if not ok:
                log(f"duplication du bureau indisponible : {err}")
            elif is_hw(enc):
                _dda["gpu_scale"] = probe(["-vf", "scale_d3d11=width=128:height=128"])[0]
        except (OSError, subprocess.TimeoutExpired):
            pass
    _dda["ok"] = ok
    log(f"capture : {'duplication du bureau (ddagrab)' if ok else 'GDI (gdigrab)'}"
        + (", réduction sur la carte graphique" if _dda.get("gpu_scale") else ""))
    return ok


def is_hw(enc):
    return enc.endswith("_nvenc")


def scaled_size(w, h, max_h):
    """Taille de sortie pour une définition maximale (1080, 720…) ; 0 = taille d'origine. Jamais agrandie, toujours paire."""
    if not max_h or h <= max_h:
        return None
    return even(round(w * max_h / h)), even(max_h)


def video_out_args(enc, dda, codec="h264", quality="normal", size=None):
    """Avec ddagrab, l'image arrive sur la carte graphique : NVENC la prend telle quelle (réduite sur place si besoin) ;
    l'encodage par le processeur doit d'abord la rapatrier."""
    scale = f"scale={size[0]}:{size[1]}:flags=fast_bilinear" if size else None     # bicubique : 2,3 fois plus de processeur
    if dda and is_hw(enc):
        if not size:
            vf = None
        elif _dda.get("gpu_scale"):
            vf = f"scale_d3d11=width={size[0]}:height={size[1]}"
        else:
            vf = f"hwdownload,format=bgra,{scale}"
        return (["-vf", vf] if vf else []) + encoder_args(enc, codec, quality)
    chain = ",".join(c for c in ("hwdownload,format=bgra" if dda else None, scale) if c)
    return (["-vf", chain] if chain else []) + encoder_args(enc, codec, quality) + ["-pix_fmt", "yuv420p"]


QUALITY = {"light": 28, "normal": 23, "high": 19, "max": 16}     # plus petit = plus net (et plus lourd)


def encoder_args(name, codec="h264", quality="normal"):
    """Réglages façon OBS : qualité constante (CQ / CRF), la taille du fichier suit ce qui se passe à l'écran.
    H.265 : même qualité pour des fichiers environ deux fois plus légers, lu par Windows 10/11 et les téléphones récents."""
    q = QUALITY.get(quality, 23)
    hevc = codec == "hevc"
    tag = ["-tag:v", "hvc1"] if hevc else []
    if is_hw(name):
        preset = "p5" if q <= 19 else "p4"
        return ["-c:v", "hevc_nvenc" if hevc else "h264_nvenc", "-preset", preset, "-rc", "vbr", "-cq", str(q), "-b:v", "0", *tag]
    if hevc:
        return ["-c:v", "libx265", "-preset", "fast", "-crf", str(q + 2), *tag]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(q)]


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


def _mic_key(name):
    """Nom simplifié : Windows ajoute parfois « 2- » ou « 3- » devant un micro rebranché ou après un redémarrage."""
    return re.sub(r"\s+", " ", re.sub(r"(^|\()\s*\d+\s*-\s*", r"\1", name)).strip().casefold()


def find_mic(saved, names):
    """Nom actuel du micro choisi : le même nom, ou le même micro renommé par Windows (« 2- … »). None s'il n'est pas là."""
    if not saved:
        return None
    if saved in names:
        return saved
    key = _mic_key(saved)
    return next((n for n in names if _mic_key(n) == key), None)


def build_command(ff, enc, fps, cursor, x, y, w, h, path, mic=None, mic_gain=1.0, port=None, sys_gain=1.0, sys_rate=48000, dda=None,
                  codec="h264", quality="normal", max_h=0, audio_kbps=160):
    """Ligne de commande ffmpeg : image de l'écran, micro (DirectShow) et son de l'ordinateur (flux local), mixés dans un seul MP4.
    dda = (output_idx, x, y) : capture par duplication du bureau sur cet écran ; None : capture GDI."""
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-y"]
    if dda:
        idx, dx, dy = dda
        cmd += ["-f", "lavfi", *queue_args(64),
                "-i", f"ddagrab=output_idx={idx}:framerate={fps}:draw_mouse={1 if cursor else 0}:offset_x={dx}:offset_y={dy}:video_size={w}x{h}"]
    else:
        cmd += ["-f", "gdigrab", *queue_args(64), "-framerate", str(fps), "-draw_mouse", "1" if cursor else "0",
                "-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}", "-i", "desktop"]
    inputs = []                                          # (indice d'entrée, volume)
    if mic:
        # horodatage par l'horloge du micro lui-même, et non au moment où ffmpeg le lit : pendant l'enregistrement de l'image,
        # ffmpeg lit le micro par paquets irréguliers, et l'heure de lecture faisait couper le son ~3 fois par seconde
        cmd += ["-f", "dshow", *queue_args(1024), "-rtbufsize", "16M", "-audio_buffer_size", "50", "-i", f"audio={mic}"]
        inputs.append((len(inputs) + 1, mic_gain))
    if port:
        # flux continu (les silences sont comblés à la source) : l'horodatage suit le nombre d'échantillons
        cmd += ["-f", "s16le", *queue_args(1024), "-ar", str(sys_rate), "-ac", "2", "-i", f"tcp://127.0.0.1:{port}?listen=1"]
        inputs.append((len(inputs) + 1, sys_gain))
    if inputs:
        # micro et son de l'ordinateur calés sur l'image : une petite dérive d'horloge est rattrapée en douceur
        parts = [f"[{i}:a]volume={g:g},aresample=48000:async=1000[a{i}]" for i, g in inputs]
        if len(inputs) == 2:
            parts.append("[a1][a2]amix=inputs=2:duration=longest:normalize=0[aout]")
            out = "[aout]"
        else:
            out = f"[a{inputs[0][0]}]"
        cmd += ["-filter_complex", ";".join(parts), "-map", "0:v", "-map", out, "-c:a", "aac", "-b:a", f"{audio_kbps}k"]
    # MP4 fragmenté, une image clé toutes les 2 s : lisible même si l'enregistrement est interrompu brutalement
    return cmd + [*video_out_args(enc, bool(dda), codec, quality, scaled_size(w, h, max_h)), "-g", str(fps * 2),
                  "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-flush_packets", "1", path]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Loopback(threading.Thread):
    """Son de l'ordinateur (WASAPI loopback, comme OBS) envoyé à ffmpeg par une connexion locale.
    Le périphérique est lu dans son propre format (souvent 48 ou 96 kHz, 2 à 8 canaux), ramené en stéréo. Windows n'envoie rien
    quand rien ne joue : le flux est alors complété par du silence, calé sur l'horloge, pour que le son reste continu et synchrone."""

    BEHIND = 0.12                                      # retard toléré avant de combler par du silence (s)

    def __init__(self, gain=1.0):
        super().__init__(daemon=True)
        self.gain, self.port = gain, free_port()
        self.ready, self.error = threading.Event(), None
        self.halt = threading.Event()
        self.sock = None
        self.rate = 48000
        self.channels = 2
        self.chunks = []
        self.lock = threading.Lock()
        self.t0 = None
        self.last = 0.0                                  # heure du dernier paquet reçu de Windows

    def mark_start(self):
        """Appelé juste avant de lancer ffmpeg : le son compte à partir d'ici (ffmpeg met un moment à ouvrir sa connexion)."""
        with self.lock:
            self.chunks.clear()
            self.t0 = time.perf_counter()

    def open(self):
        """Ouvre le périphérique (dans le thread appelant) : lève une exception s'il est indisponible."""
        import pyaudiowpatch as pa

        self.pa = pa.PyAudio()
        dev = self.pa.get_default_wasapi_loopback()
        self.rate, self.channels = int(dev["defaultSampleRate"]), max(1, int(dev["maxInputChannels"]))
        self.stream = self.pa.open(format=pa.paFloat32, channels=self.channels, rate=self.rate, input=True,
                                   input_device_index=dev["index"], frames_per_buffer=int(self.rate * 0.02),
                                   stream_callback=self._on_audio)
        log(f"son de l'ordinateur : {dev['name']} {self.rate} Hz {self.channels} canaux")

    def _on_audio(self, data, frames, _info, _status):
        with self.lock:
            self.chunks.append(data)
            self.last = time.perf_counter()
        return (None, 0)                                 # paContinue

    def _stereo(self, raw):
        import numpy as np

        x = np.frombuffer(raw, dtype=np.float32).reshape(-1, self.channels)
        if self.channels == 1:
            st = np.repeat(x, 2, axis=1)
        else:
            st = x[:, :2].copy()
            if self.channels >= 3:                       # centre (dialogues)
                st += 0.707 * x[:, 2:3]
            if self.channels >= 6:                       # arrière / côtés : 5.1 et 7.1
                for left, right in ((4, 5), (6, 7)):
                    if right < self.channels:
                        st[:, 0] += 0.5 * x[:, left]
                        st[:, 1] += 0.5 * x[:, right]
        return (np.clip(st * self.gain, -1.0, 1.0) * 32767).astype("<i2").tobytes()

    def run(self):
        try:
            self.open()
            self.ready.set()                             # ffmpeg peut démarrer avec le bon format
            for _ in range(100):                         # ffmpeg ouvre sa porte en quelques centaines de ms
                if self.halt.is_set():
                    return
                try:
                    self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=0.3)
                    break
                except OSError:
                    time.sleep(0.1)
            if self.sock is None:
                raise OSError("ffmpeg n'écoute pas")
            if self.t0 is None:
                self.mark_start()
            t0, sent = self.t0, 0
            while not self.halt.is_set():
                time.sleep(0.02)
                with self.lock:
                    chunks, self.chunks = self.chunks, []
                for raw in chunks:
                    out = self._stereo(raw)
                    self.sock.sendall(out)
                    sent += len(out) // 4
                now = time.perf_counter()
                due = int((now - t0) * self.rate)
                # silence seulement si Windows n'envoie vraiment plus rien : un simple retard (jeu qui charge le processeur,
                # horloge de la carte son un peu plus lente) ne doit pas glisser de trou au milieu du son
                if due - sent > self.BEHIND * self.rate and now - self.last > self.BEHIND:
                    gap = due - sent - int(0.04 * self.rate)
                    self.sock.sendall(bytes(gap * 4))
                    sent += gap
        except Exception as e:                           # ffmpeg qui se ferme, périphérique retiré…
            if not self.halt.is_set():
                self.error = str(e) or type(e).__name__
                log(f"son de l'ordinateur : {self.error}")
        finally:
            self.ready.set()
            self.close()
            try:
                self.stream.stop_stream()
                self.stream.close()
                self.pa.terminate()
            except Exception:
                pass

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
        saved = self.cfg["rec_mic"]
        mic = find_mic(saved, mics())
        if saved and not mic:                          # liste lue trop tôt (démarrage de Windows) : on la relit avant d'abandonner
            mic = find_mic(saved, mics(refresh=True))
        if saved and not mic:
            log(f"micro « {saved} » introuvable : enregistrement sans micro")
            self.notice = f"Micro « {saved} » introuvable : enregistré sans micro."
        elif saved and mic != saved:
            log(f"micro renommé par Windows : « {saved} » devient « {mic} »")
            self.cfg.set("rec_mic", mic)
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
        dda = dda_target(x, y, w, h) if detect_dda(enc) else None
        cmd = build_command(ff, enc, self.cfg["fps"], self.cfg["cursor"], x, y, w, h, path, mic=mic, mic_gain=self.cfg["rec_mic_gain"],
                            port=self.loop.port if self.loop else None, sys_gain=1.0,
                            sys_rate=self.loop.rate if self.loop else 48000, dda=dda, codec=self.cfg["rec_codec"],
                            quality=self.cfg["rec_quality"], max_h=self.cfg["rec_height"], audio_kbps=self.cfg["rec_audio_kbps"])
        log(f"enregistrement : {w}x{h} en ({x},{y}), {self.cfg['fps']} i/s, {enc}, "
            f"capture {'ddagrab écran ' + str(dda[0]) if dda else 'gdigrab'}, {self.cfg['rec_codec']} {self.cfg['rec_quality']} "
            f"{self.cfg['rec_height'] or 'origine'}, audio : {self.audio or 'aucun'}")
        if self.loop:
            self.loop.mark_start()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        if not _bind_to_app(self.proc):
            log("ffmpeg n'a pas pu être lié à Cadre (objet tâche)")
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
