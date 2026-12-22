"""Colour themes for the island (no Qt import needed by callers until used)."""
from PySide6.QtGui import QColor

THEMES = {
    "black": dict(bg=(0, 0, 0), edge=(255, 255, 255, 26), text=(245, 245, 247), grey=(160, 160, 168),
                  dim=(110, 110, 118), chip=(38, 38, 42), chip_hot=(58, 58, 64), field=(22, 22, 25),
                  accent=(72, 214, 120), outline=(236, 228, 214, 215)),
    "midnight": dict(bg=(12, 18, 40), edge=(140, 170, 255, 40), text=(235, 240, 255), grey=(150, 165, 200),
                     dim=(100, 112, 150), chip=(28, 38, 70), chip_hot=(44, 58, 100), field=(18, 26, 52),
                     accent=(110, 170, 255), outline=(236, 228, 214, 215)),
    "graphite": dict(bg=(40, 40, 44), edge=(255, 255, 255, 30), text=(245, 245, 247), grey=(170, 170, 178),
                     dim=(125, 125, 132), chip=(60, 60, 66), chip_hot=(80, 80, 88), field=(30, 30, 34),
                     accent=(255, 176, 72), outline=(236, 228, 214, 215)),
    "light": dict(bg=(246, 246, 248), edge=(0, 0, 0, 40), text=(28, 28, 32), grey=(90, 90, 98),
                  dim=(140, 140, 148), chip=(226, 226, 232), chip_hot=(210, 210, 218), field=(255, 255, 255),
                  accent=(30, 150, 80), outline=(60, 45, 40, 200)),
}
NAMES = {"black": "Black", "midnight": "Midnight blue", "graphite": "Graphite", "light": "Light"}


def colors(name):
    t = THEMES.get(name, THEMES["black"])
    return {k: QColor(*v) for k, v in t.items()}
