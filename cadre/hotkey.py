"""Raccourci clavier global (RegisterHotKey) : fonctionne depuis n'importe quelle application, sans hook clavier."""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
HOTKEY_ID = 0xCAD1

_user32 = ctypes.windll.user32
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, callback, ident):
        super().__init__()
        self.callback, self.ident = callback, ident

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self.ident:
                self.callback()
        return False, 0


class Hotkey:
    def __init__(self, app, callback, ident=HOTKEY_ID):
        self.ident = ident
        self._filter = _Filter(callback, ident)
        app.installNativeEventFilter(self._filter)
        self.registered = False

    def register(self, vk, mods=0):
        """Renvoie False si une autre application utilise déjà cette combinaison."""
        self.unregister()
        self.registered = bool(_user32.RegisterHotKey(None, self.ident, mods | MOD_NOREPEAT, vk))
        return self.registered

    def unregister(self):
        if self.registered:
            _user32.UnregisterHotKey(None, self.ident)
            self.registered = False


def refusal_reason(vk, mods):
    """Pourquoi Windows refuse cette combinaison (message pour l'utilisateur)."""
    if vk == 0x7B and not mods & (MOD_CONTROL | MOD_ALT | MOD_WIN):
        return ("F12 est réservée par Windows pour le débogueur : elle ne peut pas servir seule ni avec Maj. "
                "Essaie Ctrl + F12, ou une autre touche (F11, Pause, Impr. écran)")
    return f"{label_for(vk, mods)} est déjà utilisé par une autre application ou par l'autre raccourci de Cadre"


# noms lisibles des touches les plus courantes pour l'affichage du raccourci
VK_NAMES = {0x2D: "Insert", 0x2C: "Impr. écran", 0x13: "Pause", 0x91: "Arrêt défil.", 0x24: "Début", 0x23: "Fin",
            0x21: "Page haut", 0x22: "Page bas", 0x2E: "Suppr"}
VK_NAMES.update({0x70 + i: f"F{i + 1}" for i in range(12)})


def label_for(vk, mods, fallback=""):
    parts = [n for flag, n in ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Maj"), (MOD_WIN, "Win")) if mods & flag]
    key = VK_NAMES.get(vk) or (chr(vk) if 0x30 <= vk <= 0x5A else fallback or f"0x{vk:X}")
    return " + ".join(parts + [key])
