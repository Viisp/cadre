"""Fenêtre « Couper la vidéo » : aperçu, barre avec deux poignées (début, fin), export coupé ou vertical pour TikTok."""
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
try:                                                  # lecteur de Qt (image + son) ; sans lui, aperçu image par image via ffmpeg
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
except ImportError:
    QMediaPlayer = None
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import system
from ..config import ASSETS, log
from ..montage import Export, crop_box, video_size
from ..recorder import media_duration, video_frame
from . import icons
from .theme import C
from .widgets import Elided, Progress, Segmented, button, label


def fmt_time(s, tenths=False):
    s = max(0.0, s)
    m, sec = divmod(s, 60)
    return f"{int(m)}:{sec:04.1f}".replace(".", ",") if tenths else f"{int(m)}:{int(sec):02d}"


class Preview(QWidget):
    """Image en cours de la vidéo. En mode TikTok, un cadre 9:16 se déplace à la souris ; le reste est assombri."""
    box_moved = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 270)
        self.image = QImage()
        self.src_size = None          # taille réelle de la vidéo (pixels)
        self.center = [0.5, 0.5]      # centre du cadre TikTok, en fraction de l'image
        self.tiktok = False
        self._drag = None

    def set_frame(self, img):
        self.image = img
        self.update()

    def _target(self):
        w, h = self.src_size or (self.image.width(), self.image.height())
        if not w or not h:
            return QRectF()
        k = min(self.width() / w, self.height() / h)
        return QRectF((self.width() - w * k) / 2, (self.height() - h * k) / 2, w * k, h * k)

    def box(self):
        """Cadre 9:16 en pixels de la vidéo (x, y, w, h)."""
        sw, sh = self.src_size
        return crop_box(sw, sh, *self.center)

    def _box_rect(self, t):
        sw, sh = self.src_size
        x, y, w, h = self.box()
        k = t.width() / sw
        return QRectF(t.x() + x * k, t.y() + y * k, w * k, h * k)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#000000"))
        t = self._target()
        if not self.image.isNull() and not t.isEmpty():
            p.drawImage(t, self.image)
        if self.tiktok and self.src_size and not t.isEmpty():
            r = self._box_rect(t)
            shade = QPainterPath()
            shade.addRect(t)
            inner = QPainterPath()
            inner.addRect(r)
            p.fillPath(shade.subtracted(inner), QColor(0, 0, 0, 160))
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(C.accent), 2))
            p.drawRect(r.adjusted(1, 1, -1, -1))
            text = "Glisse pour choisir la zone"
            tw = p.fontMetrics().horizontalAdvance(text) + 20
            pill = QRectF(r.center().x() - tw / 2, r.y() + 10, tw, 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(pill, 13, 13)
            p.setPen(QColor(C.t1))
            p.drawText(pill, Qt.AlignCenter, text)

    def mousePressEvent(self, e):
        if self.tiktok and self.src_size and e.button() == Qt.LeftButton:
            self._drag = (e.position(), list(self.center))
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag:
            t = self._target()
            start, c0 = self._drag
            d = e.position() - start
            self.center = [min(1.0, max(0.0, c0[0] + d.x() / t.width())), min(1.0, max(0.0, c0[1] + d.y() / t.height()))]
            # recentrer la valeur sur la position réelle du cadre (bloqué au bord) : pas de « zone morte » au retour
            sw, sh = self.src_size
            x, y, w, h = self.box()
            self.center = [(x + w / 2) / sw, (y + h / 2) / sh]
            self._drag = (e.position(), list(self.center))
            self.update()
            self.box_moved.emit()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.OpenHandCursor if self.tiktok else Qt.ArrowCursor)

    def set_tiktok(self, on):
        self.tiktok = on
        self.setCursor(Qt.OpenHandCursor if on else Qt.ArrowCursor)
        self.update()


class TrimBar(QWidget):
    """Barre de temps : deux poignées (début, fin) et la tête de lecture. Clic sur la barre : aller à cet endroit."""
    range_changed = Signal(float, float)
    seek = Signal(float)
    PAD, HANDLE = 10, 12

    def __init__(self):
        super().__init__()
        self.setFixedHeight(46)
        self.setMouseTracking(True)
        self.duration = 0.0
        self.start = self.end = self.pos = 0.0
        self._drag = None

    def set_duration(self, d):
        self.duration = max(0.0, d)
        self.start, self.end = 0.0, self.duration
        self.update()

    def set_pos(self, t):
        self.pos = t
        self.update()

    def _x(self, t):
        return self.PAD + (self.width() - 2 * self.PAD) * (t / self.duration if self.duration else 0)

    def _t(self, x):
        return min(self.duration, max(0.0, (x - self.PAD) / max(1, self.width() - 2 * self.PAD) * self.duration))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        track = QRectF(self.PAD, 12, self.width() - 2 * self.PAD, h - 24)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.raised))
        p.drawRoundedRect(track, 6, 6)
        if not self.duration:
            return
        sx, ex = self._x(self.start), self._x(self.end)
        keep = QRectF(sx, track.y(), ex - sx, track.height())
        p.setBrush(QColor(242, 84, 45, 60))
        p.drawRect(keep)
        p.setPen(QPen(QColor(C.accent), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(keep.adjusted(1, 1, -1, -1), 4, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.accent))
        for x in (sx, ex):                                    # poignées
            p.drawRoundedRect(QRectF(x - self.HANDLE / 2, 6, self.HANDLE, h - 12), 4, 4)
            p.setBrush(QColor(C.on_accent))
            p.drawRect(QRectF(x - 1, h / 2 - 6, 2, 12))
            p.setBrush(QColor(C.accent))
        px = self._x(self.pos)                                # tête de lecture
        p.setBrush(QColor(C.t1))
        p.drawRoundedRect(QRectF(px - 1.5, 2, 3, h - 4), 1.5, 1.5)

    def _which(self, x):
        sx, ex = self._x(self.start), self._x(self.end)
        ds, de = abs(x - sx), abs(x - ex)
        if min(ds, de) <= self.HANDLE:
            return "start" if ds < de or (ds == de and x < sx) else "end"
        return "pos"

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.duration:
            return
        self._drag = self._which(e.position().x())
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if not self._drag:
            self.setCursor(Qt.SizeHorCursor if self.duration and self._which(x) != "pos" else Qt.PointingHandCursor)
            return
        t = self._t(x)
        gap = min(0.5, self.duration / 2)                     # au moins une demi-seconde gardée
        if self._drag == "start":
            self.start = min(t, self.end - gap)
            self.range_changed.emit(self.start, self.end)
            self.seek.emit(self.start)
        elif self._drag == "end":
            self.end = max(t, self.start + gap)
            self.range_changed.emit(self.start, self.end)
            self.seek.emit(self.end)
        else:
            self.seek.emit(t)
        self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None


class MontageWindow(QWidget):
    exported = Signal(str)

    def __init__(self, path):
        super().__init__(None, Qt.Window)
        self.path = path
        self.export = None
        self.setWindowTitle(f"Couper la vidéo · {Path(path).name}")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#root {{ background: {C.bg}; }}")
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(1000, 720)
        self.setMinimumSize(720, 560)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("Couper la vidéo", "h1"))
        head.addStretch()
        self.mode = Segmented([("full", "Original"), ("tiktok", "TikTok 9:16")], "full")
        self.mode_key = "full"
        self.mode.changed.connect(self._mode_changed)
        head.addWidget(self.mode)
        lay.addLayout(head)

        self.preview = Preview()
        lay.addWidget(self.preview, 1)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.play_btn = button("", "secondary", compact=True, icon="play")
        self.play_btn.setToolTip("Lire / pause (Espace)")
        self.play_btn.setFixedWidth(44)
        self.play_btn.clicked.connect(self.toggle_play)
        row.addWidget(self.play_btn)
        self.bar = TrimBar()
        self.bar.range_changed.connect(self._range_changed)
        self.bar.seek.connect(self._seek)
        row.addWidget(self.bar, 1)
        self.time_lbl = label("0:00 / 0:00", "mono")
        row.addWidget(self.time_lbl)
        lay.addLayout(row)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.keep_lbl = label("", "muted")
        foot.addWidget(self.keep_lbl)
        foot.addStretch()
        self.status = Elided("", "faint")
        foot.addWidget(self.status, 1)
        self.reveal_btn = button("", "ghost", compact=True, icon="folder")
        self.reveal_btn.setToolTip("Afficher dans le dossier")
        self.reveal_btn.hide()
        self.reveal_btn.clicked.connect(lambda: system.reveal(self.last))
        foot.addWidget(self.reveal_btn)
        self.export_btn = button("Exporter", "primary", icon="download")
        self.export_btn.clicked.connect(self.start_export)
        foot.addWidget(self.export_btn)
        lay.addLayout(foot)
        self.progress = Progress()
        self.progress.hide()
        lay.addWidget(self.progress)

        QShortcut(QKeySequence(Qt.Key_Space), self, self.toggle_play)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.close)

        self.player = None
        if QMediaPlayer is not None:
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.sink = QVideoSink(self)
            self.player.setVideoSink(self.sink)
            self.sink.videoFrameChanged.connect(self._frame)
            self._priming = True                      # lecture lancée puis mise en pause dès la première image : aperçu immédiat
            self.audio.setMuted(True)
            self.player.durationChanged.connect(self._duration)
            self.player.positionChanged.connect(self._position)
            self.player.playbackStateChanged.connect(self._state)
            self.player.errorOccurred.connect(lambda _e, msg: self._error(msg))
            self.player.setSource(QUrl.fromLocalFile(path))
        else:
            self.play_btn.hide()
            self._still_t = 0.0
            self._still = QTimer(self, singleShot=True, interval=120)
            self._still.timeout.connect(self._load_still)
            QTimer.singleShot(0, lambda: self._duration(int((media_duration(path) or 0) * 1000)))
        self.preview.src_size = video_size(path)
        self._update_keep()

    # ---------- lecture ----------
    def _duration(self, ms):
        self.bar.set_duration(ms / 1000)
        self._update_keep()
        self._update_time()
        if self.player is None:
            self._seek(0.0)
            return
        if self._priming:
            self.player.play()

    def _frame(self, f):
        if self._priming:
            self._priming = False
            self.player.pause()
            self.player.setPosition(0)
            self.audio.setMuted(False)
        self.preview.set_frame(f.toImage())

    def _position(self, ms):
        t = ms / 1000
        if self.player.playbackState() == QMediaPlayer.PlayingState and t >= self.bar.end:
            self.player.pause()
            t = self.bar.end
        self.bar.set_pos(t)
        self._update_time()

    def _state(self, st):
        self.play_btn.setIcon(icons.icon("pause" if st == QMediaPlayer.PlayingState else "play", C.t2))

    def toggle_play(self):
        if self.player is None:
            return
        self._priming = False
        self.audio.setMuted(False)
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
            return
        t = self.player.position() / 1000
        if t < self.bar.start or t >= self.bar.end - 0.05:     # relire depuis le début de la partie gardée
            self.player.setPosition(int(self.bar.start * 1000))
        self.player.play()

    def _seek(self, t):
        if self.player is None:
            self._still_t = t
            self.bar.set_pos(t)
            self._update_time()
            self._still.start()
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState and self.bar._drag in ("start", "end"):
            self.player.pause()
        self.player.setPosition(int(t * 1000))

    def _load_still(self):
        data = video_frame(self.path, self._still_t)
        img = QImage.fromData(data) if data else QImage()
        if not img.isNull():
            self.preview.set_frame(img)

    def _range_changed(self, *_):
        self._update_keep()

    def _update_time(self):
        self.time_lbl.setText(f"{fmt_time(self.bar.pos)} / {fmt_time(self.bar.duration)}")

    def _update_keep(self):
        if self.bar.duration:
            self.keep_lbl.setText(f"Gardé : {fmt_time(self.bar.start, True)} → {fmt_time(self.bar.end, True)}"
                                  f"  ({fmt_time(self.bar.end - self.bar.start, True)})")

    def _error(self, msg):
        log(f"montage : lecture impossible : {msg}")
        self.status.setText("Aperçu indisponible, l'export reste possible.")

    def _mode_changed(self, key):
        self.mode_key = key
        tiktok = key == "tiktok"
        if tiktok and not self.preview.src_size:
            self.preview.src_size = video_size(self.path) or (self.preview.image.width(), self.preview.image.height())
        self.preview.set_tiktok(tiktok and bool(self.preview.src_size and self.preview.src_size[0]))
        self.export_btn.setText("Exporter pour TikTok" if tiktok else "Exporter")

    # ---------- export ----------
    def start_export(self):
        if self.export is not None:                     # deuxième clic : annuler
            self.export.cancel()
            self._export_end("Export annulé.")
            return
        if not self.bar.duration:
            self.status.setText("La vidéo n'est pas encore chargée.")
            return
        if self.player is not None:
            self.player.pause()
        box = self.preview.box() if self.preview.tiktok else None
        self.export = Export(self.path, self.bar.start, self.bar.end, box)
        self.export.progress.connect(lambda v: self.progress.set_value(v * 100))
        self.export.done.connect(self._done)
        self.export.failed.connect(lambda m: self._export_end(f"Échec : {m}"))
        self.progress.set_value(0)
        self.progress.show()
        self.reveal_btn.hide()
        self.status.setText("Export en cours…")
        self.export_btn.setText("Annuler")
        self.export.run()

    def _done(self, path):
        self.last = path
        self._export_end(f"Enregistré : {Path(path).name}")
        self.reveal_btn.show()
        self.exported.emit(path)

    def _export_end(self, text):
        self.export = None
        self.progress.hide()
        self.status.setText(text)
        self._mode_changed(self.mode_key)

    def showEvent(self, e):
        super().showEvent(e)
        system.style_titlebar(int(self.winId()))

    def closeEvent(self, e):
        if self.export is not None:
            self.export.cancel()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        super().closeEvent(e)

