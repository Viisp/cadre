"""Aperçu pendant l'enregistrement : une fenêtre (à la place de celle de Cadre, puis là où on l'a déplacée) qui montre ce qui est
enregistré (jeu, caméra, annotations) 20 à 30 fois par seconde, avec le chrono, le micro et le bouton Arrêter.
Elle n'apparaît jamais dans la vidéo (SetWindowDisplayAffinity), donc pas d'effet miroir.

L'image est lue par GDI dans un fil à part : rien ne passe par l'encodeur, l'enregistrement en 60 i/s n'est pas ralenti."""
import ctypes
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..config import log
from .theme import C
from .wave import Wave
from .widgets import button

FPS = 30             # aperçu envoyé par ffmpeg (avec la caméra)
GRAB_FPS = 20        # sans caméra : lecture directe de l'écran, plus coûteuse
MAX_W = 1280         # l'image est réduite à cette largeur avant d'arriver à l'écran

_gdi = ctypes.windll.gdi32
_user = ctypes.windll.user32
_gdi.CreateCompatibleDC.restype = wintypes.HDC
_gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi.CreateDIBSection.restype = wintypes.HBITMAP
_gdi.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                  wintypes.HANDLE, wintypes.DWORD]
_gdi.SelectObject.restype = wintypes.HGDIOBJ
_gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
                        ctypes.c_int, ctypes.c_int, wintypes.DWORD]
_gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi.DeleteDC.argtypes = [wintypes.HDC]
_user.GetDC.restype = wintypes.HDC
_user.GetDC.argtypes = [wintypes.HWND]
_user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
SRCCOPY = 0x00CC0020


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class Grabber(QObject):
    """Copie la zone filmée (pixels réels de l'écran) FPS fois par seconde et envoie une image réduite."""
    frame = Signal(QImage)

    def __init__(self, x, y, w, h):
        super().__init__()
        self.box = (x, y, w, h)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        x, y, w, h = self.box
        screen = _user.GetDC(None)
        mem = _gdi.CreateCompatibleDC(screen)
        bmi = _BMI(ctypes.sizeof(_BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = _gdi.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not bmp or not bits:
            log("aperçu : image impossible à préparer")
            _gdi.DeleteDC(mem)
            _user.ReleaseDC(None, screen)
            return
        old = _gdi.SelectObject(mem, bmp)
        tw = min(MAX_W, w)
        warned = False
        log(f"aperçu : lecture de l'écran {self.box}")
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                if _gdi.BitBlt(mem, 0, 0, w, h, screen, x, y, SRCCOPY):
                    data = ctypes.string_at(bits.value, w * h * 4)     # PySide6 veut des octets, pas une adresse
                    raw = QImage(data, w, h, w * 4, QImage.Format_RGB32)
                    self.frame.emit(raw.scaledToWidth(tw, Qt.SmoothTransformation) if tw < w else raw.copy())
                elif not warned:
                    warned = True
                    log(f"aperçu : BitBlt refusé ({ctypes.GetLastError()}) pour {self.box}")
                self._stop.wait(max(0.0, 1 / GRAB_FPS - (time.perf_counter() - t0)))
        except Exception as e:                          # sinon le fil meurt sans rien dire et l'aperçu reste vide
            log(f"aperçu : erreur {e!r}")
        finally:
            _gdi.SelectObject(mem, old)
            _gdi.DeleteObject(bmp)
            _gdi.DeleteDC(mem)
            _user.ReleaseDC(None, screen)


class _Screen(QWidget):
    """L'image, gardée dans ses proportions, sur fond noir."""

    def __init__(self, ratio):
        super().__init__()
        self.img = QImage()
        self.ratio = ratio
        self.setMinimumSize(240, 135)

    def show_frame(self, img):
        self.img = img
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0a0a0a"))
        w = self.width()
        h = round(w / self.ratio)
        if h > self.height():
            h = self.height()
            w = round(h * self.ratio)
        r = QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h)
        if self.img.isNull():
            p.setPen(QColor(C.t3))
            p.drawText(r, Qt.AlignCenter, "Aperçu…")
        else:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(r, self.img)


class PreviewWindow(QWidget):
    stop_requested = Signal()

    def __init__(self, box, elapsed, mic_level, cfg, recorder=None):
        super().__init__(None, Qt.Window)
        self.setWindowTitle("Cadre · aperçu de l'enregistrement")
        self.cfg = cfg
        self._elapsed = elapsed
        self.setStyleSheet(f"background: {C.bg};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        self.screen_view = _Screen(box[2] / max(1, box[3]))
        lay.addWidget(self.screen_view, 1)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {C.accent}; font-size: 12px;")
        self.time = QLabel("00:00")
        self.time.setStyleSheet(f"color: {C.t1}; font-family: Consolas, 'Cascadia Mono'; font-size: 18px; font-weight: 700;")
        self.wave = Wave(mic_level)
        self.stop = button("Arrêter", "primary", compact=True, icon="stop")
        self.stop.clicked.connect(self.stop_requested.emit)
        for w in (self.dot, self.time, self.wave):
            row.addWidget(w)
        row.addStretch()
        row.addWidget(self.stop)
        lay.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        # avec la caméra, ffmpeg envoie lui-même l'image finale (caméra comprise) ; sinon l'écran est lu directement
        self.recorder = recorder if recorder is not None and recorder.preview else None
        self.grabber = None
        if self.recorder:
            self.screen_view.ratio = self.recorder.preview[0] / self.recorder.preview[1]
            self.pull = QTimer(self)
            self.pull.setInterval(15)                 # prend chaque nouvelle image dès qu'elle arrive
            self.pull.timeout.connect(self._pull)
        else:
            self.grabber = Grabber(*box)
            self.grabber.frame.connect(self.screen_view.show_frame)

    def _pull(self):
        data = self.recorder.preview_frame
        if data is not None and data is not getattr(self, "_last", None):
            self._last = data
            pw, ph = self.recorder.preview
            self.screen_view.show_frame(QImage(data, pw, ph, pw * 4, QImage.Format_RGB32).copy())

    def _halt(self):
        if self.grabber:
            self.grabber.stop()
        else:
            self.pull.stop()
        self.timer.stop()
        self.wave.stop()

    def _tick(self):
        t = int(self._elapsed())
        self.time.setText(f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}")
        self.dot.setVisible(t % 2 == 0)

    def place(self, anchor):
        """À la place où Tom l'a laissée la dernière fois (si cet écran est toujours là), sinon sur la fenêtre de Cadre
        (anchor), sinon au centre de l'écran principal."""
        screens = [s.availableGeometry() for s in QGuiApplication.screens()]
        g = self.cfg["preview_geom"]
        if len(g) == 4 and any(f.intersects(QRect(*g)) for f in screens):
            self.setGeometry(QRect(*g))
            return
        if anchor is not None and not anchor.isEmpty():
            self.setGeometry(anchor)
            return
        f = QGuiApplication.primaryScreen().availableGeometry()
        w = min(800, f.width() - 80)
        h = round(w * 9 / 16) + 60
        self.setGeometry(f.center().x() - w // 2, f.center().y() - h // 2, w, h)

    def start(self):
        if self.grabber:
            self.grabber.start()
        else:
            self.pull.start()

    def dispose(self):
        self._halt()
        g = self.geometry()
        self.cfg.set("preview_geom", [g.x(), g.y(), g.width(), g.height()])
        self.hide()
        self.deleteLater()

    def closeEvent(self, e):                     # la croix : l'aperçu disparaît, l'enregistrement continue
        self._halt()
        g = self.geometry()
        self.cfg.set("preview_geom", [g.x(), g.y(), g.width(), g.height()])
        super().closeEvent(e)
