"""Bouton « verre liquide » : pastille translucide, reflet du bord (haut et bas), ombre sur les flancs, halo qui suit la souris,
léger enfoncement à l'appui et rebond au relâchement (ressorts amortis). Le verre remplit exactement le bouton : il s'aligne
sur les autres contrôles. Qt ne réfracte pas ce qu'il y a derrière : le verre est simulé
par des dégradés, sans flou ni effet coûteux."""
import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QPushButton

from .theme import C

SHADOW = 1          # ombre portée sous la pastille, dans le cadre du bouton


class Spring:
    """Ressort amorti résolu exactement (durée perçue + rebond), comme les ressorts d'interface d'Apple."""

    def __init__(self, value, duration, bounce):
        self.value = self.target = value
        self.velocity = 0.0
        self.configure(duration, bounce)

    def configure(self, duration, bounce):
        omega = 2 * math.pi / duration
        self.k = omega * omega
        self.c = 4 * math.pi * (1 - bounce) / duration if bounce >= 0 else 4 * math.pi / (duration * (1 + bounce))
        return self

    @property
    def settled(self):
        return self.value == self.target and self.velocity == 0

    def step(self, dt):
        if self.settled or dt <= 0:
            return
        w = math.sqrt(self.k)
        z = self.c / (2 * w)
        x0, v0 = self.value - self.target, self.velocity
        if z < 1:
            wd = w * math.sqrt(1 - z * z)
            e = math.exp(-z * w * dt)
            b = (v0 + z * w * x0) / wd
            cos, sin = math.cos(wd * dt), math.sin(wd * dt)
            x = e * (x0 * cos + b * sin)
            v = e * ((b * wd - z * w * x0) * cos - (x0 * wd + z * w * b) * sin)
        else:                                            # amortissement critique
            e = math.exp(-w * dt)
            b = v0 + w * x0
            x = e * (x0 + b * dt)
            v = e * (b - w * (x0 + b * dt))
        if abs(x) < 1e-4 and abs(v) < 1e-3:
            self.value, self.velocity = self.target, 0.0
        else:
            self.value, self.velocity = self.target + x, v


PRESS, RELEASE, GLOW = (0.24, 0.2), (0.5, 0.42), (0.42, 0.0)


class GlassButton(QPushButton):
    """kind : « primary » (verre clair, texte foncé) ou « secondary » (verre fumé, texte clair)."""

    def __init__(self, text="", kind="secondary"):
        super().__init__(text)
        self.kind = kind
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover)
        self.press = Spring(0.0, *PRESS)
        self.glow = Spring(0.0, *GLOW)
        self.glow_at = QPointF()
        self.hovering = False
        self.key_focus = False
        self._last = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # --- taille : un peu plus large qu'un bouton plat (bouts arrondis)
    def sizeHint(self):
        s = super().sizeHint()
        return QSize(s.width() + 8, s.height())

    def minimumSizeHint(self):
        return self.sizeHint()

    # --- animation
    def _aim(self, spring, target, params):
        spring.configure(*params).target = target
        if not self._timer.isActive():
            self._last = time.perf_counter()
            self._timer.start()

    def _tick(self):
        now = time.perf_counter()
        dt, self._last = min(0.05, now - self._last), now
        self.press.step(dt)
        self.glow.step(dt)
        self.update()
        if self.press.settled and self.glow.settled:
            self._timer.stop()

    def _rest_glow(self):
        return 0.35 if self.hovering and self.isEnabled() else 0.0

    def enterEvent(self, e):
        self.hovering = True
        self.glow_at = e.position()
        self._aim(self.glow, self._rest_glow(), GLOW)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hovering = False
        if not self.isDown():
            self._aim(self.glow, 0.0, GLOW)
        super().leaveEvent(e)

    def mouseMoveEvent(self, e):
        self.glow_at = e.position()
        if self.glow.value > 0.001:
            self.update()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.isEnabled():
            self.glow_at = e.position()
            self._aim(self.press, 1.0, PRESS)
            self._aim(self.glow, 1.0, PRESS)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._aim(self.press, 0.0, RELEASE)
            self._aim(self.glow, self._rest_glow(), GLOW)
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not e.isAutoRepeat():
            self.glow_at = QPointF(self.width() / 2, self.height() / 2)
            self._aim(self.press, 1.0, PRESS)
            self._aim(self.glow, 1.0, PRESS)
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and not e.isAutoRepeat():
            self._aim(self.press, 0.0, RELEASE)
            self._aim(self.glow, self._rest_glow(), GLOW)
        super().keyReleaseEvent(e)

    def focusInEvent(self, e):
        self.key_focus = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self.key_focus = False
        super().focusOutEvent(e)

    # --- dessin
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        base = QRectF(self.rect()).adjusted(0, 0, 0, -SHADOW)
        w, h = base.width(), base.height()
        sink = min(0.05, 4 / max(w, h)) * max(0.0, self.press.value)     # s'enfonce de 2 px au plus, sans sortir du cadre
        r = base.adjusted(w * sink / 2, h * sink / 2, -w * sink / 2, -h * sink / 2)
        rad = self.property("radius") or r.height() / 2      # pastille, sauf rayon imposé (fenêtre Montage)
        shape = QPainterPath()
        shape.addRoundedRect(r, rad, rad)
        light = self.kind == "primary"

        # ombre portée discrète, sous la pastille
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawRoundedRect(r.translated(0, SHADOW), rad, rad)

        # corps du verre : dégradé vertical (plus clair en haut, comme une lumière zénithale)
        body = QLinearGradient(r.topLeft(), r.bottomLeft())
        if light:
            body.setColorAt(0, QColor(255, 255, 255, 250))
            body.setColorAt(0.55, QColor(236, 236, 236, 240))
            body.setColorAt(1, QColor(214, 214, 214, 235))
        else:
            body.setColorAt(0, QColor(255, 255, 255, 30))
            body.setColorAt(0.5, QColor(255, 255, 255, 14))
            body.setColorAt(1, QColor(255, 255, 255, 20))
        p.setBrush(body)
        p.drawPath(shape)

        # halo qui suit le pointeur
        g = self.glow.value
        if g > 0.001:
            size = max(36.0, min(180.0, max(w, h) * 0.9))
            halo = QRadialGradient(self.glow_at, size)
            c = QColor(255, 255, 255) if not light else QColor(255, 255, 255)
            c.setAlphaF(min(1.0, g) * (0.16 if not light else 0.55))
            halo.setColorAt(0, c)
            halo.setColorAt(0.65, QColor(255, 255, 255, 0))
            p.save()
            p.setClipPath(shape)
            p.fillRect(r, halo)
            p.restore()

        # reflet du bord : fort en haut, doux en bas, absent au milieu des flancs
        rim = QLinearGradient(r.topLeft(), r.bottomLeft())
        top = 255 if light else 150
        rim.setColorAt(0, QColor(255, 255, 255, top))
        rim.setColorAt(0.3, QColor(255, 255, 255, 0))
        rim.setColorAt(0.75, QColor(255, 255, 255, 0))
        rim.setColorAt(1, QColor(255, 255, 255, 70 if light else 55))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(rim, 1.0))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad - 0.5, rad - 0.5)

        # ombre des flancs (bord gauche et droit du verre)
        side = QLinearGradient(r.topLeft(), r.topRight())
        shade = QColor(0, 0, 0, 70 if light else 110)
        edge = min(0.5, rad / max(1.0, w))
        side.setColorAt(0, shade)
        side.setColorAt(edge, QColor(0, 0, 0, 0))
        side.setColorAt(1 - edge, QColor(0, 0, 0, 0))
        side.setColorAt(1, shade)
        p.setPen(QPen(side, 1.0))
        p.drawRoundedRect(r.adjusted(1.5, 1.5, -1.5, -1.5), rad - 1.5, rad - 1.5)     # à l'intérieur : le bord reste net

        if self.key_focus and self.hasFocus():
            p.setPen(QPen(QColor(255, 255, 255, 170), 1.5))
            p.drawRoundedRect(r.adjusted(0.75, 0.75, -0.75, -0.75), rad - 0.75, rad - 0.75)

        # contenu : icône + texte centrés
        p.setOpacity(p.opacity())
        font = QFont(self.font())
        if light:
            font.setWeight(QFont.Medium)
        p.setFont(font)
        fm = p.fontMetrics()
        text = self.text()
        ic = self.icon()
        isz = 16 if not ic.isNull() else 0
        gap = 8 if isz and text else 0
        total = isz + gap + fm.horizontalAdvance(text)
        x = r.center().x() - total / 2
        if isz:
            p.drawPixmap(QPointF(x, r.center().y() - isz / 2), ic.pixmap(isz, isz))
            x += isz + gap
        if text:
            p.setPen(QColor(C.on_accent) if light else QColor(C.t1))
            p.drawText(QRectF(x, r.top(), total, r.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
