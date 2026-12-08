"""Mini montage, hors écran : calcul du cadre 9:16, export coupé (copie et réencodage), export TikTok, fenêtre. Données temporaires."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="cadre-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from cadre.montage import Export, crop_box, out_path, parse_size, video_size
from cadre.recorder import ffmpeg_path, media_duration

app = QApplication([])

# cadre 9:16
assert crop_box(1920, 1080) == (656, 0, 608, 1080), crop_box(1920, 1080)
assert crop_box(1920, 1080, 0.0) == (0, 0, 608, 1080)
assert crop_box(1920, 1080, 1.0) == (1312, 0, 608, 1080)
assert crop_box(1080, 1920) == (0, 0, 1080, 1920)
x, y, w, h = crop_box(800, 2000, 0.5, 0.0)
assert (x, y, w) == (0, 0, 800) and h == 1422, (x, y, w, h)
assert parse_size("Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709, progressive), 2560x1440 [SAR 1:1 DAR 16:9]") == (2560, 1440)

ff = ffmpeg_path()
assert ff, "ffmpeg introuvable"
tmp = Path(tempfile.mkdtemp(prefix="cadre-montage-"))
src = str(tmp / "Capture test.mp4")
subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=6", "-f", "lavfi",
                "-i", "sine=f=440:d=6", "-c:v", "libx264", "-g", "60", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", src], check=True)
assert video_size(src) == (1280, 720)


def run(exp):
    res = {}
    exp.done.connect(lambda p: res.setdefault("ok", p))
    exp.failed.connect(lambda m: res.setdefault("err", m))
    exp.run()
    t0 = time.time()
    while not res and time.time() - t0 < 60:
        app.processEvents()
        time.sleep(0.02)
    assert "ok" in res, res
    return res["ok"]


a = run(Export(src, 0.0, 3.0))                    # début à zéro : copie
assert a.endswith("(coupé).mp4") and abs(media_duration(a) - 3.0) < 0.3, media_duration(a)
b = run(Export(src, 1.5, 4.0))                    # vrai début coupé : réencodage précis
assert b.endswith("(coupé 2).mp4") and abs(media_duration(b) - 2.5) < 0.15, media_duration(b)
c = run(Export(src, 1.0, 3.0, crop_box(1280, 720, 0.2)))
assert c.endswith("(TikTok).mp4") and video_size(c) == (1080, 1920) and abs(media_duration(c) - 2.0) < 0.15
assert out_path(src, "TikTok").endswith("(TikTok 2).mp4")

# fenêtre : se construit, mode TikTok, poignées
from cadre.ui.montage import MontageWindow
from cadre.ui.theme import QSS
app.setStyleSheet(QSS)
win = MontageWindow(src)
win.show()
t0 = time.time()
while not win.bar.duration and time.time() - t0 < 10:
    app.processEvents()
    time.sleep(0.02)
print("durée lue par le lecteur :", win.bar.duration)
win.mode.changed.emit("tiktok")
assert win.preview.tiktok and win.export_btn.text() == "Exporter pour TikTok"
assert win.preview.box() == crop_box(1280, 720)
t0 = time.time()
while win.preview.image.isNull() and time.time() - t0 < 5:
    app.processEvents()
    time.sleep(0.02)
print("image d'aperçu :", not win.preview.image.isNull())
win.preview.image = __import__("PySide6.QtGui").QtGui.QImage()
win.bar.seek.emit(3.0)                                # aperçu suit la barre, lecteur en pause
t0 = time.time()
while win.preview.image.isNull() and time.time() - t0 < 5:
    app.processEvents()
    time.sleep(0.02)
print("image après déplacement :", not win.preview.image.isNull(), win.player.position())
win.bar.start, win.bar.end = 1.0, 4.5
win.bar.range_changed.emit(1.0, 4.5)
for _ in range(20):
    app.processEvents()
    time.sleep(0.01)
win.grab().save(str(tmp / "montage.png"))
win.close()
print("OK", tmp)
