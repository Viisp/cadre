"""Pages : Historique (galerie des captures) et Réglages."""
import os
import time

from PySide6.QtCore import QFile, QThreadPool, Qt, Signal
from PySide6.QtGui import QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from .. import system
from ..history import ThumbJob, list_entries, new_signals
from . import icons
from .theme import C
from .widgets import Card, Elided, Row, Segmented, Toggle, button, label

CARD_W, THUMB_W, THUMB_H, GAP = 232, 208, 128, 14
PAGE = 48          # captures construites par paquet


def fmt_size(n):
    return f"{n / 1e6:.1f} Mo".replace(".", ",") if n >= 1e6 else f"{max(1, round(n / 1e3))} Ko"


def day_label(ts):
    day = time.strftime("%Y-%m-%d", time.localtime(ts))
    if day == time.strftime("%Y-%m-%d"):
        return "Aujourd'hui"
    if day == time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)):
        return "Hier"
    return time.strftime("%d/%m/%Y", time.localtime(ts))


def page(title, desc, action=None):
    w = QWidget()
    outer = QVBoxLayout(w)
    outer.setContentsMargins(40, 36, 40, 0)
    outer.setSpacing(4)
    head = QHBoxLayout()
    texts = QVBoxLayout()
    texts.setSpacing(4)
    texts.addWidget(label(title, "h1"))
    texts.addWidget(label(desc, "muted", wrap=True))
    head.addLayout(texts, 1)
    if action is not None:
        head.addWidget(action, 0, Qt.AlignTop)
    outer.addLayout(head)
    outer.addSpacing(20)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(0, 0, 10, 32)
    lay.setSpacing(12)
    scroll.setWidget(inner)
    outer.addWidget(scroll, 1)
    return w, lay, scroll


class ThumbLabel(QLabel):
    double_clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedSize(THUMB_W, THUMB_H)
        self.setAlignment(Qt.AlignCenter)
        self.setObjectName("thumb")
        self.setCursor(Qt.PointingHandCursor)

    def mouseDoubleClickEvent(self, e):
        self.double_clicked.emit()


class Shot(QFrame):
    """Une capture de l'historique : miniature et actions."""

    def __init__(self, entry, on_delete):
        super().__init__()
        self.entry = entry
        self.setObjectName("card")
        self.setFixedWidth(CARD_W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        self.thumb = ThumbLabel()
        self.thumb.double_clicked.connect(lambda: system.open_path(entry.path))
        self.thumb.setToolTip("Double-clic : ouvrir")
        lay.addWidget(self.thumb)
        when = time.strftime("%H:%M:%S", time.localtime(entry.mtime))
        lay.addWidget(Elided(f"{when}  ·  {fmt_size(entry.size)}", "faint"))
        row = QHBoxLayout()
        row.setSpacing(4)
        for tip, icon, fn in (("Copier l'image", "copy", self._copy), ("Afficher dans le dossier", "folder", lambda: system.reveal(entry.path)),
                              ("Mettre à la corbeille", "trash", lambda: on_delete(entry))):
            b = button("", "ghost", compact=True, icon=icon)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)

    def _copy(self):
        img = QImage(self.entry.path)
        if not img.isNull():
            QGuiApplication.clipboard().setImage(img)

    def set_thumb(self, img):
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(pm.width() / THUMB_W if pm.width() / THUMB_W > pm.height() / THUMB_H else pm.height() / THUMB_H)
        self.thumb.setPixmap(pm)


class HistoryPage(QWidget):
    capture_requested = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.shown = PAGE
        self.cards = {}
        self.sections = []
        self.signals = new_signals()
        self.signals.done.connect(self._thumb_ready)
        self.pool = QThreadPool.globalInstance()
        self.cap_btn = button("Capturer", "primary", icon="scan")
        self.cap_btn.clicked.connect(self.capture_requested.emit)
        w, self.lay, self.scroll = page("Historique", "Tes captures, de la plus récente à la plus ancienne.", self.cap_btn)
        QVBoxLayout(self).addWidget(w)
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.holder = QVBoxLayout()
        self.holder.setSpacing(10)
        self.lay.addLayout(self.holder)
        self.lay.addStretch()

    def set_hotkey_text(self, text):
        self.hotkey_text = text
        self.cap_btn.setText(f"Capturer  ({text})")

    def showEvent(self, e):
        super().showEvent(e)
        self.shown = PAGE
        self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._reflow()

    def refresh(self):
        self.setUpdatesEnabled(False)
        while self.holder.count():
            item = self.holder.takeAt(0)
            if item.widget():
                item.widget().setParent(None)
                item.widget().deleteLater()
        self.cards, self.sections = {}, []
        entries = list_entries(self.cfg["folder"])
        if not entries:
            text = getattr(self, "hotkey_text", "Insert")
            self.holder.addWidget(label(f"Aucune capture pour l'instant. Appuie sur {text}, où que tu sois.", "faint"))
            self.setUpdatesEnabled(True)
            return
        current, grid = None, None
        for entry in entries[: self.shown]:
            day = day_label(entry.mtime)
            if day != current:
                current = day
                self.holder.addWidget(label(day, "h2"))
                box = QWidget()
                grid = QGridLayout(box)
                grid.setContentsMargins(0, 0, 0, 0)
                grid.setSpacing(GAP)
                grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                self.holder.addWidget(box)
                self.sections.append((grid, []))
            card = Shot(entry, self._delete)
            self.cards[entry.path] = card
            self.sections[-1][1].append(card)
            self.pool.start(ThumbJob(entry, self.signals))
        if len(entries) > self.shown:
            more = button(f"Afficher plus ({len(entries) - self.shown} restantes)", "secondary", compact=True)
            more.clicked.connect(self._more)
            self.holder.addWidget(more, 0, Qt.AlignLeft)
        self._reflow()
        self.setUpdatesEnabled(True)

    def _reflow(self):
        width = max(CARD_W, self.scroll.viewport().width() - 10)
        cols = max(1, (width + GAP) // (CARD_W + GAP))
        for grid, cards in self.sections:
            for c in cards:
                grid.removeWidget(c)
            for i, c in enumerate(cards):
                grid.addWidget(c, i // cols, i % cols)

    def _more(self):
        self.shown += PAGE
        self.refresh()

    def _thumb_ready(self, path, img):
        card = self.cards.get(path)
        if card is not None and not img.isNull():
            card.set_thumb(img)

    def _delete(self, entry):
        QFile.moveToTrash(entry.path)
        self.refresh()


class KeyCap(QLabel):
    def __init__(self, text=""):
        super().__init__(text)
        self.setObjectName("key")


class HotkeyButton(QPushButton):
    """Bouton « Modifier » : à l'activation, la prochaine combinaison pressée devient le raccourci."""

    chosen = Signal(int, int)           # touche virtuelle, modificateurs

    MODS_VK = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}

    def __init__(self):
        super().__init__("Modifier")
        self.setObjectName("secondary")
        self.setProperty("compact", True)
        self.setCursor(Qt.PointingHandCursor)
        self.armed = False
        self.clicked.connect(self._arm)

    def _arm(self):
        self.armed = True
        self.setText("Appuie sur la touche…")
        self.setFocus()

    def _disarm(self):
        self.armed = False
        self.setText("Modifier")

    def focusOutEvent(self, e):
        self._disarm()
        super().focusOutEvent(e)

    def keyPressEvent(self, e):
        if not self.armed:
            return super().keyPressEvent(e)
        if e.key() == Qt.Key_Escape:
            return self._disarm()
        vk = e.nativeVirtualKey()
        if vk in self.MODS_VK or not vk:
            return
        m = e.modifiers()
        mods = (0x2 if m & Qt.ControlModifier else 0) | (0x1 if m & Qt.AltModifier else 0) | \
               (0x4 if m & Qt.ShiftModifier else 0) | (0x8 if m & Qt.MetaModifier else 0)
        self._disarm()
        self.chosen.emit(vk, mods)


class SettingsPage(QWidget):
    hotkey_changed = Signal(int, int)       # le gestionnaire renvoie le résultat via hotkey_result()
    autostart_changed = Signal(bool)
    folder_changed = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        w, self.lay, _ = page("Réglages", "Le raccourci, le dossier des captures et le format.")
        QVBoxLayout(self).addWidget(w)
        self.layout().setContentsMargins(0, 0, 0, 0)

        self.lay.addWidget(label("Capture", "h2"))
        card = Card()
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self.keycap = KeyCap(cfg["hotkey_label"])
        self.hk_btn = HotkeyButton()
        self.hk_btn.chosen.connect(self.hotkey_changed.emit)
        h.addWidget(self.keycap)
        h.addWidget(self.hk_btn)
        self.hk_row = Row("Raccourci de capture", "Fonctionne depuis n'importe quelle application", holder, icon="keyboard")
        card.add_row(self.hk_row)
        auto = Toggle(cfg["autosave"])
        auto.toggled.connect(lambda v: cfg.set("autosave", v))
        card.add_row(Row("Garder chaque capture copiée", "Ctrl+C range aussi l'image dans l'historique", auto))
        self.lay.addWidget(card)
        self.lay.addSpacing(8)

        self.lay.addWidget(label("Enregistrement", "h2"))
        card2 = Card()
        btn = button("Changer…", "secondary", compact=True)
        btn.clicked.connect(self._pick)
        open_btn = button("", "ghost", compact=True, icon="folder")
        open_btn.setToolTip("Ouvrir ce dossier")
        open_btn.clicked.connect(self._open)
        box = QWidget()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        bl.addWidget(open_btn)
        bl.addWidget(btn)
        self.dir_row = Row("Dossier des captures", cfg["folder"], box, icon="folder")
        card2.add_row(self.dir_row)
        fmt = Segmented([("png", "PNG"), ("jpg", "JPG")], cfg["format"])
        fmt.changed.connect(lambda v: cfg.set("format", v))
        card2.add_row(Row("Format", "PNG : sans perte, idéal pour du texte. JPG : plus léger", fmt))
        self.lay.addWidget(card2)
        self.lay.addSpacing(8)

        self.lay.addWidget(label("Windows", "h2"))
        card3 = Card()
        self.boot = Toggle(system.autostart_enabled())
        self.boot.toggled.connect(self.autostart_changed.emit)
        card3.add_row(Row("Lancer avec Windows", "Cadre démarre réduit près de l'horloge", self.boot))
        self.lay.addWidget(card3)
        self.lay.addStretch()

    def hotkey_result(self, ok, text):
        if ok:
            self.keycap.setText(text)
            self.hk_row.desc.setText("Fonctionne depuis n'importe quelle application")
        else:
            self.hk_row.desc.setText(f"{text} est déjà utilisé par une autre application. L'ancien raccourci est conservé.")

    def _pick(self):
        start = self.cfg["folder"]
        path = QFileDialog.getExistingDirectory(self, "Dossier des captures", start if os.path.isdir(start) else "")
        if path:
            path = os.path.normpath(path)
            self.cfg.set("folder", path)
            self.dir_row.desc.setText(path)
            self.folder_changed.emit()

    def _open(self):
        os.makedirs(self.cfg["folder"], exist_ok=True)
        system.open_path(self.cfg["folder"])


_ = (icons, C)  # icônes et thème utilisés via les styles
