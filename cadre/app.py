"""Point d'entrée : raccourci global, capture d'écran, historique, icône de la zone de notification.
La vidéo (enregistrement d'écran, montage) est dans Bobine depuis déc. 2026."""
import ctypes
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QFont, QGuiApplication, QIcon, QImage
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSystemTrayIcon

from . import autoupdate, system
from .config import ASSETS, DATA, ROOT, Config, log
from .history import save_capture
from .hotkey import Hotkey, label_for, refusal_reason
from .ocr import ReadJob, self_test
from .screens import grab_desktop, window_rects
from .ui.overlay import Overlay
from .ui.theme import QSS
from .ui.notice import notify
from .ui.window import MainWindow
from .version import VERSION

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
    if "--test-lecture" in sys.argv:
        sys.exit(self_test(sys.argv[sys.argv.index("--test-lecture") + 1]))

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
    state = {"overlay": None, "restore": False, "asked": False, "saving": False, "reading": None}

    def hotkey_text():
        return label_for(cfg["hotkey_vk"], cfg["hotkey_mods"], cfg["hotkey_label"])

    def show_window():
        if win.isMinimized():
            win.showNormal()
        win.show()
        win.raise_()
        win.activateWindow()
        win.history.refresh()

    # ---------- capture d'image ----------
    def start_capture():
        log("capture demandée")
        if state["overlay"] is not None or state["asked"]:   # double appui : une seule capture
            return
        state["asked"] = True
        state["restore"] = win.isVisible()
        if state["restore"]:
            win.hide()                                   # la fenêtre de Cadre ne doit pas apparaître dans la capture
        QTimer.singleShot(120, grab_and_show)

    def grab_and_show():
        state["asked"] = False
        try:
            bg, virt, scale = grab_desktop()
            ov = Overlay(bg, virt, scale, window_rects(scale), cfg)
        except Exception:                                # la fenêtre cachée pour la capture ne doit pas rester cachée
            if state["restore"]:
                show_window()
            raise
        state["overlay"] = ov
        ov.finished.connect(on_finished)
        focus = ov.present()
        log(f"écran de capture affiché {virt.x()},{virt.y()} {virt.width()}x{virt.height()} — focus clavier : {'oui' if focus else 'NON'}")

    def ask_save_path():
        """Fenêtre « Enregistrer sous » : dernier dossier choisi, nom pré-rempli et modifiable. Renvoie "" si Annuler."""
        folder = cfg["last_save_dir"] if cfg["last_save_dir"] and Path(cfg["last_save_dir"]).is_dir() else cfg["folder"]
        Path(folder).mkdir(parents=True, exist_ok=True)
        ext = ".jpg" if cfg["format"] == "jpg" else ".png"
        start = str(Path(folder) / (time.strftime("Capture %Y-%m-%d %H-%M-%S") + ext))
        filters = "PNG (*.png);;JPEG (*.jpg)" if ext == ".png" else "JPEG (*.jpg);;PNG (*.png)"
        state["saving"] = True                           # pas de mise à jour pendant ce choix : la capture serait perdue
        try:
            path, chosen = QFileDialog.getSaveFileName(None, "Enregistrer la capture", start, filters)
        finally:
            state["saving"] = False
        if path and Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg"):   # « capture v1.2 » n'a pas d'extension
            path += ".jpg" if chosen.startswith("JPEG") else ".png"
        return path

    def read_text(image):
        """Texte de la zone choisie, lu en arrière-plan puis mis dans le presse-papiers."""
        notify("Lecture du texte…", "", 60000)
        job = ReadJob(image)
        job.setAutoDelete(False)                         # gardé par state jusqu'au résultat
        state["reading"] = job

        def done(text, error):
            if state["reading"] is job:
                state["reading"] = None
            if error:
                log(f"lecture du texte : ERREUR {error}")
                notify("Lecture impossible", "Le détail est dans le journal", 4000, warn=True)
            elif not text:
                notify("Aucun texte trouvé", "", 2600, warn=True)
            else:
                QGuiApplication.clipboard().setText(text)
                notify("Texte copié", " ".join(text.split()), 2600)

        job.signals.done.connect(done, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    def on_finished(action, image):
        detail = f" {image.width()}x{image.height()}" if isinstance(image, QImage) else ""
        log(f"capture terminée : {action}{detail}")
        state["overlay"] = None
        if isinstance(image, QImage):
            try:
                if action == "copy":                     # Ctrl+C : copie seulement ; l'historique n'est rempli que si le réglage le demande
                    QGuiApplication.clipboard().setImage(image)
                    if cfg["autosave"]:
                        save_capture(image, cfg["folder"], cfg["format"])
                    notify("Copié", "L'image est dans le presse-papiers", 1800)
                elif action == "read":
                    read_text(image)
                elif action == "save" and not cfg["ask_where"]:
                    path = save_capture(image, cfg["folder"], cfg["format"])
                    notify("Enregistré", Path(path).name, 2200)
                elif action in ("save", "saveas"):
                    path = ask_save_path()
                    if path:                             # Annuler = rien n'est enregistré
                        if Path(path).parent.resolve() == Path(cfg["folder"]).resolve():
                            save_capture(image, cfg["folder"], cfg["format"], path)
                        else:
                            jpg = Path(path).suffix.lower() in (".jpg", ".jpeg")
                            if not image.save(path, "JPG" if jpg else "PNG", 92 if jpg else -1):
                                raise OSError(f"Impossible d'écrire {path}")
                        cfg.set("last_save_dir", str(Path(path).parent))
                        notify("Enregistré", Path(path).name, 2200)
            except OSError as e:
                tray.showMessage("Échec de l'enregistrement", str(e), QSystemTrayIcon.Warning, 4000)
        if state["restore"]:
            show_window()
        elif win.isVisible():
            win.history.refresh()

    # ---------- raccourci global ----------
    hotkey = Hotkey(app, lambda: QTimer.singleShot(0, start_capture))

    def register(hk, vk, mods, quiet=False):
        ok = hk.register(vk, mods)
        if not ok and not quiet:
            tray.showMessage("Raccourci indisponible", f"{label_for(vk, mods)} est déjà utilisé par une autre application.",
                             QSystemTrayIcon.Warning, 5000)
        return ok

    def on_hotkey_chosen(vk, mods):
        text = label_for(vk, mods)
        old = (cfg["hotkey_vk"], cfg["hotkey_mods"])
        if register(hotkey, vk, mods, quiet=True):
            cfg.set("hotkey_vk", vk)
            cfg.set("hotkey_mods", mods)
            cfg.set("hotkey_label", text)
            win.settings.hotkey_result(True, text)
            refresh_texts()
        else:
            register(hotkey, *old, quiet=True)
            win.settings.hotkey_result(False, text, refusal_reason(vk, mods))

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
            tray.showMessage("Cadre reste actif", f"{hotkey_text()} : capturer.",
                             QSystemTrayIcon.Information, 5000)

    def boot_command():
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}" --hidden'
        return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{ROOT / "main.py"}" --hidden'

    def set_boot(on):
        system.set_autostart(on, boot_command())

    # l'app a pu être déplacée (C → D:\Apps) : l'entrée de démarrage garderait l'ancien chemin et Windows
    # ne lancerait plus rien. On la remet sur l'exe actuel à chaque lancement de la version installée.
    if getattr(sys, "frozen", False):
        saved = system.autostart_command()
        if saved is not None and saved != boot_command():
            log(f"démarrage de Windows : chemin corrigé ({saved} → {boot_command()})")
            set_boot(True)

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
    registered = register(hotkey, cfg["hotkey_vk"], cfg["hotkey_mods"])
    log(f"raccourci {hotkey_text()} : {'enregistré' if registered else 'REFUSÉ (déjà utilisé ?)'}")
    if not registered:
        win.settings.hotkey_result(False, hotkey_text())

    # la vidéo est partie dans Bobine : on le dit une fois, après la mise à jour
    if not cfg["bobine_notice"]:
        cfg.set("bobine_notice", True)
        QTimer.singleShot(3000, lambda: notify("La vidéo est dans Bobine", "Cadre ne fait plus que les captures d'écran", 6000))

    # mise à jour de Cadre : jamais pendant une capture ou une annotation (autre fenêtre ouverte)
    def busy():
        return state["overlay"] is not None or state["asked"] or state["saving"] or state["reading"] or any(
            w.isVisible() and w is not win for w in QApplication.topLevelWidgets() if w.isWindow() and not isinstance(w, QMenu))

    upd = autoupdate.Updater(
        "Cadre", "cadre", VERSION, auto=lambda: cfg["auto_update"], quit_app=quit_app, data_dir=DATA, busy=busy,
        relaunch_args=lambda: "" if win.isVisible() else "--hidden", parent_window=lambda: win if win.isVisible() else None,
        log=log)
    upd.start()

    if "--hidden" not in sys.argv:
        show_window()
    code = app.exec()
    server.close()
    sys.exit(code)
