"""Caméra (webcam) à l'écran : une petite fenêtre toujours au-dessus, que l'on glisse et agrandit où l'on veut.
Elle est filmée avec l'écran (comme une source caméra dans OBS). Clic droit : miroir, fermer.
Sa place dans le film est notée à côté de la vidéo (<vidéo>.camera.json) pour le modèle vertical « Caméra + jeu »."""
from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget

from ..config import log
from .theme import C

GRIP = 16          # coin bas-droit : agrandir
MIN_W = 120


def cameras():
    """Noms des caméras branchées (Windows)."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
        return [d.description() for d in QMediaDevices.videoInputs()]
    except Exception as e:                                  # QtMultimedia absent ou sans pilote
        log(f"caméras illisibles : {e}")
        return []


class CameraWindow(QWidget):
    closed = Signal()

    def __init__(self, cfg):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.cfg = cfg
        self.setWindowTitle("Cadre - caméra")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setMinimumSize(MIN_W, 68)
        self.image = QImage()
        self.ratio = 16 / 9
        self.error = ""
        self._drag = None
        g = cfg["cam_geom"]
        if g and len(g) == 4:
            self.setGeometry(QRect(*g))
        else:
            from PySide6.QtGui import QGuiApplication
            s = QGuiApplication.primaryScreen().availableGeometry()
            self.setGeometry(s.right() - 340, s.bottom() - 220, 320, 180)
        self._open()

    # ---------- caméra ----------
    def _open(self):
        try:
            from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
        except ImportError as e:
            self._fail(f"Caméra indisponible ({e.name})")
            return
        devs = QMediaDevices.videoInputs()
        want = self.cfg["cam_device"]
        dev = next((d for d in devs if d.description() == want), None) or (devs[0] if devs else None)
        if dev is None:
            self.error = "Aucune caméra trouvée"
            return
        self.camera = QCamera(dev)
        fmts = [f for f in dev.videoFormats() if f.resolution().height() <= 1080]
        if fmts:              # la plus proche de 1280x720 à 30 i/s : nette sans charger le PC
            best = min(fmts, key=lambda f: (abs(f.resolution().height() - 720), -f.maxFrameRate()))
            self.camera.setCameraFormat(best)
            r = best.resolution()
            if r.height():
                self.ratio = r.width() / r.height()
        self.session = QMediaCaptureSession()
        self.sink = QVideoSink()
        self.session.setCamera(self.camera)
        self.session.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._frame)
        self.camera.errorOccurred.connect(lambda _e, msg: self._fail(msg))
        self.camera.start()
        log(f"caméra : {dev.description()}")

    def device_name(self):
        try:
            return self.camera.cameraDevice().description()
        except AttributeError:
            return ""

    def pause(self):
        """Pendant un film : ffmpeg prend la caméra (une webcam ne s'ouvre qu'une fois), la fenêtre disparaît de l'écran."""
        self.hide()
        try:
            self.camera.stop()
        except AttributeError:
            pass

    def resume(self):
        try:
            self.camera.start()
        except AttributeError:
            pass
        self.show()

    def _fail(self, msg):
        self.error = msg or "Caméra indisponible"
        log(f"caméra : {self.error}")
        self.update()

    def _frame(self, frame):
        img = frame.toImage()
        if not img.isNull():
            self.image = img.mirrored(True, False) if self.cfg["cam_mirror"] else img
            self.update()

    # ---------- dessin ----------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.rect()
        p.fillRect(r, QColor("#000000"))
        if not self.image.isNull():
            iw, ih = self.image.width(), self.image.height()
            k = max(r.width() / iw, r.height() / ih)             # remplit la fenêtre, sans bandes noires
            sw, sh = r.width() / k, r.height() / k
            p.drawImage(QRectF(r), self.image, QRectF((iw - sw) / 2, (ih - sh) / 2, sw, sh))
        else:
            p.setPen(QColor(C.t2))
            p.drawText(r, Qt.AlignCenter, self.error or "Caméra…")
        p.setPen(QPen(QColor(255, 255, 255, 230), 2))
        p.drawRect(QRectF(r).adjusted(1, 1, -1, -1))
        if self.underMouse():                                     # coin pour agrandir, seulement au survol
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            for d in (5, 9, 13):
                p.drawLine(r.right() - d, r.bottom() - 2, r.right() - 2, r.bottom() - d)

    # ---------- souris ----------
    def _in_grip(self, pos):
        return pos.x() >= self.width() - GRIP and pos.y() >= self.height() - GRIP

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            grip = self._in_grip(e.position().toPoint())
            self._drag = ("size" if grip else "move", e.globalPosition().toPoint(), self.geometry())

    def mouseMoveEvent(self, e):
        if not self._drag:
            self.setCursor(Qt.SizeFDiagCursor if self._in_grip(e.position().toPoint()) else Qt.SizeAllCursor)
            return
        kind, start, g = self._drag
        d = e.globalPosition().toPoint() - start
        if kind == "move":
            self.move(g.topLeft() + d)
        else:
            w = max(MIN_W, g.width() + d.x())
            self.resize(w, round(w / self.ratio))

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = None
            self._save()

    def wheelEvent(self, e):
        k = 1.08 if e.angleDelta().y() > 0 else 1 / 1.08
        c = self.geometry().center()
        w = max(MIN_W, round(self.width() * k))
        h = round(w / self.ratio)
        self.setGeometry(QRect(c.x() - w // 2, c.y() - h // 2, w, h))
        self._save()

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def contextMenuEvent(self, e):
        m = QMenu(self)
        mirror = m.addAction("Miroir")
        mirror.setCheckable(True)
        mirror.setChecked(self.cfg["cam_mirror"])
        shape = m.addAction("Format carré" if abs(self.ratio - 1) > 0.01 else "Format 16:9")
        m.addSeparator()
        close = m.addAction("Fermer la caméra")
        act = m.exec(e.globalPos())
        if act is mirror:
            self.cfg.set("cam_mirror", mirror.isChecked())
        elif act is shape:
            self.ratio = 1.0 if abs(self.ratio - 1) > 0.01 else 16 / 9
            self.resize(self.width(), round(self.width() / self.ratio))
            self._save()
        elif act is close:
            self.close()

    def _save(self):
        g = self.geometry()
        self.cfg.set("cam_geom", [g.x(), g.y(), g.width(), g.height()])

    def closeEvent(self, e):
        try:
            self.camera.stop()
        except AttributeError:
            pass
        self._save()
        self.closed.emit()
        super().closeEvent(e)
