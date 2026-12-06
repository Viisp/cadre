"""Point d'entrée : raccourci global, capture, historique, icône de la zone de notification."""
import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QFont, QGuiApplication, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSystemTrayIcon

from . import system
import traceback

from .config import ASSETS, ROOT, Config, log
from .history import save_capture
from .hotkey import Hotkey, label_for
from .screens import grab_desktop, window_rects
from .ui.overlay import Overlay
from .ui.theme import QSS
from .ui.window import MainWindow

SERVER_NAME = "Cadre-single-instance"


def run():
    # identité propre dans la barre des tâches : sans elle, Windows affiche l'icône de pythonw.exe
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Viisp.Cadre")
    except Exception:
        pass
    def excepthook(kind, value, tb):
        log("ERREUR " + "".join(traceback.format_exception(kind, value, tb)).strip())

    sys.excepthook = excepthook
    log(f"démarrage (instance {'cachée' if '--hidden' in sys.argv else 'visible'})")
    app = QApplication(sys.argv)
    app.setApplicationName("Cadre")
    app.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    font = QFont("Segoe UI Variable Text")
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyleSheet(QSS)

    # une seule instance : un second lancement rouvre la fenêtre de la première
    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(400):
        probe.write(b"show")
        probe.waitForBytesWritten(400)
        sys.exit(0)
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    cfg = Config()
    win = MainWindow(cfg)
    tray = QSystemTrayIcon(QIcon(str(ASSETS / "app.ico")), app)
    tray.setToolTip("Cadre")
    state = {"overlay": None, "restore": False}

    def hotkey_text():
        return label_for(cfg["hotkey_vk"], cfg["hotkey_mods"], cfg["hotkey_label"])

    def show_window():
        if win.isMinimized():
            win.showNormal()
        win.show()
        win.raise_()
        win.activateWindow()
        win.history.refresh()

    # ---------- capture ----------
    def start_capture():
        log("capture demandée")
        if state["overlay"] is not None:
            return
        state["restore"] = win.isVisible()
        if state["restore"]:
            win.hide()                                   # la fenêtre de Cadre ne doit pas apparaître dans la capture
        QTimer.singleShot(120, grab_and_show)

    def grab_and_show():
        bg, virt, scale = grab_desktop()
        ov = Overlay(bg, virt, scale, window_rects(scale), cfg)
        state["overlay"] = ov
        ov.finished.connect(on_finished)
        focus = ov.present()
        log(f"écran de capture affiché {virt.x()},{virt.y()} {virt.width()}x{virt.height()} — focus clavier : {'oui' if focus else 'NON'}")

    def on_finished(action, image):
        log(f"capture terminée : {action}" + (f" {image.width()}x{image.height()}" if image is not None else ""))
        state["overlay"] = None
        if image is not None:
            try:
                if action == "copy":
                    QGuiApplication.clipboard().setImage(image)
                    if cfg["autosave"]:
                        save_capture(image, cfg["folder"], cfg["format"])
                    tray.showMessage("Copié", "L'image est dans le presse-papiers.", QSystemTrayIcon.Information, 1800)
                elif action == "save":
                    path = save_capture(image, cfg["folder"], cfg["format"])
                    tray.showMessage("Enregistré", Path(path).name, QSystemTrayIcon.Information, 2200)
                elif action == "saveas":
                    start = str(Path(cfg["folder"]) / "Capture.png")
                    path, _ = QFileDialog.getSaveFileName(None, "Enregistrer la capture", start, "PNG (*.png);;JPEG (*.jpg)")
                    if path:
                        image.save(path)
                        save_capture(image, cfg["folder"], cfg["format"]) if cfg["autosave"] else None
            except OSError as e:
                tray.showMessage("Échec de l'enregistrement", str(e), QSystemTrayIcon.Warning, 4000)
        if state["restore"]:
            show_window()
        elif win.isVisible():
            win.history.refresh()

    # ---------- raccourci global ----------
    hotkey = Hotkey(app, lambda: QTimer.singleShot(0, start_capture))

    def register(vk, mods, quiet=False):
        ok = hotkey.register(vk, mods)
        if not ok and not quiet:
            tray.showMessage("Raccourci indisponible", f"{label_for(vk, mods)} est déjà utilisé par une autre application.",
                             QSystemTrayIcon.Warning, 5000)
        return ok

    def on_hotkey_chosen(vk, mods):
        text = label_for(vk, mods)
        old = (cfg["hotkey_vk"], cfg["hotkey_mods"])
        if register(vk, mods, quiet=True):
            cfg.set("hotkey_vk", vk)
            cfg.set("hotkey_mods", mods)
            cfg.set("hotkey_label", text)
            win.settings.hotkey_result(True, text)
            win.set_hotkey_text(text)
        else:
            register(*old, quiet=True)
            win.settings.hotkey_result(False, text)

    # ---------- fenêtre et zone de notification ----------
    menu = QMenu()
    cap_act = QAction("Capturer", menu)
    open_act = QAction("Ouvrir Cadre", menu)
    quit_act = QAction("Quitter", menu)

    def refresh_texts():
        win.set_hotkey_text(hotkey_text())
        cap_act.setText(f"Capturer  ({hotkey_text()})")

    def on_second_launch():
        conn = server.nextPendingConnection()
        if conn:
            conn.disconnected.connect(conn.deleteLater)
        show_window()

    def on_hidden_to_tray():
        if not cfg["tray_hint_shown"]:
            cfg.set("tray_hint_shown", True)
            tray.showMessage("Cadre reste actif", f"Appuie sur {hotkey_text()} pour capturer, où que tu sois.",
                             QSystemTrayIcon.Information, 5000)

    def set_boot(on):
        if getattr(sys, "frozen", False):
            command = f'"{sys.executable}" --hidden'
        else:
            command = f'"{Path(sys.executable).with_name("pythonw.exe")}" "{ROOT / "main.py"}" --hidden'
        system.set_autostart(on, command)

    def quit_app():
        win.quitting = True
        hotkey.unregister()
        tray.hide()
        app.quit()

    server.newConnection.connect(on_second_launch)
    win.hidden_to_tray.connect(on_hidden_to_tray)
    win.history.capture_requested.connect(start_capture)
    win.settings.hotkey_changed.connect(on_hotkey_chosen)
    win.settings.autostart_changed.connect(set_boot)
    cap_act.triggered.connect(start_capture)
    open_act.triggered.connect(show_window)
    quit_act.triggered.connect(quit_app)
    for a in (cap_act, open_act):
        menu.addAction(a)
    menu.addSeparator()
    menu.addAction(quit_act)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: show_window() if r == QSystemTrayIcon.Trigger else None)
    tray.show()

    refresh_texts()
    registered = register(cfg["hotkey_vk"], cfg["hotkey_mods"])
    log(f"raccourci {hotkey_text()} : {'enregistré' if registered else 'REFUSÉ (déjà utilisé ?)'}")
    if not registered:
        win.settings.hotkey_result(False, hotkey_text())
    if "--hidden" not in sys.argv:
        show_window()
    code = app.exec()
    server.close()
    sys.exit(code)
