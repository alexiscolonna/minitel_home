#!/usr/bin/env python3
"""Render the screens to docs/screenshots/*.svg from the bytes sent to the Minitel.

The data shown is made up, so no settings, key or network is needed.
    python3 tools/screenshots.py
"""

import html
import pathlib
import sys
import time
import types
import unicodedata

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import minitel_home as m  # noqa: E402

GREY = ["#000", "#808080", "#b3b3b3", "#e6e6e6", "#666", "#999", "#ccc", "#fff"]
MARKS = {0x41: "\u0300", 0x42: "\u0301", 0x43: "\u0302", 0x48: "\u0308", 0x4B: "\u0327"}
NOW = time.struct_time((2026, 6, 15, 18, 42, 0, 0, 166, -1))


def svg(data):
    out, i, row, col, color, size, mosaic, mark = [], 0, 1, 1, 7, 0x4C, False, ""
    while i < len(data):
        byte = data[i]
        i += 1
        if byte == 0x1F:  # move the cursor
            row, col = data[i] - 0x40, data[i + 1] - 0x40
            i, color, size, mosaic = i + 2, 7, 0x4C, False
            continue
        if byte == 0x1B:  # colour or size
            code, i = data[i], i + 1
            color, size = (code - 0x40, size) if code < 0x48 else (color, code)
            continue
        if byte in (0x0E, 0x0F):
            mosaic = byte == 0x0E
            continue
        if byte == 0x19:  # accents and degree sign
            code, i = data[i], i + 1
            if code != 0x30:
                mark = MARKS[code]
                continue
            char = "°"
        elif byte < 32:
            continue
        else:
            char = chr(byte)
        if mosaic:
            bits = (byte - 0x20) & 0x1F | (0x20 if byte >= 0x60 else 0)
            for n in range(6):
                if bits >> n & 1:
                    out.append(f'<rect x="{(col - 1) * 16 + n % 2 * 8}" '
                               f'y="{(row - 1) * 20 + (0, 7, 13)[n // 2]}" width="8" '
                               f'height="{(7, 6, 7)[n // 2]}" fill="{GREY[color]}"/>')
            col += 1
        else:
            char, mark = unicodedata.normalize("NFC", char + mark), ""
            width = 2 if size in (0x4E, 0x4F) else 1
            height = 2 if size in (0x4D, 0x4F) else 1
            if char != " ":
                out.append(f'<text transform="translate({(col - 1) * 16 + 8 * width},'
                           f'{row * 20 - 4}) scale({width},{height})" '
                           f'fill="{GREY[color]}">{html.escape(char)}</text>')
            col += width
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -16 672 512" width="672" '
            'height="512" font-family="Menlo,Consolas,monospace" font-size="19" '
            'text-anchor="middle"><rect x="-16" y="-16" width="672" height="512" '
            'fill="#000"/>' + "".join(out) + "</svg>\n")


def main():
    # Fixed clock and sample data.
    m.time = types.SimpleNamespace(
        strftime=lambda fmt, t=None: time.strftime(fmt, t or NOW),
        localtime=lambda *a: NOW, strptime=time.strptime,
        time=lambda: time.mktime(NOW), monotonic=lambda: 0.0)
    m.CITY = "Paris"
    rain = [0, 0, 0.2, 0.8, 1.6, 2.8, 2.1, 1.0, 0.4, 0, 0, 0]
    weather = {
        "temp": 19, "humidity": 62, "wind": 14, "code": 2, "night": False,
        "sun": ("05:46", "21:57"),
        "days": [("2026-06-15", 2, 14, 22), ("2026-06-16", 61, 13, 19),
                 ("2026-06-17", 3, 12, 20), ("2026-06-18", 0, 15, 26)],
        "hours": [((18 + i) % 24, mm, 19 - i // 2) for i, mm in enumerate(rain)],
    }
    m.get_weather = lambda: weather
    m.get_metro = lambda: ("M1 - Bastille", {"La Défense": [2, 6],
                                            "Château de Vincennes": [4, 9]}, None)
    folder = ROOT / "docs" / "screenshots"
    folder.mkdir(parents=True, exist_ok=True)

    def save(name, screen):
        (folder / f"{name}.svg").write_text(svg(screen.data), encoding="utf-8")

    for view in m.WIDGETS:
        m.view = view
        save({"meteo": "weather", "ephemeride": "almanac", "metro": "metro"}[view], m.home_page())
    m.view, m.alerting = "meteo", True
    save("umbrella", m.home_page())
    m.alerting = False
    m.inbox.update(text="Dinner is ready, come down!", at="18h42")
    save("message", m.home_page())
    m.inbox.update(text=None)
    save("rain", m.rain_page())


if __name__ == "__main__":
    main()
