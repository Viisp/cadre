"""Point d'entrée : raccourcis globaux, capture, enregistrement vidéo, historique, icône de la zone de notification."""
import ctypes
import json
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QFile, QObject, QRect, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QGuiApplication, QIcon, QImage
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSystemTrayIcon

from . import autoupdate, system
from .config import ASSETS, DATA, ROOT, Config, log
from .history import new_path, save_capture
from .hotkey import Hotkey, label_for
from . import sounds
from .hotkey import refusal_reason
from .replay import Replay
from .recorder import Recorder, detect_dda, detect_encoder, ffmpeg_path, find_mic, mics
from .screens import grab_desktop, screen_list, window_rects
from .ui.overlay import Overlay
from .ui.live import bring_to_front, open_live
from .ui.record import RecordBar, RecordFrame, exclude_from_capture, include_in_capture
from .ui.theme import QSS
from .ui.notice import notify
from .ui.window import MainWindow
from .version import VERSION

SERVER_NAME = "Cadre-single-instance"
REC_HOTKEY_ID = 0xCAD2
REPLAY_HOTKEY_ID = 0xCAD3


class _Encoder(QObject):
    ready = Signal(object)


class _Mics(QObject):
    ready = Signal(list)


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
    recorder = Recorder(cfg)
    replay = Replay(cfg)
    state = {"overlay": None, "restore": False, "rec_restore": False}
    rec_ui = {"frame": None, "bar": None, "live": None, "region": None, "preview": None}
    montages = {}

    def hotkey_text():
        return label_for(cfg["hotkey_vk"], cfg["hotkey_mods"], cfg["hotkey_label"])

    def rec_hotkey_text():
        return label_for(cfg["rec_hotkey_vk"], cfg["rec_hotkey_mods"], cfg["rec_hotkey_label"])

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
        detail = f" {image.width()}x{image.height()}" if isinstance(image, QImage) else ""
        log(f"capture terminée : {action}{detail}")
        state["overlay"] = None
        if action == "record":                           # choix de la zone à filmer terminé
            rect, scale = image
            QTimer.singleShot(150, lambda: start_recording(rect, scale, frame=True))
            return
        if action == "cancel" and state["rec_restore"]:
            state["rec_restore"] = False
            show_window()
            return
        if isinstance(image, QImage):
            try:
                if action == "copy":                     # Ctrl+C : copie seulement ; l'historique n'est rempli que si le réglage le demande
                    QGuiApplication.clipboard().setImage(image)
                    if cfg["autosave"]:
                        save_capture(image, cfg["folder"], cfg["format"])
                    notify("Copié", "L'image est dans le presse-papiers", 1800)
                elif action == "save":
                    path = save_capture(image, cfg["folder"], cfg["format"])
                    notify("Enregistré", Path(path).name, 2200)
                elif action == "saveas":
                    start = str(Path(cfg["folder"]) / "Capture.png")
                    path, _ = QFileDialog.getSaveFileName(None, "Enregistrer la capture", start, "PNG (*.png);;JPEG (*.jpg)")
                    if path:
                        image.save(path)
                        if cfg["autosave"]:
                            save_capture(image, cfg["folder"], cfg["format"])
            except OSError as e:
                tray.showMessage("Échec de l'enregistrement", str(e), QSystemTrayIcon.Warning, 4000)
        if state["restore"]:
            show_window()
        elif win.isVisible():
            win.history.refresh()

    # ---------- enregistrement vidéo ----------
    def toggle_recording():
        if recorder.active:
            stop_recording()
        elif state["overlay"] is None:
            begin_recording()

    def begin_recording():
        if not ffmpeg_path():
            tray.showMessage("Enregistrement indisponible", "ffmpeg est introuvable.", QSystemTrayIcon.Warning, 5000)
            return
        state["rec_restore"] = False                     # Cadre reste ouvert : visible à l'écran, jamais dans la vidéo
        exclude_from_capture(win)
        target = cfg["rec_target"]
        recorder.window = None
        log(f"enregistrement demandé : {target}")
        if target == "zone":
            QTimer.singleShot(150, pick_zone)
        else:
            QTimer.singleShot(300, lambda: start_fullscreen(target))

    def pick_zone():
        bg, virt, scale = grab_desktop()
        ratio = None if cfg["rec_ratio"] == "free" else tuple(int(v) for v in cfg["rec_ratio"].split(":"))
        ov = Overlay(bg, virt, scale, [] if ratio else window_rects(scale), cfg, mode="record", ratio=ratio)
        state["overlay"] = ov
        ov.finished.connect(on_finished)
        ov.present()

    def start_fullscreen(target):
        recorder.window = None
        if target == "window":
            from .screens import find_window, window_rect
            hwnd, title = find_window(cfg["rec_window_exe"], cfg["rec_window_title"])
            if not hwnd:
                tray.showMessage("Fenêtre introuvable", f"« {cfg['rec_window_title'] or cfg['rec_window_exe']} » n'est pas "
                                 "ouverte. Lance-la, ou choisis une autre source.", QSystemTrayIcon.Warning, 5000)
                if state["rec_restore"]:
                    state["rec_restore"] = False
                    show_window()
                return
            scale = max(s for _, _, s in screen_list())
            recorder.window = hwnd
            log(f"fenêtre filmée : {title} ({cfg['rec_window_exe']})")
            start_recording(window_rect(hwnd, scale), scale, frame=False)
            return
        screens = screen_list()
        if target == "all":
            rect = QRect()
            for _, g, _ in screens:
                rect = rect.united(g)
            scale = max(s for _, _, s in screens)
        else:
            _, rect, scale = screens[min(cfg["rec_screen"], len(screens) - 1)]
        start_recording(rect, scale, frame=False)

    def start_recording(rect, scale, frame):
        if cfg["rec_sounds"]:
            # le film se prépare pendant le « ding » (0,42 s) : ffmpeg met ~0,45 s à ouvrir le micro et ne prend le son de
            # l'ordinateur qu'une fois prêt, donc le ding n'est pas enregistré, et on ne perd plus ~1 s de voix au début
            sounds.play("start")
            QTimer.singleShot(60, lambda: begin_film(rect, scale, frame))
        else:
            begin_film(rect, scale, frame)

    def begin_film(rect, scale, frame):
        x, y, w, h = (round(rect.x() * scale), round(rect.y() * scale), round(rect.width() * scale), round(rect.height() * scale))
        recorder.cam = None
        cam = state.get("camera")
        # comme OBS : la caméra quitte l'écran pendant l'enregistrement, ffmpeg l'incruste à sa place (calée sur le micro,
        # même horloge DirectShow) et l'aperçu montre l'image finale
        if cam is not None and cam.isVisible():
            g = cam.geometry().intersected(rect)
            if not g.isEmpty():
                desc = cam.device_name()
                names = state.get("dshow_cams") or []
                name = desc if desc in names or not names else next((n for n in names if desc.lower() in n.lower()), names[0])
                recorder.cam = (name, (g.x() - rect.x()) / rect.width(), (g.y() - rect.y()) / rect.height(),
                                g.width() / rect.width(), g.height() / rect.height(), cfg["cam_mirror"])
                state["cam_frac"] = list(recorder.cam[1:5])
                cam.pause()                              # la webcam passe à ffmpeg, la fenêtre quitte l'écran
                state["cam_paused"] = True
                log(f"caméra dans le film : {name}")
        if replay.active:                                # un seul ffmpeg sur le micro : le replay reprend après le film
            replay.rec.stop()
        path = new_path(cfg["folder"], ".mkv" if cfg["rec_container"] == "mkv" else ".mp4")
        try:
            recorder.start(x, y, w, h, str(path))
        except (RuntimeError, OSError) as e:
            if state.pop("cam_paused", False) and state.get("camera") is not None:
                state["camera"].resume()
            tray.showMessage("Enregistrement impossible", str(e), QSystemTrayIcon.Warning, 5000)
            if state["rec_restore"]:
                state["rec_restore"] = False
                show_window()
            return
        if frame:
            rec_ui["frame"] = RecordFrame(rect)
            rec_ui["frame"].show()
            exclude_from_capture(rec_ui["frame"])
        bar = RecordBar(recorder.elapsed, cfg["rec_hint"], cfg["rec_mic"])
        bar.set_info(recorder.audio)
        if recorder.notice:
            tray.showMessage("Enregistrement", recorder.notice, QSystemTrayIcon.Warning, 5000)
            recorder.notice = ""
        bar.stop_requested.connect(stop_recording)
        bar.discard_requested.connect(discard_recording)
        bar.annotate_requested.connect(toggle_annotation)
        rec_ui["region"] = rect
        bar.place(rect)                                  # en haut de l'écran : elle démarre rangée, seul le témoin s'affiche
        if not bar.tucked:
            bar.show()
            exclude_from_capture(bar)                     # la barre reste visible à l'écran mais n'apparaît jamais dans la vidéo
        rec_ui["bar"] = bar
        if cfg["rec_preview"]:
            from .ui.preview import PreviewWindow
            pv = PreviewWindow((x, y, w, h), recorder.elapsed, lambda: bar.mic.level, cfg, recorder)
            pv.place(win.frameGeometry() if win.isVisible() else None)
            pv.stop_requested.connect(stop_recording)
            pv.show()
            exclude_from_capture(pv)
            pv.start()
            rec_ui["preview"] = pv
        rec_act.setText("Arrêter l'enregistrement")
        tray.setToolTip("Cadre : enregistrement en cours")

    def toggle_annotation():
        """Ouvre ou ferme l'annotation en direct : un calque filmé et une barre d'outils jamais filmée."""
        if rec_ui["live"] is not None:
            close_live()
        elif recorder.active and rec_ui["region"] is not None:
            rec_ui["live"] = open_live(rec_ui["region"], cfg)
            rec_ui["live"][1].closed.connect(toggle_annotation)
            # la barre « Arrêter / Annoter » doit rester cliquable au-dessus du calque, elle aussi
            rec_ui["live"][0].touched.connect(lambda: bring_to_front(rec_ui["bar"], rec_ui["live"] and rec_ui["live"][1]))
            if rec_ui["bar"]:
                rec_ui["bar"].set_annotating(True)

    def close_live():
        if rec_ui["live"] is not None:
            for w in rec_ui["live"]:
                w.hide()
                w.deleteLater()
            rec_ui["live"] = None
        if rec_ui["bar"]:
            rec_ui["bar"].set_annotating(False)

    def stop_recording():
        if recorder.active:
            if rec_ui["bar"]:
                rec_ui["bar"].set_finishing()
            if rec_ui["preview"] is not None:
                rec_ui["preview"].stop.setEnabled(False)
            recorder.stop()

    def discard_recording():
        """Bouton corbeille de la barre : arrête et jette la vidéo (dans la corbeille Windows, donc récupérable)."""
        state["discard"] = True
        stop_recording()

    def close_rec_ui():
        close_live()
        if state.pop("cam_paused", False) and state.get("camera") is not None:
            QTimer.singleShot(400, state["camera"].resume)
        if rec_ui["frame"] is not None:
            rec_ui["frame"].hide()
            rec_ui["frame"].deleteLater()
        if rec_ui["bar"] is not None:
            rec_ui["bar"].dispose()                      # la barre et son témoin (point rouge ou liseré)
        if rec_ui.get("preview") is not None:
            rec_ui["preview"].dispose()
        rec_ui["frame"] = rec_ui["bar"] = rec_ui["preview"] = None
        include_in_capture(win)
        rec_act.setText(f"Enregistrer l'écran  ({rec_hotkey_text()})")
        tray.setToolTip("Cadre")
        if state["rec_restore"]:
            state["rec_restore"] = False
            show_window()
        elif win.isVisible():
            win.history.refresh()

    # ---------- replay ----------
    def replay_text():
        return label_for(cfg["replay_hotkey_vk"], cfg["replay_hotkey_mods"], cfg["replay_hotkey_label"])

    def start_replay():
        if not cfg["replay_on"] or replay.active or recorder.active:
            return
        screens = screen_list()
        if not screens:
            return
        _, rect, scale = screens[min(cfg["rec_screen"], len(screens) - 1)]
        try:
            replay.start(round(rect.x() * scale), round(rect.y() * scale), round(rect.width() * scale),
                         round(rect.height() * scale))
        except (RuntimeError, OSError) as e:
            log(f"replay impossible : {e}")
            tray.showMessage("Replay indisponible", str(e), QSystemTrayIcon.Warning, 5000)

    def set_replay(on):
        if on:
            start_replay()
        else:
            replay.stop()
        replay_act.setText(f"Enregistrer le replay  ({replay_text()})")

    def save_replay():
        if recorder.active and recorder.t0:             # pendant un film : ses dernières secondes, le film continue
            dst = Path(cfg["folder"]) / time.strftime("Replay %Y-%m-%d %H-%M-%S.mp4")
            replay.clip_recording(recorder.path, recorder.elapsed(), str(dst))
            return
        if not replay.active:
            tray.showMessage("Replay", "Pendant un enregistrement, ce raccourci garde les dernières secondes. Hors "
                             "enregistrement, active « Replay » dans Enregistrer l'écran.", QSystemTrayIcon.Information, 5000)
            return
        dst = Path(cfg["folder"]) / time.strftime("Replay %Y-%m-%d %H-%M-%S.mp4")
        replay.save(str(dst))

    def on_replay_saved(path):
        if cfg["rec_sounds"]:
            sounds.play("stop")
        notify("Replay enregistré", f"{cfg['replay_seconds']} dernières secondes", 3000)
        if win.isVisible():
            win.history.refresh()

    replay.saved.connect(on_replay_saved)
    replay.failed.connect(lambda m: tray.showMessage("Replay", m, QSystemTrayIcon.Warning, 5000))

    # ---------- caméra ----------
    def set_camera(on):
        cam = state.get("camera")
        if on and cam is None:
            from .ui.camera import CameraWindow
            cam = state["camera"] = CameraWindow(cfg)
            from .recorder import list_cameras
            threading.Thread(target=lambda: state.__setitem__("dshow_cams", list_cameras()), daemon=True).start()
            cam.closed.connect(lambda: set_camera(False))
            cam.show()
        elif not on and cam is not None:
            state["camera"] = None
            cam.closed.disconnect()
            cam.close()
        if not win.quitting:
            cfg.set("cam_on", bool(on))                  # la caméra revient toute seule au prochain lancement
        cam_act.blockSignals(True)
        cam_act.setChecked(bool(on))
        cam_act.blockSignals(False)
        win.record.set_camera_shown(bool(on))

    def note_camera(path):
        """Place de la caméra dans le film (fractions de l'image) : le Montage s'en sert pour « Caméra + jeu »."""
        cam, region = state.get("camera"), rec_ui.get("region")
        fr = state.pop("cam_frac", None)
        if fr is None and (cam is None or region is None or not cam.isVisible()):
            return
        g = cam.geometry().intersected(region) if fr is None else None
        if g is not None and g.isEmpty():
            return
        fr = fr or [(g.x() - region.x()) / region.width(), (g.y() - region.y()) / region.height(),
              g.width() / region.width(), g.height() / region.height()]
        try:
            Path(path).with_suffix(".camera.json").write_text(json.dumps({"cam": fr}), encoding="utf-8")
        except OSError as e:
            log(f"place de la caméra non notée : {e}")

    # ---------- mini montage ----------
    def open_montage(path):
        from .ui.montage import MontageWindow       # QtMultimedia chargé seulement quand on s'en sert
        ed = montages.get(path)
        if ed is None:
            ed = MontageWindow(path)
            montages[path] = ed
            ed.destroyed.connect(lambda: montages.pop(path, None))
            ed.exported.connect(lambda _p: win.history.refresh() if win.isVisible() else None)
            ed.open_requested.connect(open_montage)
            ed.show()
        ed.raise_()
        ed.activateWindow()

    def on_rec_stopped(path, seconds):
        if state.pop("discard", False):
            close_rec_ui()
            QTimer.singleShot(1500, start_replay)
            QFile.moveToTrash(str(path))
            notify("Enregistrement supprimé", "Il est dans la corbeille")
            if win.isVisible():
                win.history.refresh()
            return
        note_camera(path)
        close_rec_ui()
        QTimer.singleShot(1500, start_replay)
        if cfg["rec_sounds"]:                            # le fichier est terminé : le « ding » de fin ne peut pas y figurer
            sounds.play("stop")
        notify("Vidéo enregistrée", f"{Path(path).name}  ·  {int(seconds)} s", 3000)
        if cfg["rec_open_montage"]:
            QTimer.singleShot(200, lambda: open_montage(path))

    def on_rec_failed(message):
        state.pop("discard", None)
        close_rec_ui()
        QTimer.singleShot(1500, start_replay)
        tray.showMessage("L'enregistrement a échoué", message, QSystemTrayIcon.Warning, 6000)

    recorder.stopped.connect(on_rec_stopped)
    recorder.failed.connect(on_rec_failed)

    # ---------- raccourcis globaux ----------
    hotkey = Hotkey(app, lambda: QTimer.singleShot(0, start_capture))
    rec_hotkey = Hotkey(app, lambda: QTimer.singleShot(0, toggle_recording), REC_HOTKEY_ID)
    replay_hotkey = Hotkey(app, lambda: QTimer.singleShot(0, save_replay), REPLAY_HOTKEY_ID)

    def on_replay_hotkey_chosen(vk, mods):
        text = label_for(vk, mods)
        old = (cfg["replay_hotkey_vk"], cfg["replay_hotkey_mods"])
        if register(replay_hotkey, vk, mods, quiet=True):
            cfg.set("replay_hotkey_vk", vk)
            cfg.set("replay_hotkey_mods", mods)
            cfg.set("replay_hotkey_label", text)
            win.settings.replay_hotkey_result(True, text)
            win.record.set_replay_hotkey_text(text)
            set_replay(cfg["replay_on"] and replay.active)
        else:
            register(replay_hotkey, *old, quiet=True)
            win.settings.replay_hotkey_result(False, text, refusal_reason(vk, mods))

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

    def on_rec_hotkey_chosen(vk, mods):
        text = label_for(vk, mods)
        old = (cfg["rec_hotkey_vk"], cfg["rec_hotkey_mods"])
        if register(rec_hotkey, vk, mods, quiet=True):
            cfg.set("rec_hotkey_vk", vk)
            cfg.set("rec_hotkey_mods", mods)
            cfg.set("rec_hotkey_label", text)
            win.settings.rec_hotkey_result(True, text)
            refresh_texts()
        else:
            register(rec_hotkey, *old, quiet=True)
            win.settings.rec_hotkey_result(False, text, refusal_reason(vk, mods))

    # ---------- fenêtre et zone de notification ----------
    menu = QMenu()
    cap_act = QAction("Capturer", menu)
    rec_act = QAction("Enregistrer l'écran", menu)
    replay_act = QAction("Enregistrer le replay", menu)
    cam_act = QAction("Caméra", menu)
    cam_act.setCheckable(True)
    open_act = QAction("Ouvrir Cadre", menu)
    quit_act = QAction("Quitter", menu)

    def refresh_texts():
        win.set_hotkey_text(hotkey_text(), rec_hotkey_text())
        cap_act.setText(f"Capturer  ({hotkey_text()})")
        if not recorder.active:
            rec_act.setText(f"Enregistrer l'écran  ({rec_hotkey_text()})")

    def on_second_launch():
        conn = server.nextPendingConnection()
        if conn:
            conn.disconnected.connect(conn.deleteLater)
        show_window()

    def on_hidden_to_tray():
        if not cfg["tray_hint_shown"]:
            cfg.set("tray_hint_shown", True)
            tray.showMessage("Cadre reste actif", f"{hotkey_text()} : capturer.  {rec_hotkey_text()} : enregistrer l'écran.",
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
        if recorder.active:                              # laisse ffmpeg terminer proprement le fichier
            recorder.stop()
            recorder.wait()
        hotkey.unregister()
        rec_hotkey.unregister()
        replay_hotkey.unregister()
        replay.stop()
        tray.hide()
        app.quit()

    server.newConnection.connect(on_second_launch)
    win.hidden_to_tray.connect(on_hidden_to_tray)
    win.history.capture_requested.connect(start_capture)
    win.history.montage_requested.connect(open_montage)
    win.record.start_requested.connect(toggle_recording)
    win.settings.hotkey_changed.connect(on_hotkey_chosen)
    win.settings.rec_hotkey_changed.connect(on_rec_hotkey_chosen)
    win.settings.autostart_changed.connect(set_boot)
    cap_act.triggered.connect(start_capture)
    rec_act.triggered.connect(toggle_recording)
    open_act.triggered.connect(show_window)
    quit_act.triggered.connect(quit_app)
    cam_act.toggled.connect(set_camera)
    win.record.camera_toggled.connect(set_camera)
    replay_act.triggered.connect(save_replay)
    win.record.replay_toggled.connect(set_replay)
    win.settings.replay_hotkey_changed.connect(on_replay_hotkey_chosen)
    for a in (cap_act, rec_act, replay_act, cam_act, open_act):
        menu.addAction(a)
    menu.addSeparator()
    menu.addAction(quit_act)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: show_window() if r == QSystemTrayIcon.Trigger else None)
    tray.show()

    # l'encodeur (carte NVIDIA ou processeur) est détecté en arrière-plan : le démarrage reste instantané
    enc = _Encoder()
    enc.ready.connect(win.settings.set_encoder)
    def detect():
        name = detect_encoder() if ffmpeg_path() else None
        enc.ready.emit(name)
        if name:
            detect_dda(name)                             # testé d'avance : le premier enregistrement démarre sans attendre
    threading.Thread(target=detect, daemon=True).start()

    mic_loader = _Mics()
    mic_loader.ready.connect(win.record.set_mics)

    def load_mics(retries=0):
        def work():
            names = mics(refresh=True) if ffmpeg_path() else []
            mic_loader.ready.emit(names)
            # au démarrage de Windows, les micros (surtout virtuels, comme SteelSeries Sonar) arrivent parfois après Cadre :
            # on relit la liste un peu plus tard tant que le micro choisi n'y est pas
            for _ in range(retries):
                if not ffmpeg_path() or not cfg["rec_mic"] or find_mic(cfg["rec_mic"], names):
                    return
                time.sleep(10)
                names = mics(refresh=True)
                mic_loader.ready.emit(names)
            if cfg["rec_mic"] and not find_mic(cfg["rec_mic"], names):
                log(f"micro « {cfg['rec_mic']} » absent ; micros trouvés : {', '.join(names) or 'aucun'}")
        threading.Thread(target=work, daemon=True).start()

    win.record.refresh_mics.connect(lambda: load_mics())
    load_mics(retries=6)

    refresh_texts()
    registered = register(hotkey, cfg["hotkey_vk"], cfg["hotkey_mods"])
    log(f"raccourci {hotkey_text()} : {'enregistré' if registered else 'REFUSÉ (déjà utilisé ?)'}")
    if not registered:
        win.settings.hotkey_result(False, hotkey_text())
    rec_registered = register(rec_hotkey, cfg["rec_hotkey_vk"], cfg["rec_hotkey_mods"], quiet=registered is False)
    log(f"raccourci vidéo {rec_hotkey_text()} : {'enregistré' if rec_registered else 'REFUSÉ (déjà utilisé ?)'}")
    if not rec_registered:
        win.settings.rec_hotkey_result(False, rec_hotkey_text())
    if not register(replay_hotkey, cfg["replay_hotkey_vk"], cfg["replay_hotkey_mods"], quiet=True):
        win.settings.replay_hotkey_result(False, replay_text())
    replay_act.setText(f"Enregistrer le replay  ({replay_text()})")
    QTimer.singleShot(6000, start_replay)
    if cfg["cam_on"]:
        QTimer.singleShot(2000, lambda: set_camera(True))            # après le démarrage de Windows : micro et écrans prêts
    # mise à jour de Cadre : jamais pendant un film, une capture ou une annotation (autre fenêtre ouverte)
    def busy():
        return recorder.active or state["overlay"] is not None or any(
            w.isVisible() and w is not win and w is not state.get("camera") for w in QApplication.topLevelWidgets() if w.isWindow() and not isinstance(w, QMenu))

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
