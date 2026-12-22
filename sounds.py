"""Charlie's bark and whine, synthesised in code (nothing is downloaded).

The WAV files are generated once into %APPDATA%\\CharlieIsland\\sounds and
played asynchronously with winsound.
"""
import array
import math
import os
import random
import wave

RATE = 22050
VERSION = 2  # bump to regenerate after changing the synthesis


def _envelope(i, n, attack, release):
    a = int(attack * RATE)
    r = int(release * RATE)
    if i < a:
        return i / max(1, a)
    if i > n - r:
        return max(0.0, (n - i) / max(1, r))
    return 1.0


def _woof(dur=0.16, f0=520.0, f1=290.0, amp=0.55, seed=1):
    rnd = random.Random(seed)
    n = int(dur * RATE)
    out = []
    phase = 0.0
    lp = 0.0
    for i in range(n):
        t = i / n
        f = f0 + (f1 - f0) * (t ** 0.6)        # quick downward glide
        phase += 2 * math.pi * f / RATE
        tone = (math.sin(phase) + 0.55 * math.sin(2 * phase + 0.4) + 0.3 * math.sin(3 * phase + 1.1)
                + 0.15 * math.sin(4 * phase))
        noise = rnd.uniform(-1, 1)
        lp += 0.25 * (noise - lp)               # soft breath noise
        rough = 1 + 0.35 * math.sin(2 * math.pi * 38 * i / RATE)  # growl flutter
        s = (0.75 * tone * rough + 0.9 * lp * (1 - t)) * amp
        env = _envelope(i, n, 0.006, dur * 0.65) * (1 - 0.35 * t)
        out.append(s * env)
    return out


def bark_samples():
    gap = [0.0] * int(0.09 * RATE)
    return _woof(seed=1) + gap + _woof(0.14, 560, 320, 0.5, seed=2)


def yip_samples():
    """A single short, soft, high woof: the notification sound."""
    return _woof(0.11, 760, 520, 0.38, seed=3)


def whine_samples(dur=0.6):
    n = int(dur * RATE)
    out = []
    phase = 0.0
    for i in range(n):
        t = i / n
        f = 820 + 160 * math.sin(math.pi * t) - 120 * t + 18 * math.sin(2 * math.pi * 6.5 * i / RATE)
        phase += 2 * math.pi * f / RATE
        s = math.sin(phase) + 0.25 * math.sin(2 * phase) + 0.08 * math.sin(3 * phase)
        out.append(0.22 * s * _envelope(i, n, 0.07, 0.25))
    return out


def write_wav(path, samples):
    peak = max(1e-9, max(abs(s) for s in samples))
    k = 0.9 / peak if peak > 0.9 else 1.0
    data = array.array("h", (int(max(-1, min(1, s * k)) * 32767) for s in samples))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data.tobytes())


class Sounds:
    def __init__(self, folder, enabled=True):
        self.folder = folder
        self.enabled = enabled
        self.paths = {}
        try:
            os.makedirs(folder, exist_ok=True)
            for name, fn in (("bark", bark_samples), ("whine", whine_samples), ("yip", yip_samples)):
                p = os.path.join(folder, f"{name}_v{VERSION}.wav")
                if not os.path.exists(p):
                    write_wav(p, fn())
                self.paths[name] = p
        except OSError:
            self.paths = {}

    def play(self, name):
        if not self.enabled or name not in self.paths:
            return
        try:
            import winsound
            winsound.PlaySound(self.paths[name], winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:
            pass
