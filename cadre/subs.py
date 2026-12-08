"""Sous-titres : mots horodatés, regroupés en phrases selon un style (modèles de Tom), mise en page, fichiers .ass / .srt.
Aucune interface ici. La même mise en page sert à l'aperçu (QPainter) et à l'incrustation (ffmpeg + libass) :
ce qu'on voit dans la fenêtre est ce qui sort dans la vidéo."""
import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import ASSETS

FONTS = ASSETS / "fonts"
FONT_FILES = {900: "Montserrat-Black.ttf", 800: "Montserrat-ExtraBold.ttf"}
FONT_NAMES = {900: "Montserrat Black", 800: "Montserrat ExtraBold"}
# libass donne à la police une hauteur totale = (winAscent + winDescent) de Montserrat : 1109 + 453 pour 1000.
# Pour obtenir la même taille de lettres que l'aperçu (taille « em »), la taille ASS est donc 1,562 fois plus grande.
ASS_K = 1.562
WIN_ASCENT = 1.109

# Les 4 modèles de Tom (D:\Claude\shorts-robrun\styles), pensés pour une vidéo 1080 x 1920.
STYLES = {
    "rob-run": dict(label="Rob Run", mode="karaoke", accent="#C6F135", size=72, y=1240, width=800, weight=900,
                    stroke=12, max_chars=18, max_words=3),
    "one-word": dict(label="Un mot", mode="one-word", accent="#C8F53C", size=83, y=1240, width=780, weight=800,
                     stroke=8, max_chars=40, max_words=1, shadow=True),
    "underlined": dict(label="Souligné", mode="underlined", accent="#FF7A59", size=59, y=1180, width=780, weight=800,
                       stroke=0, max_chars=30, max_words=5, bar=15, upcoming=0.7),
    "documentary": dict(label="Documentaire", mode="documentary", accent="#C8F53C", size=48, y=1240, width=780,
                        weight=800, stroke=0, max_chars=44, max_words=8, box=(12, 12, 12, 0.62)),
}
DEFAULT_STYLE = "rob-run"
CASES = {"asis": "Comme dit", "first": "Majuscule au début", "words": "Majuscule à chaque mot",
         "upper": "TOUT EN MAJUSCULES", "lower": "tout en minuscules"}
GAP_BREAK = 0.7          # silence qui coupe une phrase (s)
LINGER = 0.3             # une phrase reste un peu après son dernier mot, sans chevaucher la suivante
MIN_WORD = 0.08


@dataclass
class Word:
    t: str
    s: float
    e: float
    o: dict = None       # réglages propres à cette phrase (style, size, accent, case, pos) ; None = ceux de la vidéo


@dataclass
class Cue:
    words: list = field(default_factory=list)      # indices dans Project.words
    start: float = 0.0
    end: float = 0.0


@dataclass
class Project:
    words: list = field(default_factory=list)
    style: str = DEFAULT_STYLE
    size: float = 1.0            # multiplicateur de taille
    accent: str = ""             # vide = couleur du modèle
    pos: list = None             # [x, y] centre du bloc, en fraction de l'image ; None = place du modèle
    case: str = "asis"         # asis | first | words | upper | lower (voir CASES)
    splits: list = field(default_factory=list)     # coups de ciseau (s)
    removed: list = field(default_factory=list)    # morceaux de vidéo enlevés [[début, fin], …]

    # ---------- ciseau : morceaux de vidéo ----------
    def segments(self, dur):
        pts = [0.0] + [t for t in sorted(self.splits) if 0 < t < dur] + [dur]
        return [(a, b, self.is_removed((a + b) / 2)) for a, b in zip(pts, pts[1:]) if b - a > 1e-3]

    def is_removed(self, t):
        return any(a <= t < b for a, b in self.removed)

    def split(self, t, dur):
        if 0.05 < t < dur - 0.05 and all(abs(t - x) > 0.05 for x in self.splits):
            self.splits.append(round(t, 3))
            self.splits.sort()

    def toggle(self, a, b):
        """Enlève le morceau [a, b] de la vidéo, ou le remet s'il était enlevé."""
        m = (a + b) / 2
        if self.is_removed(m):
            out = []
            for x, y in self.removed:
                if x <= m < y:
                    out += [r for r in ([x, a], [b, y]) if r[1] - r[0] > 1e-3]
                else:
                    out.append([x, y])
            self.removed = out
        else:
            self.removed = merge(self.removed + [[a, b]])

    def keep(self, dur):
        """Parties gardées [(début, fin)] dans l'ordre."""
        out, t = [], 0.0
        for a, b in merge(self.removed):
            if a > t:
                out.append((t, min(a, dur)))
            t = max(t, b)
        if t < dur:
            out.append((t, dur))
        return [(a, b) for a, b in out if b - a > 0.02]

    # ---------- annuler (Ctrl+Z) ----------
    FIELDS = ("style", "size", "accent", "pos", "case", "splits", "removed")

    def snapshot(self):
        return copy.deepcopy(([(w.t, w.s, w.e, w.o) for w in self.words], [getattr(self, f) for f in self.FIELDS]))

    def restore(self, snap):
        words, vals = copy.deepcopy(snap)
        self.words = [Word(*w) for w in words]
        for f, v in zip(self.FIELDS, vals):
            setattr(self, f, v)

    # ---------- fichier à côté de la vidéo ----------
    @staticmethod
    def path_for(video):
        p = Path(video)
        return p.with_name(p.stem + ".sous-titres.json")

    def save(self, video):
        d = dict(words=[[w.t, round(w.s, 3), round(w.e, 3)] + ([w.o] if w.o else []) for w in self.words], style=self.style, size=self.size,
                 accent=self.accent, pos=self.pos, case=self.case,
                 splits=self.splits, removed=self.removed)
        self.path_for(video).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, video):
        p = cls.path_for(video)
        if not p.exists():
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            pr = cls(words=[Word(*w[:3], w[3] if len(w) > 3 else None) for w in d.get("words", [])])
            pr.style = d.get("style") if d.get("style") in STYLES else DEFAULT_STYLE
            pr.size = float(d.get("size", 1.0))
            pr.accent = d.get("accent", "")
            pr.pos = d.get("pos")
            pr.case = d.get("case") if d.get("case") in CASES else ("upper" if d.get("upper") else "asis")
            pr.splits = [float(x) for x in d.get("splits", [])]
            pr.removed = [[float(a), float(b)] for a, b in d.get("removed", [])]
            return pr
        except (ValueError, TypeError, OSError):
            return None

    # ---------- style ----------
    def st(self):
        s = dict(STYLES[self.style])
        if self.accent:
            s["accent"] = self.accent
        return s

    def cues(self, style=None):
        return group(self, style)

    # ---------- réglages par phrase (« Appliquer à toutes » décoché, comme CapCut) ----------
    OVERRIDES = ("style", "size", "accent", "case", "pos")

    def view(self, o):
        """Réglages vus par une phrase : ceux de la vidéo, remplacés par ceux de la phrase."""
        if not o:
            return self
        v = copy.copy(self)
        for k, val in o.items():
            if k in self.OVERRIDES:
                setattr(v, k, val)
        if "style" in o and "accent" not in o:
            v.accent = ""
        return v

    def cue_view(self, cue):
        return self.view(self.words[cue.words[0]].o)

    def set_all(self, key, value):
        """Réglage pour toute la vidéo : il remplace aussi celui des phrases réglées à part."""
        setattr(self, key, value)
        if key == "style":
            self.accent = ""
        for w in self.words:
            if w.o:
                w.o.pop(key, None)
                if key == "style":
                    w.o.pop("accent", None)
                w.o = w.o or None

    def set_cue(self, cue, key, value):
        for i in cue.words:
            w = self.words[i]
            w.o = dict(w.o or {})
            w.o[key] = value
            if key == "style":
                w.o.pop("accent", None)

    # ---------- modifications (les phrases sont recalculées à partir des mots) ----------
    def sort(self):
        self.words.sort(key=lambda w: w.s)

    def set_text(self, cue, text):
        """Remplace le texte d'une phrase. Même nombre de mots : chaque mot garde son moment. Sinon le temps de
        la phrase est réparti selon la longueur des mots. Texte vide : la phrase est supprimée."""
        old = [self.words[i] for i in cue.words]
        tokens = text.split()
        start, end = old[0].s, old[-1].e
        for i in sorted(cue.words, reverse=True):
            del self.words[i]
        if not tokens:
            return
        if len(tokens) == len(old):
            new = [Word(t, w.s, w.e, w.o) for t, w in zip(tokens, old)]
        else:
            new = spread(tokens, start, end)
            for w in new:
                w.o = copy.deepcopy(old[0].o)
        self.words.extend(new)
        self.sort()

    def count(self, word, exclude=()):
        k = norm(word)
        return sum(1 for n, w in enumerate(self.words) if n not in exclude and norm(w.t) == k)

    def replace_all(self, old, new):
        """Remplace un mot partout (même mot sans tenir compte des majuscules ni de la ponctuation) ;
        la ponctuation de chaque endroit est gardée. Renvoie le nombre de remplacements."""
        k, n = norm(old), 0
        core = new.strip(PUNCT)
        for w in self.words:
            if norm(w.t) == k and w.t.strip(PUNCT) != core:
                end = w.t[len(w.t.rstrip(PUNCT)):]
                w.t = core + end
                n += 1
        return n

    def shift(self, cue, dt, lo=0.0, hi=None):
        ws = [self.words[i] for i in cue.words]
        dt = max(dt, lo - ws[0].s)
        if hi is not None:
            dt = min(dt, hi - ws[-1].e)
        for w in ws:
            w.s += dt
            w.e += dt
        self.sort()

    def retime(self, cue, start, end):
        """Étire ou resserre une phrase : ses mots gardent leurs proportions."""
        ws = [self.words[i] for i in cue.words]
        a, b = ws[0].s, ws[-1].e
        end = max(end, start + MIN_WORD * len(ws))
        k = (end - start) / max(1e-3, b - a)
        for w in ws:
            w.s, w.e = start + (w.s - a) * k, start + (w.e - a) * k
        self.sort()

    def add(self, t, text="Texte", dur=1.2):
        self.words.extend(spread(text.split() or ["Texte"], t, t + dur))
        self.sort()


PUNCT = ",.;:!?…«»\"'()"


def norm(t):
    return t.strip(PUNCT).lower()


def merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def pieces(a, b, keep):
    """Moments de [a, b] (temps de la vidéo d'origine) qui restent après les coups de ciseau, en temps de la vidéo
    exportée : [(début, fin)]."""
    out, offset = [], 0.0
    for ka, kb in keep:
        x, y = max(a, ka), min(b, kb)
        if y - x > 0.01:
            out.append((x - ka + offset, y - ka + offset))
        offset += kb - ka
    return out


def spread(tokens, start, end):
    total = sum(len(t) + 1 for t in tokens)
    out, t = [], start
    for tok in tokens:
        d = (end - start) * (len(tok) + 1) / total
        out.append(Word(tok, t, t + d))
        t += d
    return out


def group(project, force=None):
    """Phrases affichées ensemble : coupées par le nombre de mots, de lettres, un silence, une fin de phrase,
    ou un changement de réglages propres. force : style imposé (fichier .srt)."""
    words = project.words
    cues, cur, chars = [], [], 0
    st = force or project.st()
    for i, w in enumerate(words):
        if cur:
            prev = words[cur[-1]]
            if (len(cur) >= st["max_words"] or (not force and w.o != words[cur[0]].o) or chars + 1 + len(w.t) > st["max_chars"] or w.s - prev.e > GAP_BREAK
                    or re.search(r"[.!?…]$", prev.t)):
                cues.append(cur)
                cur, chars = [], 0
        if not cur and not force:
            st = project.view(w.o).st()
        cur.append(i)
        chars += len(w.t) + (1 if chars else 0)
    if cur:
        cues.append(cur)
    out = []
    for k, idx in enumerate(cues):
        first, last = words[idx[0]], words[idx[-1]]
        nxt = words[cues[k + 1][0]].s if k + 1 < len(cues) else last.e + LINGER
        out.append(Cue(idx, first.s, max(last.e, min(nxt, last.e + LINGER))))
    return out


# ---------------------------------------------------------------- mise en page
def scale_for(w, h):
    """Les modèles sont faits pour 1080 x 1920 : on garde la même taille par rapport au petit côté."""
    return min(w, h) / 1080


def default_pos(st, w, h):
    return [0.5, st["y"] / 1920 if h >= w else 0.80]


@dataclass
class Placed:
    i: int            # indice du mot dans Project.words
    text: str
    x: float          # gauche
    base: float       # ligne de base
    w: float


def layout(project, cue, w, h, measure):
    """Place les mots d'une phrase. measure(texte, em, weight) -> largeur en pixels. Renvoie (mots, em, boîte)."""
    project = project.cue_view(cue)
    st = project.st()
    k = scale_for(w, h)
    em = st["size"] * k * project.size
    weight = st["weight"]
    limit = st["width"] * k * max(1.0, project.size)
    space = measure(" ", em, weight)
    texts = [(i, shown(project, project.words[i].t, k == 0)) for k, i in enumerate(cue.words)]
    lines, cur, cur_w = [], [], 0.0
    for i, t in texts:
        tw = measure(t, em, weight)
        if cur and cur_w + space + tw > limit:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0.0
        cur_w += (space if cur else 0) + tw
        cur.append((i, t, tw))
    if cur:
        lines.append((cur, cur_w))
    lh = em * (1.25 if st["mode"] == "documentary" else 1.12)
    cx, cy = project.pos or default_pos(st, w, h)
    cx, cy = cx * w, cy * h
    top = cy - lh * len(lines) / 2
    placed = []
    for n, (items, lw) in enumerate(lines):
        x = cx - lw / 2
        base = top + n * lh + em * 0.86            # ligne de base : la hauteur des capitales (~0,7 em) centrée dans la ligne
        for i, t, tw in items:
            placed.append(Placed(i, t, x, base, tw))
            x += tw + space
    left = min(p.x for p in placed)
    right = max(p.x + p.w for p in placed)
    box = (left - em * 0.35, top - em * 0.05, right - left + em * 0.7, lh * len(lines) + em * 0.1)
    return placed, em, box


def shown(project, t, first=False):
    """Texte affiché : sans virgules ni points en fin de mot (style TikTok), « ? » « ! » et « … » gardés ;
    un nombre comme 3,5 reste intact."""
    t = t.replace("{", "(").replace("}", ")")
    if not t.endswith("..."):
        t = re.sub(r"[,.;:]+$", "", t) or t
    c = project.case
    if c == "upper":
        return t.upper()
    if c == "lower":
        return t.lower()
    if c == "words" or (c == "first" and first):
        return t[:1].upper() + t[1:]
    return t


def active_word(cue, words, t):
    """Indice (dans cue.words) du mot en cours au temps t : le dernier mot déjà commencé."""
    n = 0
    for k, i in enumerate(cue.words):
        if words[i].s <= t + 1e-6:
            n = k
    return n


# ---------------------------------------------------------------- fichiers
def ass_time(t):
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_color(hexcolor):
    c = hexcolor.lstrip("#")
    return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&".upper()


def ass_alpha(opacity):
    return f"&H{int(round((1 - opacity) * 255)):02X}&"


def to_ass(project, w, h, measure, keep):
    """Fichier ASS (libass) pour une vidéo w x h. keep : parties gardées de la vidéo (voir Project.keep)."""
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 2",
        "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
    ]
    for wt, name in FONT_NAMES.items():
        head.append(f"Style: W{wt},{name},100,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,0,0,"
                    "7,0,0,0,1")
    head += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    ev = []
    white = ass_color("#FFFFFF")
    cur = {}

    def add(layer, a, b, tags, text):
        for x, y in pieces(a, b, keep):
            ev.append(f"Dialogue: {layer},{ass_time(x)},{ass_time(y)},{cur['sname']},,0,0,0,,{{{tags}}}{text}")

    for cue in project.cues():
        placed, em, box = layout(project, cue, w, h, measure)
        view = project.cue_view(cue)
        st = view.st()
        cur["sname"] = f"W{st['weight']}"
        accent = ass_color(st["accent"])
        fs = em * ASS_K
        bord = st["stroke"] * view.size * scale_for(w, h) / 2

        def word_tags(p, color, extra=""):
            return (f"\\an7\\pos({p.x:.1f},{p.base - em * WIN_ASCENT:.1f})\\fs{fs:.1f}\\bord{bord:.1f}\\shad0"
                    f"\\1c{color}\\3c&H000000&{extra}")

        mode = st["mode"]
        if mode == "documentary":
            bx, by, bw, bh = box
            r, g, b, a = st["box"]
            add(0, cue.start, cue.end, f"\\an7\\pos({bx:.1f},{by:.1f})\\p1\\bord0\\shad0\\1c{ass_color(f'#{r:02x}{g:02x}{b:02x}')}"
                f"\\1a{ass_alpha(a)}", f"m 0 0 l {bw:.1f} 0 {bw:.1f} {bh:.1f} 0 {bh:.1f}")
            for p in placed:
                add(1, cue.start, cue.end, word_tags(p, white), p.text)
            continue
        if mode == "one-word":
            sh = max(1.0, em * 0.05)
            for p in placed:
                y = p.base - em * WIN_ASCENT
                add(1, cue.start, cue.end, f"\\an7\\move({p.x:.1f},{y + em * 0.22:.1f},{p.x:.1f},{y:.1f},0,120)"
                    f"\\fs{fs:.1f}\\bord{bord:.1f}\\shad{sh:.1f}\\4c&H000000&\\4a&H60&\\1c{white}\\3c&H000000&"
                    f"\\alpha&HFF&\\t(0,120,\\alpha&H00&)", p.text)
            continue
        # karaoke (Rob Run) et souligné : un état par mot dit
        times = [project.words[i].s for i in cue.words]
        times[0] = cue.start
        for k in range(len(placed)):
            a = times[k]
            b = times[k + 1] if k + 1 < len(placed) else cue.end
            for j, p in enumerate(placed):
                if mode == "karaoke":
                    add(1, a, b, word_tags(p, accent if j == k else white), p.text)
                else:
                    extra = "" if j <= k else f"\\1a{ass_alpha(st['upcoming'])}\\3a{ass_alpha(st['upcoming'])}"
                    add(1, a, b, word_tags(p, white, extra), p.text)
            if mode == "underlined":
                p = placed[k]
                bh = st["bar"] * view.size * scale_for(w, h)
                add(0, a, b, f"\\an7\\pos({p.x:.1f},{p.base + em * 0.12:.1f})\\p1\\bord0\\shad0\\1c{accent}"
                    f"\\fscx0\\t(0,200,\\fscx100)", f"m 0 0 l {p.w:.1f} 0 {p.w:.1f} {bh:.1f} 0 {bh:.1f}")
    return "\n".join(head + ev) + "\n"


def srt_time(t):
    ms = max(0, int(round(t * 1000)))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(project, keep):
    """Fichier .srt classique (phrases de 44 lettres au plus), lisible par YouTube, TikTok, Premiere, VLC…"""
    out, n = [], 0
    for cue in group(project, STYLES["documentary"]):
        p = pieces(cue.start, cue.end, keep)
        if not p or p[-1][1] - p[0][0] < 0.05:
            continue
        n += 1
        text = " ".join(project.words[i].t for i in cue.words)
        out.append(f"{n}\n{srt_time(p[0][0])} --> {srt_time(p[-1][1])}\n{text}\n")
    return "\n".join(out)


# ---------------------------------------------------------------- polices (Qt), pour mesurer et dessiner l'aperçu
_qt = {}


def qt_font(weight):
    """Police Montserrat chargée depuis assets/fonts, en taille 100 px (on met à l'échelle ensuite)."""
    from PySide6.QtGui import QFont, QFontDatabase
    if weight not in _qt:
        fid = QFontDatabase.addApplicationFont(str(FONTS / FONT_FILES[weight]))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        f = QFont(fams[0] if fams else "Arial")
        f.setPixelSize(100)
        f.setWeight(QFont.Weight(weight))
        f.setKerning(True)
        f.setHintingPreference(QFont.PreferNoHinting)
        _qt[weight] = f
    return _qt[weight]


def qt_measure(text, em, weight):
    from PySide6.QtGui import QFontMetricsF
    key = ("fm", weight)
    if key not in _qt:
        _qt[key] = QFontMetricsF(qt_font(weight))
    return _qt[key].horizontalAdvance(text) * em / 100
