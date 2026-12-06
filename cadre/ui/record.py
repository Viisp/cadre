"""Pendant l'enregistrement vidéo : un cadre vermillon autour de la zone (hors de l'image filmée) et une petite barre minuteur + Arrêter."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QPointF, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from .theme import C
from .widgets import button

_user32 = ctypes.windll.user32
_user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
WDA_EXCLUDEFROMCAPTURE = 0x11


def exclude_from_capture(widget):
    """Windows 10 (2004 et plus) : la fenêtre reste visible à l'écran mais n'apparaît ni dans une capture ni dans la vidéo."""
    try:
        return bool(_user32.SetWindowDisplayAffinity(int(widget.winId()), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


MARGIN = 3      # le cadre est dessiné à l'extérieur de la zone filmée : il n'apparaît jamais dans la vidéo


class RecordFrame(QWidget):
    def __init__(self, region):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setGeometry(region.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QPen(QColor(C.accent), 2))
        p.drawRect(1, 1, self.width() - 3, self.height() - 3)


class RecordBar(QFrame):
    stop_requested = Signal()
    annotate_requested = Signal()

    def __init__(self, elapsed):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("bar")
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._elapsed = elapsed
        self.finishing = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 6, 6)
        lay.setSpacing(10)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {C.accent}; font-size: 14px;")
        self.time = QLabel("00:00")
        self.time.setObjectName("mono")
        self.time.setMinimumWidth(48)
        self.info = QLabel("")
        self.info.setObjectName("faint")
        self.annot = button("Annoter", "secondary", compact=True, icon="pen")
        self.annot.setToolTip("Dessiner, écrire, surligner et zoomer pendant que tu filmes")
        self.annot.setFocusPolicy(Qt.NoFocus)
        self.annot.clicked.connect(self.annotate_requested.emit)
        self.stop = button("Arrêter", "primary", compact=True, icon="stop")
        self.stop.setFocusPolicy(Qt.NoFocus)
        self.stop.clicked.connect(self.stop_requested.emit)
        for w in (self.dot, self.time, self.info, self.annot, self.stop):
            lay.addWidget(w)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    @staticmethod
    def fmt(seconds):
        s = int(seconds)
        return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"

    def _tick(self):
        if self.finishing:
            return
        t = self._elapsed()
        self.time.setText(self.fmt(t))
        self.dot.setVisible(int(t * 2) % 2 == 0)        # le point clignote doucement : l'enregistrement tourne

    def set_annotating(self, on):
        self.annot.setText("Terminer l'annotation" if on else "Annoter")
        self.adjustSize()

    def set_info(self, text):
        self.info.setText(text)
        self.info.setVisible(bool(text))

    def set_finishing(self):
        self.finishing = True
        self.dot.setVisible(True)
        self.time.setText("Fin…")
        self.stop.setEnabled(False)

    def place(self, region):
        """En dessous de la zone si la place existe, sinon au-dessus, sinon à l'intérieur en haut (alors filmée)."""
        self.adjustSize()
        screen = QGuiApplication.screenAt(region.center()) or QGuiApplication.primaryScreen()
        g = screen.geometry()
        x = min(max(region.center().x() - self.width() // 2, g.left() + 4), g.right() - self.width() - 4)
        y = region.bottom() + MARGIN + 10
        if y + self.height() > g.bottom() - 4:
            y = region.top() - MARGIN - 10 - self.height()
        if y < g.top() + 4:
            y = region.top() + 10
        self.move(x, y)


_ = (QPointF, QRect)
