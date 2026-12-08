"""Fenêtre « Montage » (ouverte après chaque film) : aperçu, mini timeline avec ciseau, sous-titres automatiques
avec les styles de Tom, format TikTok 9:16, export."""
import copy
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPen, QShortcut)
try:                                                  # lecteur de Qt (image + son) ; sans lui, aperçu image par image via ffmpeg
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
except ImportError:
    QMediaPlayer = None
from PySide6.QtWidgets import (QAbstractItemView, QColorDialog, QHBoxLayout, QListWidget, QListWidgetItem, QSlider,
                               QVBoxLayout, QWidget)

from .. import subs, system
from ..config import ASSETS, log
from ..montage import Export, crop_box, video_size
from ..recorder import media_duration, video_frame
from . import icons
from .theme import C
from .widgets import Elided, Progress, Segmented, Select, Toggle, button, label

LOCAL_QSS = f"""
QListWidget {{ background: {C.surface}; border: 1px solid {C.line}; border-radius: 4px; padding: 4px; }}
QListWidget::item {{ padding: 6px 6px; border-radius: 3px; color: {C.t1}; }}
QListWidget::item:selected {{ background: {C.raised}; border: 1px solid {C.accent}; }}
QListWidget QLineEdit {{ background: {C.bg}; border: 1px solid {C.accent}; border-radius: 2px; padding: 2px 4px; }}
QSlider::groove:horizontal {{ height: 4px; background: {C.line2}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {C.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {C.t1}; width: 8px; margin: -7px 0; border-radius: 2px; }}
"""


def fmt_time(s, tenths=False):
    s = max(0.0, s)
    m, sec = divmod(s, 60)
    return f"{int(m)}:{sec:04.1f}".replace(".", ",") if tenths else f"{int(m)}:{int(sec):02d}"


# ====================================================================== aperçu
class Preview(QWidget):
    """Image en cours + sous-titres tels qu'ils sortiront. En mode TikTok, un cadre 9:16 se déplace à la souris.
    Glisser les sous-titres les déplace (pour toute la vidéo)."""
    box_moved = Signal()
    subs_moved = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 300)
        self.image = QImage()
        self.src_size = None          # taille réelle de la vidéo (pixels)
        self.center = [0.5, 0.5]      # centre du cadre TikTok, en fraction de l'image
        self.tiktok = False
        self.project = None
        self.show_subs = True
        self.t = 0.0
        self._drag = None
        self._sub_rect = QRectF()     # zone des sous-titres affichés, en coordonnées de la fenêtre
        self._cue = None
        self._emoji = {}
        self.apply_all = True
        self.setMouseTracking(True)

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

    def out_frame(self):
        """(rectangle de la vidéo finale dans la fenêtre, largeur, hauteur de la vidéo finale)."""
        t = self._target()
        if t.isEmpty() or not self.src_size:
            return QRectF(), 0, 0
        if self.tiktok:
            return self._box_rect(t), 1080, 1920
        return t, self.src_size[0], self.src_size[1]

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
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
            p.setPen(QPen(QColor(C.accent), 2))
            p.drawRect(r.adjusted(1, 1, -1, -1))
        self._sub_rect = QRectF()
        if self.show_subs and self.project and self.project.words:
            self._paint_subs(p)

    def _paint_subs(self, p):
        rect, W, H = self.out_frame()
        if rect.isEmpty():
            return
        pr = self.project
        cue = next((c for c in pr.cues() if c.start <= self.t < c.end), None)
        if cue is None or pr.is_removed(self.t):
            return
        placed, em, box = subs.layout(pr, cue, W, H, subs.qt_measure)
        self._cue = cue
        view = pr.cue_view(cue)
        st = view.st()
        k = rect.width() / W
        p.save()
        p.setClipRect(rect)
        p.translate(rect.x(), rect.y())
        p.scale(k, k)
        mode = st["mode"]
        act = subs.active_word(cue, pr.words, self.t)
        scale = subs.scale_for(W, H) * view.size
        if mode == "documentary":
            r, g, b, a = st["box"]
            p.fillRect(QRectF(*box), QColor(r, g, b, int(a * 255)))
        if mode == "one-word":
            placed = [placed[act]] if act < len(placed) else placed
        font = subs.qt_font((st["font"], st["weight"]))
        key = QColor(st["key"]) if st.get("key") else None
        stroke = st["stroke"] * scale
        cap = subs.cap_of(st["font"])
        for j, w in enumerate(placed):
            if mode == "underlined" and j == act:
                p.fillRect(QRectF(w.x, w.base + em * 0.12, w.w, st["bar"] * scale), QColor(st["accent"]))
            if mode == "box" and j == act:
                padx, pady = em * 0.1, em * 0.08
                p.fillRect(QRectF(w.x - padx, w.base - em * cap - pady, w.w + 2 * padx, em * cap + 2 * pady + em * 0.06),
                           QColor(st["accent"]))
            color = QColor(st["accent"]) if mode in ("karaoke", "pop") and j == act else QColor("#ffffff")
            if key is not None and j != act and subs.is_key(pr.words[w.i].t):
                color = QColor(key)
            if mode == "underlined" and j > act:
                color.setAlphaF(st["upcoming"])
            path = QPainterPath()
            path.addText(QPointF(0, 0), font, w.text)
            u = 100 / em                                   # 1 pixel de la vidéo, en unités du tracé
            p.save()
            p.translate(w.x, w.base)
            p.scale(em / 100, em / 100)
            if mode in ("one-word", "box") and not (mode == "box" and j == act):
                p.fillPath(path.translated(em * 0.05 * u, em * 0.05 * u), QColor(0, 0, 0, 150))
            if mode == "neon":
                glow = QColor(st["accent"])
                for width, alpha in ((em * 0.5, 40), (em * 0.3, 70), (em * 0.12, 160)) if j == act else ((em * 0.08, 110),):
                    glow.setAlpha(alpha)
                    p.strokePath(path, QPen(glow, width * u, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                if j != act:
                    color.setAlpha(210)
            elif stroke:
                p.strokePath(path, QPen(QColor(0, 0, 0, color.alpha()), stroke * u, Qt.SolidLine,
                                        Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, color)
            p.restore()
        for png, x, y, size, a, b in subs.emoji_items(pr, W, H, subs.qt_measure):
            if a <= self.t < b:
                img = self._emoji.get(png)
                if img is None:
                    img = self._emoji[png] = QImage(png)
                p.drawImage(QRectF(x, y, size, size), img)
        p.restore()
        bx, by, bw, bh = box
        self._sub_rect = QRectF(rect.x() + bx * k, rect.y() + by * k, bw * k, bh * k).adjusted(-8, -8, 8, 8)
        if self.underMouse() and not self._drag:
            p.setPen(QPen(QColor(255, 255, 255, 110), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self._sub_rect)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self._sub_rect.contains(e.position()):
            rect, W, H = self.out_frame()
            view = self.project.cue_view(self._cue)
            pos = view.pos or subs.default_pos(view.st(), W, H)
            self._drag = ("subs", e.position(), list(pos), self._cue)
            self.setCursor(Qt.ClosedHandCursor)
        elif self.tiktok and self.src_size:
            self._drag = ("box", e.position(), list(self.center))
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if not self._drag:
            over = self._sub_rect.contains(e.position())
            self.setCursor(Qt.OpenHandCursor if over or self.tiktok else Qt.ArrowCursor)
            self.setToolTip("Glisse pour déplacer les sous-titres" if over else "")
            self.update()
            return
        kind, start, c0 = self._drag[:3]
        d = e.position() - start
        if kind == "subs":
            rect, W, H = self.out_frame()
            pos = [min(0.95, max(0.05, c0[0] + d.x() / rect.width())),
                   min(0.97, max(0.03, c0[1] + d.y() / rect.height()))]
            if abs(pos[0] - 0.5) < 0.015:                     # aimant : bien centré
                pos[0] = 0.5
            if self.apply_all:
                self.project.set_all("pos", pos)
            else:
                self.project.set_cue(self._drag[3], "pos", pos)
            self.update()
            self.subs_moved.emit()
            return
        t = self._target()
        self.center = [min(1.0, max(0.0, c0[0] + d.x() / t.width())), min(1.0, max(0.0, c0[1] + d.y() / t.height()))]
        # recentrer la valeur sur la position réelle du cadre (bloqué au bord) : pas de « zone morte » au retour
        sw, sh = self.src_size
        x, y, w, h = self.box()
        self.center = [(x + w / 2) / sw, (y + h / 2) / sh]
        self._drag = (kind, e.position(), list(self.center))
        self.update()
        self.box_moved.emit()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.OpenHandCursor if self.tiktok else Qt.ArrowCursor)

    def leaveEvent(self, e):
        self.update()

    def set_tiktok(self, on):
        self.tiktok = on
        self.setCursor(Qt.OpenHandCursor if on else Qt.ArrowCursor)
        self.update()


# ====================================================================== mini timeline
class Timeline(QWidget):
    """Deux pistes : la vidéo (morceaux séparés par le ciseau, morceaux enlevés hachurés) et les sous-titres
    (blocs à glisser, bords à étirer). Molette : avancer ; Ctrl + molette : zoom."""
    seek = Signal(float)
    changed = Signal()            # sous-titres déplacés ou étirés
    selected = Signal(int)        # phrase choisie (indice), -1 = aucune
    seg_selected = Signal()
    RULER, TRACK_V, TRACK_S, GAP, PAD = 18, 34, 34, 6, 8

    def __init__(self):
        super().__init__()
        self.setFixedHeight(self.RULER + self.TRACK_V + self.TRACK_S + 2 * self.GAP + 6)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.duration = 0.0
        self.pos = 0.0
        self.project = None
        self.cues = []
        self.sel_cue = -1
        self.sel_seg = None
        self.view0, self.view_len = 0.0, 0.0
        self._drag = None

    def set_duration(self, d):
        self.duration = max(0.0, d)
        self.view0, self.view_len = 0.0, min(self.duration, 60.0) or self.duration
        self.update()

    def set_pos(self, t, follow=False):
        self.pos = t
        if follow and self.view_len and not (self.view0 <= t <= self.view0 + self.view_len):
            self.view0 = min(max(0.0, t - self.view_len * 0.1), max(0.0, self.duration - self.view_len))
        self.update()

    # coordonnées
    def _x(self, t):
        return self.PAD + (self.width() - 2 * self.PAD) * ((t - self.view0) / self.view_len if self.view_len else 0)

    def _t(self, x):
        v = self.view0 + (x - self.PAD) / max(1, self.width() - 2 * self.PAD) * self.view_len
        return min(self.duration, max(0.0, v))

    def _rows(self):
        yv = self.RULER + self.GAP
        ys = yv + self.TRACK_V + self.GAP
        return QRectF(self.PAD, yv, self.width() - 2 * self.PAD, self.TRACK_V), \
            QRectF(self.PAD, ys, self.width() - 2 * self.PAD, self.TRACK_S)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rv, rs = self._rows()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.surface))
        p.drawRoundedRect(rv, 3, 3)
        p.drawRoundedRect(rs, 3, 3)
        if not self.duration:
            return
        p.setClipRect(QRectF(self.PAD, 0, self.width() - 2 * self.PAD, self.height()))
        # règle
        step = next(s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1e9) if self.view_len / s <= 12)
        p.setPen(QColor(C.t3))
        f = p.font()
        f.setPixelSize(10)
        p.setFont(f)
        t = (int(self.view0 / step)) * step
        while t <= self.view0 + self.view_len:
            x = self._x(t)
            p.drawLine(QPointF(x, self.RULER - 5), QPointF(x, self.RULER))
            p.drawText(QPointF(x + 3, self.RULER - 6), fmt_time(t))
            t += step
        # piste vidéo
        if self.project:
            for a, b, removed in self.project.segments(self.duration):
                r = QRectF(self._x(a) + 1, rv.y() + 2, self._x(b) - self._x(a) - 2, rv.height() - 4)
                if removed:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QBrush(QColor(C.line2), Qt.BDiagPattern))
                    p.drawRoundedRect(r, 2, 2)
                else:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(242, 84, 45, 70))
                    p.drawRoundedRect(r, 2, 2)
                if self.sel_seg and abs(self.sel_seg[0] - a) < 1e-6 and abs(self.sel_seg[1] - b) < 1e-6:
                    p.setPen(QPen(QColor(C.accent), 2))
                    p.setBrush(Qt.NoBrush)
                    p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 2, 2)
            p.setPen(QPen(QColor(C.t1), 2))
            for s in self.project.splits:
                x = self._x(s)
                p.drawLine(QPointF(x, rv.y()), QPointF(x, rv.bottom()))
        # piste sous-titres
        f.setPixelSize(11)
        p.setFont(f)
        for n, c in enumerate(self.cues):
            r = QRectF(self._x(c.start), rs.y() + 3, max(3.0, self._x(c.end) - self._x(c.start) - 1), rs.height() - 6)
            if r.right() < 0 or r.left() > self.width():
                continue
            p.setPen(QPen(QColor(C.accent), 1.5) if n == self.sel_cue else Qt.NoPen)
            p.setBrush(QColor(C.hover) if n != self.sel_cue else QColor(C.raised))
            p.drawRoundedRect(r, 2, 2)
            if r.width() > 18:
                text = " ".join(self.project.words[i].t for i in c.words)
                p.setPen(QColor(C.t1))
                p.drawText(r.adjusted(5, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           p.fontMetrics().elidedText(text, Qt.ElideRight, int(r.width() - 9)))
        # tête de lecture
        x = self._x(self.pos)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C.t1))
        p.drawRoundedRect(QRectF(x - 1.5, 2, 3, self.height() - 4), 1.5, 1.5)

    def _cue_at(self, pos):
        rv, rs = self._rows()
        if not rs.adjusted(0, -2, 0, 2).contains(pos):
            return -1, None
        for n, c in enumerate(self.cues):
            x0, x1 = self._x(c.start), self._x(c.end)
            if x0 - 5 <= pos.x() <= x1 + 5:
                edge = "l" if abs(pos.x() - x0) <= 6 else "r" if abs(pos.x() - x1) <= 6 else "m"
                return n, edge
        return -1, None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or not self.duration:
            return
        pos = e.position()
        rv, rs = self._rows()
        n, edge = self._cue_at(pos)
        if n >= 0:
            c = self.cues[n]
            self.sel_cue = n
            self.selected.emit(n)
            self._drag = ("cue", edge, pos.x(), copy.deepcopy(self.project.words), list(c.words), c.start, c.end)
            self.update()
            return
        if rv.contains(pos) and self.project:
            t = self._t(pos.x())
            for a, b, _r in self.project.segments(self.duration):
                if a <= t < b:
                    self.sel_seg = (a, b)
                    self.seg_selected.emit()
            self._drag = ("seek",)
            self.seek.emit(t)
            self.update()
            return
        self._drag = ("seek",)
        self.seek.emit(self._t(pos.x()))

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            n, edge = self._cue_at(pos)
            self.setCursor(Qt.SizeHorCursor if edge in ("l", "r") else Qt.OpenHandCursor if edge == "m"
                           else Qt.PointingHandCursor)
            return
        if self._drag[0] == "seek":
            self.seek.emit(self._t(pos.x()))
            return
        _k, edge, x0, snap, idx, a, b = self._drag
        dt = (pos.x() - x0) / max(1, self.width() - 2 * self.PAD) * self.view_len
        self.project.words = copy.deepcopy(snap)
        cue = subs.Cue(idx, a, b)
        if edge == "m":
            self.project.shift(cue, dt, 0.0, self.duration)
        elif edge == "l":
            self.project.retime(cue, min(max(0.0, a + dt), b - 0.1), b)
        else:
            self.project.retime(cue, a, max(min(self.duration, b + dt), a + 0.1))
        self.changed.emit()

    def mouseReleaseEvent(self, e):
        was_cue = bool(self._drag and self._drag[0] == "cue")
        self._drag = None
        if was_cue:
            self.changed.emit()

    def mouseDoubleClickEvent(self, e):
        n, _ = self._cue_at(e.position())
        if n >= 0:
            self.selected.emit(-2 - n)         # double-clic : corriger le texte (voir MontageWindow._cue_clicked)

    def wheelEvent(self, e):
        if not self.duration:
            return
        d = e.angleDelta().y() / 120
        if e.modifiers() & Qt.ControlModifier:
            t = self._t(e.position().x())
            self.view_len = min(self.duration, max(3.0, self.view_len * (0.8 ** d)))
            self.view0 = t - (e.position().x() - self.PAD) / max(1, self.width() - 2 * self.PAD) * self.view_len
        else:
            self.view0 -= d * self.view_len * 0.15
        self.view0 = min(max(0.0, self.view0), max(0.0, self.duration - self.view_len))
        self.update()


# ====================================================================== fenêtre
class MontageWindow(QWidget):
    exported = Signal(str)
    open_requested = Signal(str)      # « Ouvrir une autre vidéo »

    def __init__(self, path):
        super().__init__(None, Qt.Window)
        self.path = path
        self.export = None
        self.transcriber = None
        self.last = None
        self.project = subs.Project.load(path) or subs.Project()
        self.setWindowTitle(f"Montage · {Path(path).name}")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#root {{ background: {C.bg}; }}" + LOCAL_QSS)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.resize(1200, 800)
        self.setMinimumSize(900, 620)
        self._save_timer = QTimer(self, singleShot=True, interval=700)
        self._save_timer.timeout.connect(self._save)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Montage", "h1"))
        head.addStretch()
        other = button("Ouvrir une vidéo", "secondary", compact=True, icon="folder")
        other.setToolTip("Monter une autre vidéo de ton PC")
        other.clicked.connect(self._open_other)
        head.addWidget(other)
        self.mode = Segmented([("full", "Original"), ("tiktok", "TikTok 9:16")], "full")
        self.mode_key = "full"
        self.mode.changed.connect(self._mode_changed)
        head.addWidget(self.mode)
        lay.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.preview = Preview()
        self.preview.project = self.project
        self.preview.subs_moved.connect(self._touched)
        body.addWidget(self.preview, 1)
        body.addWidget(self._side())
        lay.addLayout(body, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.play_btn = button("", "secondary", compact=True, icon="play")
        self.play_btn.setToolTip("Lire / pause (Espace)")
        self.play_btn.setFixedWidth(44)
        self.play_btn.clicked.connect(self.toggle_play)
        row.addWidget(self.play_btn)
        cut = button("Couper ici", "secondary", compact=True, icon="scissors")
        cut.setToolTip("Coupe la vidéo à la tête de lecture (S)")
        cut.clicked.connect(self.split_here)
        row.addWidget(cut)
        self.remove_btn = button("Enlever ce morceau", "secondary", compact=True, icon="trash")
        self.remove_btn.setToolTip("Enlève (ou remet) le morceau choisi sur la timeline (Suppr)")
        self.remove_btn.clicked.connect(self.toggle_segment)
        self.remove_btn.setEnabled(False)
        row.addWidget(self.remove_btn)
        row.addStretch()
        row.addWidget(label("Molette : avancer · Ctrl + molette : zoom", "faint"))
        self.time_lbl = label("0:00 / 0:00", "mono")
        row.addWidget(self.time_lbl)
        lay.addLayout(row)

        self.bar = Timeline()
        self.bar.project = self.project
        self.bar.seek.connect(self._seek)
        self.bar.changed.connect(self._timeline_changed)
        self.bar.selected.connect(self._cue_clicked)
        self.bar.seg_selected.connect(self._seg_selected)
        lay.addWidget(self.bar)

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
        self.srt_btn = button("Fichier .srt", "secondary", icon="file")
        self.srt_btn.setToolTip("Enregistre les sous-titres dans un fichier à part, à côté de la vidéo")
        self.srt_btn.clicked.connect(self.save_srt)
        foot.addWidget(self.srt_btn)
        self.export_btn = button("Exporter", "primary", icon="download")
        self.export_btn.clicked.connect(self.start_export)
        foot.addWidget(self.export_btn)
        lay.addLayout(foot)
        self.progress = Progress()
        self.progress.hide()
        lay.addWidget(self.progress)

        QShortcut(QKeySequence.Undo, self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo)
        QShortcut(QKeySequence(Qt.Key_Space), self, self.toggle_play)
        QShortcut(QKeySequence(Qt.Key_S), self, self.split_here)
        QShortcut(QKeySequence(Qt.Key_Delete), self, self.toggle_segment)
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
        from .glass import GlassButton
        for b in self.findChildren(GlassButton):           # « règle anti-IA » de Tom : coins presque droits
            b.setProperty("radius", 5)
        self.preview.src_size = video_size(path)
        self._undo, self._redo, self._last_push = [self.project.snapshot()], [], 0.0
        self._refresh_subs()

    def _open_other(self):
        from .pages import pick_video
        path = pick_video(self, str(Path(self.path).parent))
        if path:
            self.open_requested.emit(path)

    # ---------- panneau des sous-titres ----------
    def _side(self):
        side = QWidget()
        side.setFixedWidth(320)
        v = QVBoxLayout(side)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(label("Sous-titres", "h2"))
        top.addStretch()
        self.show_toggle = Toggle(True)
        self.show_toggle.setToolTip("Mettre les sous-titres dans la vidéo exportée")
        self.show_toggle.toggled.connect(self._show_changed)
        top.addWidget(self.show_toggle)
        v.addLayout(top)
        self.gen_btn = button("Créer les sous-titres", "primary", icon="text")
        self.gen_btn.setToolTip("Écoute la vidéo et écrit ce qui est dit, sur ce PC (aucun envoi sur internet)")
        self.gen_btn.clicked.connect(self.generate)
        v.addWidget(self.gen_btn)
        self.sub_status = Elided("", "faint")
        v.addWidget(self.sub_status)
        self.sub_progress = Progress()
        self.sub_progress.hide()
        v.addWidget(self.sub_progress)

        ra = QHBoxLayout()
        ra.addWidget(label("Appliquer à toutes les phrases", "muted"))
        ra.addStretch()
        self.all_toggle = Toggle(True)
        self.all_toggle.setToolTip("Activé : les réglages changent toutes les phrases. Désactivé : seulement la phrase choisie.")
        self.all_toggle.toggled.connect(self._all_changed)
        ra.addWidget(self.all_toggle)
        v.addLayout(ra)
        v.addWidget(label("Style", "muted"))
        self.style_sel = Select([(s["label"], k) for k, s in subs.STYLES.items()], self.project.style, 320)
        self.style_sel.currentIndexChanged.connect(self._style_changed)
        v.addWidget(self.style_sel)
        r = QHBoxLayout()
        r.addWidget(label("Taille", "muted"))
        self.size_sl = QSlider(Qt.Horizontal)
        self.size_sl.setRange(60, 160)
        self.size_sl.setValue(int(self.project.size * 100))
        self.size_sl.valueChanged.connect(self._size_changed)
        r.addWidget(self.size_sl, 1)
        self.color_btn = button("", "ghost", compact=True)
        self.color_btn.setFixedSize(30, 30)
        self.color_btn.setToolTip("Couleur du mot en cours")
        self.color_btn.clicked.connect(self._pick_color)
        r.addWidget(self.color_btn)
        v.addLayout(r)
        self.font_sel = Select([("Police du style", "")] + [(f["label"], k) for k, f in subs.FONT_SET.items()],
                               self.project.font, 320)
        self.font_sel.setToolTip("Police")
        self.font_sel.currentIndexChanged.connect(lambda: self._set("font", self.font_sel.currentData()))
        v.addWidget(self.font_sel)
        self.case_sel = Select([(t, k) for k, t in subs.CASES.items()], self.project.case, 320)
        self.case_sel.setToolTip("Majuscules")
        self.case_sel.currentIndexChanged.connect(self._case_changed)
        v.addWidget(self.case_sel)
        re_ = QHBoxLayout()
        re_.addWidget(label("Émojis automatiques", "muted"))
        re_.addStretch()
        self.emoji_toggle = Toggle(self.project.emoji)
        self.emoji_toggle.setToolTip("Un émoji au-dessus de la phrase quand un mot clé est dit (argent, feu, voiture…)")
        self.emoji_toggle.toggled.connect(self._emoji_changed)
        re_.addWidget(self.emoji_toggle)
        v.addLayout(re_)

        v.addWidget(label("Double-clic sur une phrase pour la corriger", "faint"))
        self.list = QListWidget()
        self.list.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.list.itemChanged.connect(self._item_edited)
        self.list.currentRowChanged.connect(self._row_changed)
        v.addWidget(self.list, 1)
        self.apply_btn = button("", "secondary", compact=True)
        self.apply_btn.setToolTip("Fait la même correction partout dans la vidéo")
        self.apply_btn.clicked.connect(self._apply_all)
        self.apply_btn.hide()
        v.addWidget(self.apply_btn)
        r2 = QHBoxLayout()
        add = button("Ajouter", "ghost", compact=True, icon="text")
        add.setToolTip("Ajoute une phrase à la tête de lecture")
        add.clicked.connect(self._add_cue)
        r2.addWidget(add)
        rm = button("Supprimer la phrase", "ghost", compact=True, icon="trash")
        rm.clicked.connect(self._remove_cue)
        r2.addWidget(rm)
        r2.addStretch()
        v.addLayout(r2)
        self._update_color_btn()
        return side

    def _refresh_subs(self, keep_row=True):
        """Recalcule les phrases (à partir des mots) et met à jour la liste, la timeline et l'aperçu."""
        cues = self.project.cues()
        self.bar.cues = cues
        row = self.list.currentRow() if keep_row else -1
        self.list.blockSignals(True)
        self.list.clear()
        for c in cues:
            it = QListWidgetItem(" ".join(self.project.words[i].t for i in c.words))
            it.setToolTip(f"{fmt_time(c.start, True)} → {fmt_time(c.end, True)}")
            it.setFlags(it.flags() | Qt.ItemIsEditable)
            self.list.addItem(it)
        if 0 <= row < len(cues):
            self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self.bar.sel_cue = min(self.bar.sel_cue, len(cues) - 1)
        has = bool(self.project.words)
        self.gen_btn.setText("Refaire les sous-titres" if has else "Créer les sous-titres")
        self.srt_btn.setEnabled(has)
        self.bar.update()
        self.preview.update()
        self._update_keep()

    def _touched(self):
        """Après chaque modification : sauvegarde différée et point d'annulation (une série rapide, comme un
        glisser, ne compte qu'une fois)."""
        self._save_timer.start()
        snap = self.project.snapshot()
        if snap == self._undo[-1]:
            return
        now = time.monotonic()
        if now - self._last_push < 0.6 and len(self._undo) > 1:
            self._undo[-1] = snap
        else:
            self._undo.append(snap)
            del self._undo[:-200]
        self._last_push = now
        self._redo.clear()

    def undo(self):
        if len(self._undo) > 1:
            self._redo.append(self._undo.pop())
            self._restore(self._undo[-1])

    def redo(self):
        if self._redo:
            self._undo.append(self._redo.pop())
            self._restore(self._undo[-1])

    def _restore(self, snap):
        self.project.restore(snap)
        self._last_push = 0.0
        self._sync_controls()
        self.apply_btn.hide()
        self.bar.sel_seg = None
        self._seg_selected()
        self._refresh_subs()
        self._save_timer.start()

    def _save(self):
        if self.project.words or self.project.splits or self.project.removed:
            try:
                self.project.save(self.path)
            except OSError as e:
                log(f"montage : sauvegarde impossible : {e}")

    def generate(self):
        if self.transcriber is not None:
            self.transcriber.cancel()
            self._gen_end("Annulé.")
            return
        if self.project.words and not getattr(self, "_redo_ok", False):
            self._redo_ok = True
            self.sub_status.setText("Clique encore pour tout réécrire (tes corrections seront perdues).")
            QTimer.singleShot(5000, lambda: setattr(self, "_redo_ok", False))
            return
        self._redo_ok = False
        from ..transcribe import Transcriber         # faster-whisper chargé seulement quand on s'en sert
        self.transcriber = Transcriber(self.path)
        self.transcriber.step.connect(self._gen_step)
        self.transcriber.done.connect(self._gen_done)
        self.transcriber.failed.connect(lambda m: self._gen_end(f"Échec : {m}"))
        self.sub_progress.set_value(None, True)
        self.sub_progress.show()
        self.gen_btn.setText("Annuler")
        self.transcriber.run()

    def _gen_step(self, text, v):
        self.sub_status.setText(text)
        self.sub_progress.set_value(v * 100 if v >= 0 else None, v < 0)

    def _gen_done(self, words, device):
        self.project.words = words
        self._gen_end(f"{len(words)} mots trouvés (calcul : {device}).")
        self._refresh_subs(False)
        self._touched()

    def _gen_end(self, text):
        self.transcriber = None
        self.sub_progress.hide()
        self.sub_status.setText(text)
        self._refresh_subs()

    # réglages : toute la vidéo (« Appliquer à toutes ») ou seulement la phrase choisie, comme CapCut
    def _sel_cue(self):
        cues = self.bar.cues
        return cues[self.bar.sel_cue] if 0 <= self.bar.sel_cue < len(cues) else None

    def _cur_view(self):
        cue = None if self.all_toggle.isChecked() else self._sel_cue()
        return self.project.cue_view(cue) if cue else self.project

    def _set(self, key, value):
        if self.all_toggle.isChecked():
            self.project.set_all(key, value)
        else:
            cue = self._sel_cue()
            if cue is None:
                self.sub_status.setText("Choisis d'abord une phrase (dans la liste ou sur la timeline).")
                self._sync_controls()
                return
            self.project.set_cue(cue, key, value)
        self._update_color_btn()
        self._refresh_subs()
        self._touched()

    def _sync_controls(self):
        v = self._cur_view()
        for w, val in ((self.style_sel, v.style), (self.case_sel, v.case), (self.font_sel, v.font)):
            w.blockSignals(True)
            w.set_data(val)
            w.blockSignals(False)
        self.size_sl.blockSignals(True)
        self.size_sl.setValue(int(v.size * 100))
        self.size_sl.blockSignals(False)
        self._update_color_btn()
        self.emoji_toggle.blockSignals(True)
        self.emoji_toggle.setChecked(self.project.emoji)
        self.emoji_toggle.blockSignals(False)

    def _emoji_changed(self, on):
        self.project.emoji = on
        self.preview.update()
        self._touched()

    def _all_changed(self, on):
        self.preview.apply_all = on
        self._sync_controls()

    def _style_changed(self):
        self._set("style", self.style_sel.currentData())

    def _size_changed(self, v):
        self._set("size", v / 100)

    def _case_changed(self):
        self._set("case", self.case_sel.currentData())

    def _pick_color(self):
        c = QColorDialog.getColor(QColor(self._cur_view().st()["accent"]), self, "Couleur du mot en cours")
        if c.isValid():
            self._set("accent", c.name())

    def _update_color_btn(self):
        self.color_btn.setStyleSheet(f"background: {self._cur_view().st()['accent']}; border-radius: 4px;")

    def _show_changed(self, on):
        self.preview.show_subs = on
        self.preview.update()

    def _item_edited(self, item):
        row = self.list.row(item)
        cues = self.project.cues()
        if 0 <= row < len(cues):
            old = [self.project.words[i].t for i in cues[row].words]
            new = item.text().split()
            self._pending = None
            if len(old) == len(new):                 # un mot corrigé : proposer la même correction partout
                for a, b in zip(old, new):
                    if subs.norm(a) != subs.norm(b) and subs.norm(a):
                        n = self.project.count(a, set(cues[row].words))
                        if n:
                            self._pending = (a, b)
                            self.apply_btn.setText(f"Appliquer à tous : « {a.strip(subs.PUNCT)} » → "
                                                   f"« {b.strip(subs.PUNCT)} » ({n} autre{'s' if n > 1 else ''})")
                        break
            self.apply_btn.setVisible(bool(self._pending))
            self.project.set_text(cues[row], item.text())
            QTimer.singleShot(0, self._refresh_subs)
            self._touched()

    def _apply_all(self):
        if getattr(self, "_pending", None):
            n = self.project.replace_all(*self._pending)
            self.sub_status.setText(f"{n} mot{'s' if n > 1 else ''} corrigé{'s' if n > 1 else ''}.")
            self._pending = None
            self.apply_btn.hide()
            self._refresh_subs()
            self._touched()

    def _row_changed(self, row):
        cues = self.bar.cues
        if 0 <= row < len(cues):
            self.bar.sel_cue = row
            self.bar.set_pos(cues[row].start, follow=True)
            self._seek(cues[row].start + 0.01)
            if not self.all_toggle.isChecked():
                self._sync_controls()

    def _cue_clicked(self, n):
        if n <= -2:                                   # double-clic sur la timeline : corriger
            n = -2 - n
            self.list.setCurrentRow(n)
            self.list.editItem(self.list.item(n))
            return
        self.list.blockSignals(True)
        self.list.setCurrentRow(n)
        self.list.blockSignals(False)
        if not self.all_toggle.isChecked():
            self._sync_controls()

    def _timeline_changed(self):
        self.bar.cues = self.project.cues()
        self.bar.update()
        self.preview.update()
        if not self.bar._drag:
            self._refresh_subs()
        self._touched()

    def _add_cue(self):
        self.project.add(self.bar.pos)
        self._refresh_subs(False)
        for n, c in enumerate(self.bar.cues):
            if c.start <= self.bar.pos + 0.01 < c.end:
                self.list.setCurrentRow(n)
                self.list.editItem(self.list.item(n))
        self._touched()

    def _remove_cue(self):
        row = self.list.currentRow()
        cues = self.project.cues()
        if 0 <= row < len(cues):
            self.project.set_text(cues[row], "")
            self._refresh_subs()
            self._touched()

    # ---------- ciseau ----------
    def split_here(self):
        if not self.bar.duration:
            return
        self.project.split(self.bar.pos, self.bar.duration)
        self.bar.sel_seg = next(((a, b) for a, b, _r in self.project.segments(self.bar.duration)
                                 if a <= self.bar.pos < b), None)
        self._seg_selected()
        self.bar.update()
        self._touched()

    def _seg_selected(self):
        sel = self.bar.sel_seg
        self.remove_btn.setEnabled(bool(sel))
        if sel:
            self.remove_btn.setText("Remettre ce morceau" if self.project.is_removed((sel[0] + sel[1]) / 2)
                                    else "Enlever ce morceau")

    def toggle_segment(self):
        sel = self.bar.sel_seg
        if not sel:
            return
        if not self.project.is_removed((sel[0] + sel[1]) / 2) and len(self.project.keep(self.bar.duration)) == 1 \
                and self.project.keep(self.bar.duration)[0] == (sel[0], sel[1]):
            self.status.setText("Il faut garder au moins un morceau.")
            return
        self.project.toggle(*sel)
        self._seg_selected()
        self.bar.update()
        self.preview.update()
        self._update_keep()
        self._touched()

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
        self._tick(self.player.position() / 1000)

    def _tick(self, t):
        playing = self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState
        if playing:
            for a, b in self.project.removed:                  # lecture : on saute les morceaux enlevés
                if a <= t < b - 0.02:
                    if b >= self.bar.duration - 0.05:
                        self.player.pause()
                    else:
                        self.player.setPosition(int(b * 1000) + 1)
                    return
        self.preview.t = t
        self.preview.update()
        self.bar.set_pos(t, follow=playing)
        self._update_time()

    def _position(self, ms):
        self._tick(ms / 1000)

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
        if self.bar.pos >= self.bar.duration - 0.05:
            self.player.setPosition(0)
        self.player.play()

    def _seek(self, t):
        self.preview.t = t
        if self.player is None:
            self._still_t = t
            self.bar.set_pos(t)
            self._update_time()
            self._still.start()
            return
        self.player.setPosition(int(t * 1000))
        self.bar.set_pos(t)
        self._update_time()

    def _load_still(self):
        data = video_frame(self.path, self._still_t)
        img = QImage.fromData(data) if data else QImage()
        if not img.isNull():
            self.preview.set_frame(img)

    def _update_time(self):
        self.time_lbl.setText(f"{fmt_time(self.bar.pos)} / {fmt_time(self.bar.duration)}")

    def _update_keep(self):
        if self.bar.duration:
            total = sum(b - a for a, b in self.project.keep(self.bar.duration))
            self.keep_lbl.setText(f"Durée finale : {fmt_time(total, True)}")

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
    def save_srt(self):
        if not self.project.words or not self.bar.duration:
            return
        p = Path(self.path)
        dst = p.with_name(p.stem + ".srt")
        try:
            dst.write_text(subs.to_srt(self.project, self.project.keep(self.bar.duration)), encoding="utf-8-sig")
        except OSError as e:
            self.status.setText(f"Échec : {e}")
            return
        self.last = str(dst)
        self.status.setText(f"Enregistré : {dst.name}")
        self.reveal_btn.show()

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
        keep = self.project.keep(self.bar.duration)
        box = self.preview.box() if self.preview.tiktok else None
        ass, overlays = None, []
        if self.preview.show_subs and self.project.words:
            w, h = (1080, 1920) if box else (self.preview.src_size or (0, 0))
            if w and h:
                ass = subs.to_ass(self.project, w, h, subs.qt_measure, keep)
                for png, x, y, size, a, b in subs.emoji_items(self.project, w, h, subs.qt_measure):
                    for pa, pb in subs.pieces(a, b, keep):
                        overlays.append((png, x, y, size, pa, pb))
        self.export = Export(self.path, keep, box, ass, subs.FONTS, overlays=overlays[:60])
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
        if self.transcriber is not None:
            self.transcriber.cancel()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._save()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        super().closeEvent(e)
