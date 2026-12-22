"""Charlie the pixel puppy: sprite (ported from charlie_desktop.py draw_dog to
QPainter, same grid, proportions and colours) and his reactions.

The sprite is drawn on a 1-pixel-per-unit image, scaled by a whole number
with nearest-neighbour sampling (so pixels stay sharp), then given a 1
physical-pixel light outline so the dark fur shows on the black pill.
"""
import math

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter

COL = dict(T="#c98c48", TD="#9a6330", K="#2a2321", CR="#f1d9a6", PK="#ff7b9c", E="#120d0c", W="#ffffff",
           GD="#ffcf40", RD="#d9263f")
EXTRA = dict(BONE="#f4efe6", BONE2="#cdbfa9", POP="#fff3c4", POP2="#f3c65a", BUCKET="#ffffff",
             GL="#1f2b4d", GLASS="#bfe3ff", UMB="#4a7bd9", UMB2="#2f56a8", HAND="#5b4636")
OUTLINE = QColor(236, 228, 214, 215)

GRID_W, GRID_H = 32, 32
# crop boxes (x, y, w, h) in grid units, fixed per pose so frames never jitter
CROP = {"sit": (0, 8, 32, 23), "sleep": (0, 21, 32, 10), "walk": (0, 9, 32, 22), "run": (0, 9, 32, 22)}

_colors = {}


def _c(name):
    c = _colors.get(name)
    if c is None:
        c = _colors[name] = QColor(COL.get(name) or EXTRA.get(name) or name)
    return c


def draw_dog(p, face=1, pose="sit", f=0, happy=False, tongue=False, glasses=False, blink=False,
             head_dy=0, look_up=False, tired=False, prop=None, chew=False):
    """Port of charlie_desktop.draw_dog onto a QPainter at 1 px per unit.

    New, optional extras (all default off): head_dy, look_up, tired, prop ('bone' | 'popcorn'), chew.
    """

    def R(x, y, w, h, col):
        if face < 0:
            x = 32 - x - w
        y += 6
        p.fillRect(QRect(x, y, w, h), _c(col))

    def head(hx, hy, closed=False):
        R(hx - 2, hy + 6, 7, 5, "T")
        R(hx, hy + 1, 9, 8, "T"); R(hx + 1, hy, 7, 1, "T")
        R(hx - 1, hy, 3, 6, "TD"); R(hx - 1, hy + 4, 3, 2, "K"); R(hx, hy + 6, 2, 1, "K")
        R(hx + 6, hy + 5, 6, 4, "K"); R(hx + 11, hy + 5, 2, 2, "E")
        if tongue:
            R(hx + 7, hy + 9, 5, 1, "K"); R(hx + 8, hy + 9, 2, 3, "PK")
        else:
            R(hx + 6, hy + 9, 5, 1, "CR")
        if glasses:
            R(hx + 3, hy + 2, 5, 4, "GL"); R(hx + 4, hy + 3, 3, 2, "GLASS"); R(hx, hy + 3, 3, 1, "GL")
        R(hx + 4, hy + 2, 3, 1, "K")
        if closed or blink:
            R(hx + 4, hy + 4, 3, 1, "E")
        elif happy:
            R(hx + 4, hy + 4, 1, 1, "E"); R(hx + 5, hy + 3, 1, 1, "E"); R(hx + 6, hy + 4, 1, 1, "E")
        elif look_up:
            R(hx + 5, hy + 2, 2, 2, "E"); R(hx + 6, hy + 2, 1, 1, "W")
        else:
            R(hx + 4, hy + 3, 2, 2, "E"); R(hx + 4, hy + 3, 1, 1, "W")
        R(hx - 2, hy + 7, 5, 2, "RD"); R(hx, hy + 9, 2, 2, "GD")
        if prop == "bone":  # held across the mouth, bobbing while chewing
            by = hy + 8 + (1 if chew else 0)
            R(hx + 6, by, 7, 1, "BONE"); R(hx + 6, by + 1, 7, 1, "BONE2")
            R(hx + 5, by - 1, 1, 3, "BONE"); R(hx + 13, by - 1, 1, 3, "BONE")
        if prop == "popcorn" and chew:
            R(hx + 12, hy + 8, 1, 1, "POP")

    if pose == "sit":
        R(1, 22 - (f % 2), 5, 2, "K")
        R(5, 14, 10, 9, "T"); R(5, 13, 5, 6, "K"); R(13, 12, 6, 11, "T")
        R(7, 22, 7, 2, "CR"); R(18, 18, 2, 5, "TD"); R(18, 23, 4, 1, "CR")
        R(15, 18, 3, 5, "T"); R(15, 23, 5, 1, "CR")
        head(16, 3 + head_dy)
        if prop == "umbrella":  # held over his back when it rains
            R(10, 6, 1, 9, "HAND"); R(4, 4, 13, 1, "UMB"); R(5, 3, 11, 1, "UMB"); R(7, 2, 7, 1, "UMB")
            R(4, 5, 2, 1, "UMB2"); R(9, 5, 3, 1, "UMB2"); R(15, 5, 2, 1, "UMB2")
        if prop == "popcorn":  # striped bucket between the front paws
            R(20, 18, 8, 1, "RD")
            R(21, 19, 6, 5, "BUCKET"); R(22, 19, 1, 5, "RD"); R(24, 19, 1, 5, "RD"); R(26, 19, 1, 5, "RD")
            R(21, 16, 2, 2, "POP"); R(23, 15, 2, 3, "POP"); R(25, 16, 2, 2, "POP"); R(22, 17, 1, 1, "POP2")
            R(25, 17, 1, 1, "POP2"); R(24, 15, 1, 1, "POP2")
        return
    if pose == "sleep":
        b = f % 2
        R(0, 21, 4, 3, "K")
        R(3, 17 - b, 16, 7 + b, "T"); R(4, 17 - b, 12, 3, "K"); R(13, 22, 7, 2, "CR")
        hx, hy = 19, 15
        R(hx - 2, hy + 3, 5, 5, "T"); R(hx, hy + 1, 8, 6, "T")
        R(hx - 1, hy + 1, 3, 5, "TD"); R(hx - 1, hy + 4, 3, 2, "K")
        R(hx + 5, hy + 3, 6, 4, "K"); R(hx + 10, hy + 3, 2, 2, "E")
        if tired:  # half-open droopy eye instead of a closed one
            R(hx + 4, hy + 2, 3, 1, "K"); R(hx + 4, hy + 3, 2, 1, "E")
        else:
            R(hx + 4, hy + 3, 3, 1, "E")
        R(hx + 3, hy + 7, 9, 2, "CR"); R(hx - 2, hy + 3, 2, 5, "RD"); R(hx - 2, hy + 7, 2, 2, "GD")
        return
    run, walk = pose == "run", pose == "walk"
    bob = -1 if (run and f % 2) else 0
    up = (f % 2) if (happy or run) else 1
    R(3, 10 + bob, 3, 2, "K")
    if up:
        R(2, 8 + bob, 2, 3, "K")
    else:
        R(1, 11 + bob, 3, 2, "K")
    R(5, 11 + bob, 15, 7, "T"); R(6, 11 + bob, 13, 3, "K"); R(7, 17 + bob, 10, 1, "CR")
    legs = [(9, 1), (15, 1), (6, 0), (18, 0)]
    lift = [[0, 1, 1, 0], [0, 0, 0, 0], [1, 0, 0, 1], [0, 0, 0, 0]][f % 4] if walk else [0, 0, 0, 0]
    dxs = ([1, -1, 2, -2] if f % 2 else [-2, 1, -2, 2]) if run else [0, 0, 0, 0]
    for i, (x, far) in enumerate(legs):
        lx = x + dxs[i]
        top = 18 + bob
        end = 23 - lift[i] - (1 if (run and i in (1, 3) and f % 2) else 0)
        R(lx, top, 3, max(1, end - top), "TD" if far else "T")
        R(lx, end, 4, 1, "CR")
    head(19, 4 + bob)


# ---------- rendering with cache ----------
_cache = {}


def set_outline(color):
    """Outline colour for the current theme (dark outline on the light theme)."""
    global OUTLINE
    if color != OUTLINE:
        OUTLINE = QColor(color)
        _cache.clear()


def sprite_image(scale, flip_v=False, **look):
    """QImage of Charlie at an integer `scale` (physical px per unit), outlined, cropped to the pose box."""
    scale = max(1, int(scale))
    key = (scale, flip_v, tuple(sorted(look.items())))
    img = _cache.get(key)
    if img is not None:
        return img
    pose = look.get("pose", "sit")
    cx, cy, cw, ch = CROP.get(pose, CROP["sit"])
    base = QImage(GRID_W, GRID_H + 2, QImage.Format_ARGB32_Premultiplied)
    base.fill(0)
    p = QPainter(base)
    p.setRenderHint(QPainter.Antialiasing, False)
    draw_dog(p, **look)
    p.end()
    base = base.copy(cx, cy, cw, ch)
    if flip_v:
        base = base.mirrored(False, True)
    big = base.scaled(cw * scale, ch * scale, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    # 1 physical pixel light outline (4-neighbour, crisp pixel-art look)
    sil = QImage(big)
    sp = QPainter(sil)
    sp.setCompositionMode(QPainter.CompositionMode_SourceIn)
    sp.fillRect(sil.rect(), OUTLINE)
    sp.end()
    out = QImage(big.width() + 2, big.height() + 2, QImage.Format_ARGB32_Premultiplied)
    out.fill(0)
    op = QPainter(out)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        op.drawImage(1 + dx, 1 + dy, sil)
    op.drawImage(1, 1, big)
    op.end()
    if len(_cache) > 300:
        _cache.pop(next(iter(_cache)))
    _cache[key] = out
    return out


def pose_height_units(pose):
    return CROP.get(pose, CROP["sit"])[3]


def pick_scale(box_h_phys, pose="sit", max_scale=6):
    """Largest whole-number scale whose sprite (plus outline) fits a box height in physical pixels."""
    return max(1, min(max_scale, int((box_h_phys - 2) // pose_height_units(pose))))


# ---------- reactions ----------
MOODS = ("sleep", "awake", "music_play", "music_pause", "video_play", "video_pause", "timer",
         "charging", "unplugged", "low", "timer_done")


class Charlie:
    """Turns a mood into a sprite look. Frame counter advances on the slow timer."""

    WIGGLE = 0.7
    JUMP_IN, JUMP_OUT = 0.45, 0.45

    def __init__(self):
        self.reduced_motion = False
        self.prefs = {"mode": "auto", "idle_pose": "sleep", "time_moods": True, "tricks": True}
        self.rain = False
        self.trick_kind = None
        self.trick_start = -10.0
        self.frame = 0
        self.mood = "sleep"
        self.wiggle_start = -10.0
        self.jump_start = None
        self.jump_len = 0.0

    def set_mood(self, mood):
        if mood != self.mood:
            self.mood = mood
            self.frame = 0

    def advance(self):
        self.frame += 1

    def wiggle(self, now):
        self.wiggle_start = now

    def trick(self, now, kind):
        if self.prefs.get("tricks", True):
            self.trick_kind, self.trick_start = kind, now

    def effective_mood(self, now_hour=None):
        """Apply your behaviour settings to the mood the island asked for."""
        import datetime
        m, mode = self.mood, self.prefs.get("mode", "auto")
        alerts = ("timer_done", "charging", "unplugged", "low", "call", "alert")
        if m in alerts:
            return m
        hour = datetime.datetime.now().hour if now_hour is None else now_hour
        if mode == "sleepy":
            return "sleep"
        if m == "sleep":
            if mode == "playful":
                return "play"
            if mode == "awake":
                return "awake"
            if self.prefs.get("time_moods", True):
                if hour >= 22 or hour < 6:
                    return "sleep"
                if 6 <= hour < 10:
                    return "morning"
            pose = self.prefs.get("idle_pose", "sleep")
            return {"sit": "awake", "lie": "lie"}.get(pose, "sleep")
        return m

    def start_jump(self, now, length):
        self.jump_start, self.jump_len = now, length

    def stop_jump(self):
        self.jump_start = None

    def interval_ms(self):
        """Slow-timer period for this mood (Charlie's idle frames)."""
        m = self.effective_mood()
        if self.prefs.get("mode") == "calm":
            return 900 if m in ("sleep", "low", "lie") else 500
        return {"sleep": 900, "low": 900, "lie": 900, "music_play": 125, "video_play": 150, "charging": 150,
                "timer_done": 150, "play": 140, "morning": 300, "call": 200}.get(m, 250)

    def busy(self, now):
        """True while a fast (60 FPS) effect is running."""
        return (now - self.wiggle_start < self.WIGGLE or self.jump_start is not None
                or now - self.trick_start < 1.0)

    def jump_state(self, now):
        """(out 0..1 = how far below the pill, arc in units, airborne) for the finished-timer jump."""
        if self.jump_start is None:
            return 0.0, 0.0, False
        t = now - self.jump_start
        L = self.jump_len
        if t >= L:
            self.jump_start = None
            return 0.0, 0.0, False
        if self.reduced_motion or self.prefs.get("mode") == "calm":
            return (1.0, 0.0, False) if t < L else (0.0, 0.0, False)
        if t < self.JUMP_IN:
            k = t / self.JUMP_IN
            return k, math.sin(math.pi * k) * 6, True
        if t > L - self.JUMP_OUT:
            k = (L - t) / self.JUMP_OUT
            return k, math.sin(math.pi * k) * 6, True
        return 1.0, 0.0, False

    def look(self, now):
        """Returns (look kwargs for sprite_image, dx_units, dy_units)."""
        f, m = self.frame, self.effective_mood()
        calm = self.prefs.get("mode") == "calm"
        blink = (now % 4.3) < 0.16
        lk = dict(pose="sit", f=0)
        dx = dy = 0
        if m == "sleep":
            lk = dict(pose="sleep", f=(f // 2) % 2)          # slow breathing
        elif m == "low":
            lk = dict(pose="sleep", f=(f // 2) % 2, tired=True)
        elif m == "lie":
            lk = dict(pose="sleep", f=(f // 2) % 2, tired=True)
        elif m == "morning":
            lk = dict(pose="sit", f=f // 2, happy=True, tongue=(f // 6) % 2 == 1)
        elif m == "play":  # trots back and forth inside the pill
            lk = dict(pose="walk", f=f, happy=True)
            pos = (f % 40)
            dx = pos - 10 if pos < 20 else 30 - pos
            lk["face"] = 1 if pos < 20 else -1
        elif m == "alert":
            lk = dict(pose="sit", f=f // 2, look_up=True, blink=blink)
        elif m == "call":
            lk = dict(pose="sit", f=f // 2, look_up=True, head_dy=-1 if (f // 3) % 2 else 0)
        elif m == "music_play":
            lk = dict(pose="sit", f=f // 2, happy=True, head_dy=0 if calm else (-1 if (f // 2) % 2 else 0))
        elif m == "music_pause":
            lk = dict(pose="sit", f=0, blink=blink)
        elif m == "video_play":
            chew = (f % 24) in (0, 1, 2, 3, 6, 7)             # a bite now and then
            lk = dict(pose="sit", f=0, prop="popcorn", chew=chew, tongue=(f % 24) in (2, 3), blink=blink and not chew)
        elif m == "video_pause":
            lk = dict(pose="sit", f=0, prop="popcorn", look_up=True)
        elif m == "timer":
            lk = dict(pose="sit", f=(f // 4) % 2, glasses=True)
        elif m == "charging":
            lk = dict(pose="sit", f=f // 3, prop="bone", chew=(f // 2) % 2 == 1, happy=True)
        elif m == "unplugged":
            lk = dict(pose="sit", f=0, look_up=True)
        elif m == "timer_done":
            lk = dict(pose="sit", f=f // 2, happy=True, tongue=True)
        else:  # awake
            lk = dict(pose="sit", f=0, blink=blink)
        if self.rain and lk.get("pose") == "sit" and not lk.get("prop"):
            lk["prop"] = "umbrella"
        out, arc, air = self.jump_state(now)
        if air:
            lk = dict(pose="run", f=1)
            dy = -arc
        if now - self.wiggle_start < self.WIGGLE:
            t = now - self.wiggle_start
            lk = dict(lk, happy=True, tongue=True, prop=lk.get("prop") if lk.get("pose") == "sit" else None)
            if lk.get("pose") == "sleep":
                lk = dict(pose="sit", f=int(t * 12), happy=True, tongue=True)
            lk["f"] = int(t * 12)
            dx = 0 if (self.reduced_motion or calm) else (1 if int(t * 14) % 2 else -1)
        t = now - self.trick_start
        if self.trick_kind and t < 1.0:
            if self.trick_kind == "spin":   # turns around on the spot
                lk = dict(pose="walk", f=int(t * 16), happy=True, face=1 if int(t * 7) % 2 == 0 else -1)
            else:                          # roll over: on his back in the middle of the trick
                lk = dict(pose="sleep", f=0, happy=True, flip_v=0.3 < t < 0.7)
        lk = {k: v for k, v in lk.items() if v not in (False, None, 0) or k in ("pose", "f")}
        return lk, dx, dy, out
