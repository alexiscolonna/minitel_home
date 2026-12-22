#!/usr/bin/env python3
"""Ecran d'accueil pour un Minitel branché sur un Raspberry Pi.

    python3 minitel_home.py --preview            # affiche l'écran ici, sans Minitel
    python3 minitel_home.py --port /dev/ttyUSB0  # pilote le vrai Minitel
"""

import argparse
import datetime
import html
import http.server
import json
import pathlib
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

# --- Settings ---------------------------------------------------------------
# Do not edit these here: copy config.example.json to config.json and edit that.
CONFIG_FILE = pathlib.Path(__file__).with_name("config.json")
DEFAULTS = {
    "city": "Paris", "latitude": 48.8566, "longitude": 2.3522,
    "prim_key": "", "metro_stop": "", "metro_line": "", "metro_name": "METRO",
    "web_port": 8080,
}


def load_config(path=CONFIG_FILE):
    config = dict(DEFAULTS)
    try:
        config.update(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError) as error:
        print(f"Cannot read {path.name}: {error}", file=sys.stderr, flush=True)
    return config


CONFIG = load_config()
CITY = str(CONFIG["city"])
LATITUDE, LONGITUDE = CONFIG["latitude"], CONFIG["longitude"]


# --- Videotex codes ---------------------------------------------------------
BLACK, RED, GREEN, YELLOW, BLUE, MAGENTA, CYAN, WHITE = range(8)
NORMAL, DOUBLE_HEIGHT, DOUBLE_WIDTH, DOUBLE = 0x4C, 0x4D, 0x4E, 0x4F
ACCENTS = {"\u0300": 0x41, "\u0301": 0x42, "\u0302": 0x43, "\u0308": 0x48}

# Function keys arrive as 0x13 followed by one of these.
KEYS = {0x41: "ENVOI", 0x42: "RETOUR", 0x43: "REPETITION", 0x44: "GUIDE",
        0x45: "ANNULATION", 0x46: "SOMMAIRE", 0x47: "CORRECTION",
        0x48: "SUITE", 0x49: "CONNEXION"}

# Chiffres de l'horloge, 5x6 pixels.
FONT = {
    "0": [".XXX.", "X...X", "X...X", "X...X", "X...X", ".XXX."],
    "1": ["..X..", ".XX..", "..X..", "..X..", "..X..", ".XXX."],
    "2": [".XXX.", "X...X", "...X.", "..X..", ".X...", "XXXXX"],
    "3": ["XXXX.", "....X", ".XXX.", "....X", "....X", "XXXX."],
    "4": ["X..X.", "X..X.", "X..X.", "XXXXX", "...X.", "...X."],
    "5": ["XXXXX", "X....", "XXXX.", "....X", "....X", "XXXX."],
    "6": [".XXX.", "X....", "XXXX.", "X...X", "X...X", ".XXX."],
    "7": ["XXXXX", "....X", "...X.", "..X..", ".X...", ".X..."],
    "8": [".XXX.", "X...X", ".XXX.", "X...X", "X...X", ".XXX."],
    "9": [".XXX.", "X...X", "X...X", ".XXXX", "....X", ".XXX."],
    ":": ["..", "XX", "..", "..", "XX", ".."],
    "-": ["...", "...", "XXX", "...", "...", "..."],
}

JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
        "août", "septembre", "octobre", "novembre", "décembre"]


def encode(text):
    """Turn text into Minitel bytes, keeping French accents."""
    out = bytearray()
    for char in text:
        base, *marks = unicodedata.normalize("NFD", char)
        if marks and marks[0] in ACCENTS and base in "aeiou":
            out += bytes([0x19, ACCENTS[marks[0]], ord(base)])
        elif char == "ç":
            out += b"\x19\x4bc"
        elif char == "°":
            out += b"\x19\x30"
        else:
            code = ord(base)
            out.append(code if 32 <= code < 127 else ord("?"))
    return bytes(out)


class Screen:
    """Collects the bytes to send, plus a 40x24 copy for --preview."""

    def __init__(self, clear=True):
        self.data = bytearray(b"\x14")  # cursor off
        if clear:
            self.data += b"\x0c"
        self.grid = [[" "] * 40 for _ in range(24)]

    def text(self, row, col, text, color=WHITE, size=NORMAL):
        width = 2 if size in (DOUBLE_WIDTH, DOUBLE) else 1
        text = text[: (41 - col) // width]
        # US row col: move the cursor (this also resets colour and size).
        self.data += bytes([0x1F, 0x40 + row, 0x40 + col, 0x1B, 0x40 + color])
        if size != NORMAL:
            self.data += bytes([0x1B, size])
        self.data += encode(text)
        for i, char in enumerate(text):
            self.grid[row - 1][col - 1 + i * width] = char

    def center(self, row, text, color=WHITE, size=NORMAL):
        width = 2 if size in (DOUBLE_WIDTH, DOUBLE) else 1
        self.text(row, max(1, (40 - len(text) * width) // 2 + 1), text, color, size)

    def pixels(self, row, col, bitmap, color=WHITE):
        """Draw a bitmap with mosaic characters (2x3 pixels per cell)."""
        height, width = len(bitmap), len(bitmap[0])
        for top in range(0, height, 3):
            y = row + top // 3
            self.data += bytes([0x1F, 0x40 + y, 0x40 + col, 0x0E, 0x1B, 0x40 + color])
            for x in range(0, width, 2):
                bits = 0
                for i, (dx, dy) in enumerate((dx, dy) for dy in range(3) for dx in range(2)):
                    if top + dy < height and x + dx < width and bitmap[top + dy][x + dx] == "X":
                        bits |= 1 << i
                # The sixth pixel is stored in bit 6, not bit 5.
                code = 0x20 + (bits & 0x1F) + (0x40 if bits & 0x20 else 0)
                self.data.append(code)
                self.grid[y - 1][col - 1 + x // 2] = sextant(bits)
            self.data.append(0x0F)  # back to text mode

    def rule(self, row, color=BLUE):
        self.text(row, 1, "-" * 40, color)

    def preview(self):
        border = "+" + "-" * 40 + "+"
        return "\n".join([border] + ["|" + "".join(r) + "|" for r in self.grid] + [border])


def sextant(bits):
    """Unicode look-alike of a mosaic character."""
    special = {0: " ", 21: "▌", 42: "▐", 63: "█"}
    if bits in special:
        return special[bits]
    return chr(0x1FB00 + bits - 1 - (bits > 21) - (bits > 42))


def big_bitmap(text, scale=2, gap=2):
    """Grands chiffres : chaque pixel de FONT devient un carré de côté scale."""
    rows = [("." * gap).join("".join(p * scale for p in FONT[c][y]) for c in text)
            for y in range(6)]
    return [r for r in rows for _ in range(scale)]


# --- Météo ------------------------------------------------------------------
_cache = {"data": None, "until": 0.0, "ok": 0.0}


def get_weather():
    """Current weather for CITY, or None. Cached so the screen stays quick."""
    if time.monotonic() < _cache["until"]:
        return _cache["data"]
    url = ("https://api.open-meteo.com/v1/forecast"
           f"?latitude={LATITUDE}&longitude={LONGITUDE}"
           "&models=meteofrance_seamless&timezone=auto&forecast_days=4"
           "&current=temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code,is_day"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset"
           "&hourly=precipitation,temperature_2m&forecast_hours=12")
    try:
        with urllib.request.urlopen(url, timeout=12) as reply:
            data = json.load(reply)
        now, day = data["current"], data["daily"]
        weather = {
            "temp": round(now["temperature_2m"]),
            "humidity": round(now["relative_humidity_2m"]),
            "wind": round(now["wind_speed_10m"]),
            "code": now["weather_code"],
            "night": not now["is_day"],
            "days": [(d, c, round(lo), round(hi)) for d, c, lo, hi in zip(
                day["time"], day["weather_code"],
                day["temperature_2m_min"], day["temperature_2m_max"])],
        }
        weather["sun"] = (day.get("sunrise", [""])[0][11:16], day.get("sunset", [""])[0][11:16])
        hours = data["hourly"]
        weather["hours"] = [(int(t[11:13]), mm or 0.0, round(temp)) for t, mm, temp in zip(
            hours["time"], hours["precipitation"], hours["temperature_2m"])]
        _cache.update(data=weather, until=time.monotonic() + 900, ok=time.monotonic())
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("Meteo :", type(error).__name__, error, file=sys.stderr, flush=True)
        # On garde la dernière météo reçue pendant 3 heures au plus.
        if time.monotonic() - _cache["ok"] > 3 * 3600:
            _cache["data"] = None
        _cache["until"] = time.monotonic() + 60
    return _cache["data"]


def describe(code):
    """(icon name, French label) for a WMO weather code."""
    for codes, icon, label in (
            ((0,), "soleil", "Ensoleillé"),
            ((1, 2), "eclaircies", "Eclaircies"),
            ((3,), "nuage", "Couvert"),
            ((45, 48), "brouillard", "Brouillard"),
            ((51, 53, 55, 56, 57), "pluie", "Bruine"),
            ((61, 63, 65, 66, 67), "pluie", "Pluie"),
            ((80, 81, 82), "pluie", "Averses"),
            ((71, 73, 75, 77, 85, 86), "neige", "Neige"),
            ((95, 96, 99), "orage", "Orage")):
        if code in codes:
            return icon, label
    return "nuage", "Variable"


# --- Pages ------------------------------------------------------------------
def french_date():
    t = time.localtime()
    day = "1er" if t.tm_mday == 1 else t.tm_mday
    return f"{JOURS[t.tm_wday]} {day} {MOIS[t.tm_mon - 1]} {t.tm_year}"


# --- Métro ------------------------------------------------------------------
_metro = {"data": None, "until": 0.0}


def parse_visits(data, now):
    """{destination: [minutes, ...]} depuis une réponse SIRI de PRIM."""
    found = {}
    delivery = data["Siri"]["ServiceDelivery"]["StopMonitoringDelivery"][0]
    for visit in delivery.get("MonitoredStopVisit", []):
        journey = visit["MonitoredVehicleJourney"]
        call = journey["MonitoredCall"]
        when = call.get("ExpectedDepartureTime") or call.get("ExpectedArrivalTime")
        if not when:
            continue
        when = datetime.datetime.fromisoformat(when.replace("Z", "+00:00"))
        minutes = int((when - now).total_seconds() // 60)
        if minutes >= 0:
            name = journey.get("DestinationName") or [{"value": "?"}]
            found.setdefault(name[0]["value"], []).append(minutes)
    return {name: sorted(times) for name, times in found.items()}


def get_metro():
    """(titre, passages, message d'erreur). Gardé 30 secondes."""
    if time.monotonic() < _metro["until"]:
        return _metro["data"]
    title, visits, error = str(CONFIG["metro_name"]), {}, None
    if not (CONFIG["prim_key"] and CONFIG["metro_stop"]):
        _metro.update(data=(title, visits, "Métro pas encore configuré"),
                      until=time.monotonic() + 30)
        return _metro["data"]
    try:
        query = {"MonitoringRef": CONFIG["metro_stop"]}
        if CONFIG["metro_line"]:
            query["LineRef"] = CONFIG["metro_line"]
        request = urllib.request.Request(
            "https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring?"
            + urllib.parse.urlencode(query),
            headers={"apikey": CONFIG["prim_key"], "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as reply:
            visits = parse_visits(json.load(reply),
                                  datetime.datetime.now(datetime.timezone.utc))
        if not visits:
            error = "Aucun passage annoncé"
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        error = "Horaires indisponibles"
    _metro.update(data=(title, visits, error), until=time.monotonic() + 30)
    return _metro["data"]


def metro_widget(s):
    """Occupe la même place que la météo (lignes 12 à 23)."""
    title, visits, error = get_metro()
    s.rule(13)
    s.center(16, title[:40], CYAN)
    if error:
        s.center(19, error)
    for i, (name, times) in enumerate(list(visits.items())[:3]):
        row = 18 + i * 2
        s.text(row, 2, name[:22])
        s.text(row, 25, f"{times[0]} min", YELLOW)
        if len(times) > 1:
            s.text(row, 33, f"{times[1]} min", GREEN)


# --- Parapluie --------------------------------------------------------------
UMBRELLA = ["." * (7 - w) + "X" * (2 * w + 2) + "." * (7 - w) for w in (1, 4, 5, 6, 7, 7)]
UMBRELLA += ["X..XX..XX..XX..X"] + [".......XX......."] * 3 + ["....X..XX.......", ".....XXX........"]


def rain_alert(weather):
    """(première heure de pluie, heure la plus forte, mm) ou None."""
    wet = [(mm, hour) for hour, mm, _ in weather["hours"][:12] if mm >= 0.2]
    if not wet:
        return None
    mm, peak = max(wet, key=lambda w: w[0])
    return wet[0][1], peak, mm


def umbrella_alert(s, weather):
    """Occupe quelques secondes la place du widget."""
    first, peak, mm = rain_alert(weather)
    s.rule(13)
    s.center(16, "ALERTE PARAPLUIE", YELLOW)
    s.pixels(18, 4, UMBRELLA, YELLOW)
    s.text(18, 15, "Prenez-le !", YELLOW)
    s.text(20, 15, f"Pluie dès {first}h")
    s.text(21, 15, f"Maximum vers {peak}h")
    s.text(22, 15, f"{mm:.1f} mm par heure".replace(".", ","), GREEN)


# --- Ephéméride -------------------------------------------------------------
SAINTS = [month.split() for month in (
    "Jour_de_l'an Basile Geneviève Odilon Edouard Mélaine Raymond Lucien Alix Guillaume "
    "Paulin Tatiana Yvette Nina Rémi Marcel Roseline Prisca Marius Sébastien Agnès Vincent "
    "Barnard François_de_Sales Paul Paule Angèle Thomas_d'Aquin Gildas Martine Marcelle",
    "Ella Présentation Blaise Véronique Agathe Gaston Eugénie Jacqueline Apolline Arnaud "
    "N.-D._de_Lourdes Félix Béatrice Valentin Claude Julienne Alexis Bernadette Gabin Aimée "
    "Pierre_Damien Isabelle Lazare Modeste Roméo Nestor Honorine Romain Auguste",
    "Aubin Charles Guénolé Casimir Olive Colette Félicité Jean_de_Dieu Françoise Vivien "
    "Rosine Justine Rodrigue Mathilde Louise Bénédicte Patrice Cyrille Joseph Herbert Clémence "
    "Léa Victorien Catherine Annonciation Larissa Habib Gontran Gwladys Amédée Benjamin",
    "Hugues Sandrine Richard Isidore Irène Marcellin Jean-Baptiste Julie Gautier Fulbert "
    "Stanislas Jules Ida Maxime Paterne Benoît-Joseph Anicet Parfait Emma Odette Anselme "
    "Alexandre Georges Fidèle Marc Alida Zita Valérie Catherine Robert",
    "Fête_du_travail Boris Philippe Sylvain Judith Prudence Gisèle Victoire_1945 Pacôme "
    "Solange Estelle Achille Rolande Matthias Denise Honoré Pascal Eric Yves Bernardin "
    "Constantin Emile Didier Donatien Sophie Bérenger Augustin Germain Aymard Ferdinand Visitation",
    "Justin Blandine Charles Clotilde Igor Norbert Gilbert Médard Diane Landry Barnabé Guy "
    "Antoine Elisée Germaine Jean-François Hervé Léonce Romuald Silvère Rodolphe Alban Audrey "
    "Jean-Baptiste Prosper Anthelme Fernand Irénée Pierre_et_Paul Martial",
    "Thierry Martinien Thomas Florent Antoine Mariette Raoul Thibault Amandine Ulric Benoît "
    "Olivier Henri_et_Joël Fête_nationale Donald N.-D._du_Mt-Carmel Charlotte Frédéric Arsène "
    "Marina Victor Marie-Madeleine Brigitte Christine Jacques Anne_et_Joachim Nathalie Samson "
    "Marthe Juliette Ignace",
    "Alphonse Julien-Eymard Lydie Jean-Marie_Vianney Abel Transfiguration Gaétan Dominique Amour "
    "Laurent Claire Clarisse Hippolyte Evrard Assomption Armel Hyacinthe Hélène Jean-Eudes "
    "Bernard Christophe Fabrice Rose Barthélemy Louis Natacha Monique Augustin Sabine Fiacre Aristide",
    "Gilles Ingrid Grégoire Rosalie Raïssa Bertrand Reine Nativité Alain Inès Adelphe Apollinaire "
    "Aimé La_Croix_Glorieuse Roland Edith Renaud Nadège Emilie Davy Matthieu Maurice Constance "
    "Thècle Hermann Côme_et_Damien Vincent_de_Paul Venceslas Michel Jérôme",
    "Thérèse Léger Gérard François_d'Assise Fleur Bruno Serge Pélagie Denis Ghislain Firmin "
    "Wilfried Géraud Juste Thérèse_d'Avila Edwige Baudouin Luc René Adeline Céline Elodie "
    "Jean_de_Capistran Florentin Crépin Dimitri Emeline Simon_et_Jude Narcisse Bienvenue Quentin",
    "Toussaint Défunts Hubert Charles Sylvie Bertille Carine Geoffroy Théodore Léon "
    "Armistice_1918 Christian Brice Sidoine Albert Marguerite Elisabeth Aude Tanguy Edmond "
    "Présentation Cécile Clément Flora Catherine Delphine Séverin Jacques Saturnin André",
    "Florence Viviane François-Xavier Barbara Gérald Nicolas Ambroise Immaculée_Conception "
    "Pierre_Fourier Romaric Daniel Jeanne-Françoise Lucie Odile Ninon Alice Gaël Gatien Urbain "
    "Théophile Pierre_Canisius Françoise-Xavière Armand Adèle Noël Etienne Jean Innocents "
    "David Roger Sylvestre",
)]


def saint_of(month, day):
    return SAINTS[month - 1][day - 1].replace("_", " ")


def moon_phase(timestamp):
    """Nom de la phase de la lune, à un jour près environ."""
    age = ((timestamp - 947182440) / 86400) % 29.530588  # nouvelle lune du 6/1/2000
    names = ["nouvelle lune", "premier croissant", "premier quartier", "gibbeuse croissante",
             "pleine lune", "gibbeuse décroissante", "dernier quartier", "dernier croissant"]
    return names[int(age / 29.530588 * 8 + 0.5) % 8]


def almanac_widget(s):
    t = time.localtime()
    left = datetime.date(t.tm_year, 12, 31).timetuple().tm_yday - t.tm_yday
    s.rule(13)
    weather = get_weather()
    sun = "indisponible"
    if weather and all(weather["sun"]):
        sun = " - ".join(v.replace(":", "h") for v in weather["sun"])
    moon = moon_phase(time.time())
    for row, label, value in (
            (16, "Fête", saint_of(t.tm_mon, t.tm_mday)),
            (18, "Soleil", sun),
            (20, "Lune", moon[0].upper() + moon[1:]),
            (22, "Année", f"jour {t.tm_yday}, reste {left}")):
        s.text(row, 5, label, CYAN)
        s.text(row, 15, value)


# Petites icônes (12x9 pixels) pour les prévisions.
SMALL_ICONS = {
    "soleil": (YELLOW, [".....XX.....", ".X...XX...X.", "..X.XXXX.X..", "...XXXXXX...",
                        "XXXXXXXXXXXX", "...XXXXXX...", "..X.XXXX.X..", ".X...XX...X.",
                        ".....XX....."]),
    "eclaircies": (WHITE, ["........XX..", ".......XXXX.", "....XXX.XXXX", "...XXXXX.XX.",
                           ".XXXXXXXX...", "XXXXXXXXXX..", "XXXXXXXXXXX.", ".XXXXXXXXX..",
                           "............"]),
    "nuage": (WHITE, ["............", "....XXXX....", "...XXXXXX...", ".XXXXXXXXX..",
                      "XXXXXXXXXXX.", "XXXXXXXXXXXX", ".XXXXXXXXXX.", "............",
                      "............"]),
    "brouillard": (CYAN, ["............", "XXXXXXXXXX..", "............", "..XXXXXXXXXX",
                          "............", "XXXXXXXXXX..", "............", "..XXXXXXXXXX",
                          "............"]),
    "pluie": (CYAN, ["....XXXX....", "...XXXXXX...", ".XXXXXXXXX..", "XXXXXXXXXXXX",
                     ".XXXXXXXXXX.", "............", "..X...X...X.", ".X...X...X..",
                     "............"]),
    "neige": (WHITE, ["....XXXX....", "...XXXXXX...", ".XXXXXXXXX..", "XXXXXXXXXXXX",
                      ".XXXXXXXXXX.", "............", ".X...X...X..", "............",
                      "...X...X...X"]),
    "orage": (YELLOW, ["....XXXX....", "...XXXXXX...", ".XXXXXXXXX..", "XXXXXXXXXXXX",
                       ".XXXXXXXXXX.", ".....XXX....", "....XXX.....", ".....XX.....",
                       ".....X......"]),
}

MENU = "1 Météo  2 Etat  3 Aide  4 Eteindre"


# --- Pages ------------------------------------------------------------------
def french_date():
    t = time.localtime()
    day = "1er" if t.tm_mday == 1 else t.tm_mday
    return f"{JOURS[t.tm_wday]} {day} {MOIS[t.tm_mon - 1]} {t.tm_year}"


def day_name(date):
    t = time.strptime(date, "%Y-%m-%d")
    return f"{JOURS[t.tm_wday][:3]} {t.tm_mday}"


def put_center(s, row, left, width, text, color=WHITE):
    """Centre un texte dans une colonne."""
    text = text[:width]
    s.text(row, left + (width - len(text)) // 2, text, color)


def small_icon(s, row, col, code):
    color, bitmap = SMALL_ICONS[describe(code)[0]]
    s.pixels(row, col, bitmap, color)





# Layout: giant clock, date, then the widget area.
def draw_clock(s):
    s.pixels(3, 1, big_bitmap(time.strftime("%H:%M"), scale=3, gap=3), WHITE)
    s.text(10, 1, " " * 40)
    s.center(10, french_date(), YELLOW)


def draw_forecast(s, weather):
    s.rule(13)
    today = (weather["days"][0][0], weather["code"], f"{weather['temp']}°C")
    days = [today] + [(d, c, f"{lo}°/{hi}°") for d, c, lo, hi in weather["days"][1:4]]
    for i, (date, code, temps) in enumerate(days):
        left = 1 + i * 10
        put_center(s, 16, left, 10, day_name(date) if i else CITY, CYAN)
        small_icon(s, 17, left + 2, code)
        put_center(s, 21, left, 10, temps, WHITE if i == 0 else GREEN)


# Les flèches font défiler ces widgets sous la date.
WIDGETS = ("meteo", "ephemeride", "metro")
view = "meteo"
alerting = False  # vrai pendant que l'alerte parapluie est affichée
ALERT_EVERY, ALERT_LASTS = 300, 20  # secondes
SCROLL_EVERY = 20  # secondes par widget en mode défilement (touche ENVOI)


def message_widget(s):
    text, received = inbox["text"], inbox["at"]
    s.rule(13)
    s.center(15, "MESSAGE", YELLOW)
    # Ne pas séparer « ! » ou « ? » du mot qui précède.
    glued = text.replace(" !", "\xa0!").replace(" ?", "\xa0?")
    lines = [line.replace("\xa0", " ") for line in textwrap.wrap(glued, 36)]
    if len(lines) <= 3:  # message court : lettres en double hauteur
        for i, line in enumerate(lines):
            s.center(18 + i * 2, line, WHITE, DOUBLE_HEIGHT)
    else:
        for i, line in enumerate(lines[:6]):
            s.center(17 + i, line)
    s.center(23, f"reçu à {received} - une touche efface", BLUE)


def draw_widget(s):
    """La partie sous la date : message, alerte ou widget."""
    if inbox["text"]:
        message_widget(s)
        return
    if alerting:
        umbrella_alert(s, get_weather())
        return
    other = {"metro": metro_widget, "ephemeride": almanac_widget}.get(view)
    if other:
        other(s)
        return
    weather = get_weather()
    if weather:
        draw_forecast(s, weather)
    else:
        s.center(15, "Météo indisponible")


def widget_update():
    """Redessine le bas de l'accueil sans toucher à l'heure ni à la date."""
    s = Screen(clear=False)
    for row in range(12, 24):
        # CAN efface la fin de la ligne.
        s.data += bytes([0x1F, 0x40 + row, 0x41, 0x18])
    draw_widget(s)
    return s


def home_page():
    s = Screen()
    draw_clock(s)
    draw_widget(s)
    # Menu discret : une seule ligne, dans le gris le plus sombre.
    s.center(24, MENU, BLUE)
    return s


def rain_page():
    weather = get_weather()
    if not weather:
        return page("METEO", ["Météo indisponible.", "Vérifiez le réseau du Pi."])
    s = Screen()
    s.center(3, "PLUIE", YELLOW, DOUBLE)
    s.rule(4)
    s.center(5, f"{CITY[:16]} - 12 prochaines heures", CYAN)
    hours = weather["hours"][:12]
    wet = [(mm, hour) for hour, mm, _ in hours if mm > 0]
    if wet:
        first = wet[0][1]
        peak = max(wet, key=lambda w: w[0])[1]
        s.center(6, f"Pluie dès {first}h, maximum vers {peak}h")
    else:
        s.center(6, "Pas de pluie prévue")
    top = max([3.0] + [mm for _, mm, _ in hours])
    for i, (hour, mm, temp) in enumerate(hours):
        col = 4 + i * 3
        height = max(1, round(mm / top * 30)) if mm else 0
        if height:
            s.pixels(8, col, ["XXXX" if y >= 30 - height else "...." for y in range(30)], CYAN)
        s.text(18, col, f"{hour:02d}")
        s.text(20, col, f"{temp:2d}°", GREEN)
    for row, value in ((8, top), (13, top / 2), (17, 0)):
        s.text(row, 1, f"{value:g}"[:3].replace(".", ","), BLUE)
    s.text(22, 2, "Barres : pluie en mm. En bas : temp. °C", BLUE)
    s.center(24, "SOMMAIRE: accueil   SUITE: 4 jours", BLUE)
    return s


def page(title, lines, footer="SOMMAIRE: accueil   REPETITION: relire"):
    s = Screen()
    s.center(3, title, YELLOW, DOUBLE)
    s.rule(5)
    for i, line in enumerate(lines[:15]):
        s.text(7 + i, 3, line)
    s.rule(23)
    s.center(24, footer[:40], GREEN)
    return s


def weather_page():
    weather = get_weather()
    if not weather:
        lines = ["Météo indisponible.", "Vérifiez le réseau du Pi."]
    else:
        lines = [CITY, "",
                 f"Maintenant  {weather['temp']} °C",
                 f"Humidité    {weather['humidity']} %",
                 f"Vent        {weather['wind']} km/h", ""]
        for date, code, low, high in weather["days"]:
            t = time.strptime(date, "%Y-%m-%d")
            lines += [f"{JOURS[t.tm_wday][:3]} {t.tm_mday:2d}  {describe(code)[1]:<12} {low}° / {high}°", ""]
    return page("METEO", lines, footer="SOMMAIRE: accueil   RETOUR: pluie")


def ip_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("192.0.2.1", 80))  # n'envoie rien, choisit une route
            return sock.getsockname()[0]
        except OSError:
            return "non connecté"


def status_page():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            temp = f"{int(f.read()) / 1000:.1f} °C"
    except (OSError, ValueError):
        temp = "inconnue"
    try:
        with open("/proc/uptime") as f:
            minutes = int(float(f.read().split()[0])) // 60
        uptime = f"{minutes // 1440}j {minutes // 60 % 24}h {minutes % 60}min"
    except (OSError, ValueError):
        uptime = "inconnu"
    ip = ip_address()
    disk = shutil.disk_usage("/")
    return page("ETAT", [f"Nom           {socket.gethostname()}"[:36],
                         f"Adresse       {ip}",
                         f"Température   {temp}",
                         f"Allumé depuis {uptime}",
                         f"Disque libre  {disk.free / 1e9:.1f} Go"])


def help_page():
    return page("AIDE", ["1 à 4       ouvrir une page",
                         "SOMMAIRE    revenir à l'accueil",
                         "FLECHES     changer de widget",
                         "ENVOI       défilement oui / non",
                         "REPETITION  réafficher la page",
                         "",
                         "Depuis le téléphone (même Wi-Fi) :",
                         f"{socket.gethostname().split('.')[0]}.local:{web_port}"[:36],
                         f"ou {ip_address()}:{web_port}"],
                footer="SOMMAIRE: accueil")


PAGES = {"home": home_page, "1": rain_page, "jours": weather_page, "2": status_page, "3": help_page,
         "4": lambda: page("ARRET ?", ["Appuyez sur ENVOI pour éteindre."],
                           footer="SOMMAIRE: annuler")}


# Pas d'écho local des touches, et clavier étendu pour activer les flèches.
SETUP = b"\x1b\x3b\x60\x58\x51" + b"\x1b\x3b\x69\x59\x41"


# Question « qui es-tu ? » : le Minitel répond 0x01 + 3 caractères + 0x04.
ASK_ID = b"\x1b\x39\x7b"
ASK_EVERY = 10  # secondes


# --- Page web pour le téléphone ---------------------------------------------
sleep_wanted = threading.Event()  # levé : l'écran doit rester noir

web_port = DEFAULTS["web_port"]
MESSAGE_MAX = 200
MESSAGE_LASTS = 30  # secondes à l'écran
inbox = {"text": None, "at": "", "until": 0.0, "number": 0}  # number change à chaque envoi

LOGO = {
    "M": ["X...X", "XX.XX", "X.X.X", "X...X", "X...X", "X...X"],
    "I": ["XXX", ".X.", ".X.", ".X.", ".X.", "XXX"],
    "N": ["X...X", "XX..X", "X.X.X", "X.X.X", "X..XX", "X...X"],
    "T": ["XXXXX", "..X..", "..X..", "..X..", "..X..", "..X.."],
    "E": ["XXXX", "X...", "XXX.", "X...", "X...", "XXXX"],
    "L": ["X...", "X...", "X...", "X...", "X...", "XXXX"],
}

PAGE = """<!doctype html>
<html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#222222">
<title>Minitel</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#222;color:#fff;font-family:Menlo,Consolas,monospace;letter-spacing:.12em;padding:16px}
main{max-width:480px;margin:auto;background:#000;padding:20px 16px}
svg{display:block;width:100%;fill:#e6e6e6}
hr{border:0;border-top:2px dashed #666;margin:20px 0}
h2{font-size:15px;font-weight:400;text-align:center;color:#ccc;margin:0 0 14px}
p{text-align:center;font-size:13px;color:#b3b3b3;margin:12px 0 0;overflow-wrap:anywhere}
textarea,button{font:inherit;letter-spacing:.1em;width:100%;border-radius:0}
textarea{background:#000;color:#fff;border:2px solid #666;padding:10px;font-size:16px;resize:vertical}
textarea:focus{outline:0;border-color:#fff}
button{margin-top:10px;padding:14px;font-size:15px;background:#fff;color:#000;border:2px solid #fff}
button.second{background:#000;color:#b3b3b3;border-color:#666}
</style>
<main>
{{logo}}
<hr>
<h2>ENVOYER UN MESSAGE</h2>
<form method="post" action="/message">
<textarea name="texte" rows="4" maxlength="{{max}}" required placeholder="Votre message..."></textarea>
<button>Envoyer</button>
</form>
{{current}}
<hr>
<h2>ECRAN</h2>
<p>{{state}}</p>
<form method="post" action="{{action}}"><button class="second">{{button}}</button></form>
</main>
"""


def logo_svg():
    rows = [".".join(LOGO[c][y] for c in "MINITEL") for y in range(6)]
    blocks = "".join(
        f'<rect x="{x * 10}" y="{y * 13}" width="9.4" height="12.4"/>'
        for y, row in enumerate(rows) for x, pixel in enumerate(row) if pixel == "X")
    return (f'<svg viewBox="0 0 {len(rows[0]) * 10} 78" role="img" '
            f'aria-label="Minitel">{blocks}</svg>')


def web_page():
    asleep = sleep_wanted.is_set()
    current = ""
    if inbox["text"]:
        current = (f'<p>A l\'écran : « {html.escape(inbox["text"])} »</p>'
                   '<form method="post" action="/effacer">'
                   '<button class="second">Effacer le message</button></form>')
    values = {
        "logo": logo_svg(), "max": str(MESSAGE_MAX),
        "state": "En veille" if asleep else "Allumé",
        "action": "/reveil" if asleep else "/veille",
        "button": "Réveiller" if asleep else "Mettre en veille",
        "current": current,  # en dernier : contient le texte reçu
    }
    page_html = PAGE
    for name, value in values.items():
        page_html = page_html.replace("{{" + name + "}}", value)
    return page_html


def clean_message(text):
    """Remplace ce que le Minitel ne sait pas afficher."""
    text = unicodedata.normalize("NFC", text)
    for old, new in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("«", '"'),
                     ("»", '"'), ("…", "..."), ("œ", "oe"), ("Œ", "OE"),
                     ("–", "-"), ("—", "-"), ("€", "EUR")):
        text = text.replace(old, new)
    text = "".join(c for c in text  # emojis et autres signes inconnus retirés
                   if c.isspace() or c in "?ç°" or b"?" not in encode(c))
    return " ".join(text.split())[:MESSAGE_MAX]


class Remote(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        body = web_page()
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # Refuser les envois déclenchés par un autre site.
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            self.send_error(403)
            return
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 4000)
        except ValueError:
            length = 0
        form = urllib.parse.parse_qs(self.rfile.read(max(length, 0)).decode("ascii", "replace"))
        if self.path == "/message":
            text = clean_message(form.get("texte", [""])[0])
            if text:
                inbox.update(text=text, at=time.strftime("%Hh%M"), number=inbox["number"] + 1,
                             until=time.monotonic() + MESSAGE_LASTS)
                sleep_wanted.clear()  # un message réveille l'écran
        elif self.path == "/effacer":
            inbox.update(text=None, number=inbox["number"] + 1)
        elif self.path == "/veille":
            inbox.update(text=None, number=inbox["number"] + 1)
            sleep_wanted.set()
        elif self.path == "/reveil":
            sleep_wanted.clear()
        else:
            self.send_error(404)
            return
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def start_remote(port_number):
    try:
        server = http.server.ThreadingHTTPServer(("0.0.0.0", port_number), Remote)
    except OSError as error:
        print("Page web indisponible :", error, file=sys.stderr, flush=True)
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# --- Talking to the Minitel -------------------------------------------------
class Reader:
    """Turns incoming bytes into key names."""

    # Length of the acknowledgements the Minitel sends after ESC.
    REPLY_LENGTHS = {0x39: 3, 0x3A: 4, 0x3B: 5}

    def __init__(self, port):
        self.port = port

    def key(self):
        byte = self.port.read(1)
        if not byte:
            return None
        if byte in (b"\x08", b"\x0b"):  # flèches, codes courts
            return "GAUCHE"
        if byte in (b"\x09", b"\x0a"):
            return "DROITE"
        if byte == b"\x01":  # réponse à ASK_ID
            for _ in range(4):
                if self.port.read(1) in (b"\x04", b""):
                    break
            return "PRESENT"
        if byte == b"\x13":
            code = self.port.read(1)
            return KEYS.get(code[0]) if code else None
        if byte == b"\x1b":
            kind = self.port.read(1)
            if kind == b"[":  # touches fléchées (Minitel 1B)
                arrow = self.port.read(1)
                return {b"A": "GAUCHE", b"D": "GAUCHE", b"B": "DROITE", b"C": "DROITE"}.get(arrow)
            if kind:
                self.port.read(self.REPLY_LENGTHS.get(kind[0], 2) - 2)
            return None
        return byte.decode("ascii", "ignore") or None


def shut_down(port):
    port.write(page("AU REVOIR", ["Attendez que le voyant vert arrête",
                                  "de clignoter, puis débranchez."], footer="").data)
    port.flush()
    result = subprocess.run(["sudo", "-n", "shutdown", "-h", "now"])
    if result.returncode != 0:
        port.write(page("ERREUR", ["Arrêt non autorisé pour ce compte.",
                                   "Voir README.md."], footer="SOMMAIRE: accueil").data)


def run(port):
    reader = Reader(port)
    global view, alerting
    view, alerting = "meteo", False
    next_alert = time.monotonic() + ALERT_EVERY
    scrolling, notice_until, scrolled_at = False, None, 0.0
    asked_at, waiting, silent, answered_once = 0.0, False, False, False
    asleep, message_number = False, 0
    blank = SETUP + b"\x14\x0c"  # curseur masqué, écran effacé
    current, shown_minute, idle_since = "home", None, time.monotonic()
    widget_drawn = time.monotonic()

    def refresh_widget():
        nonlocal widget_drawn
        port.write(widget_update().data)
        widget_drawn = time.monotonic()

    def show(name):
        global view, alerting
        alerting = False
        nonlocal widget_drawn, current, shown_minute, idle_since
        current = name
        widget_drawn = time.monotonic()
        if name == "home":
            port.write(SETUP)
        port.write(PAGES[name]().data)
        shown_minute, idle_since = time.strftime("%H:%M"), time.monotonic()

    show("home")
    while True:
        key = reader.key()
        if inbox["number"] != message_number and not sleep_wanted.is_set() and not asleep:
            message_number = inbox["number"]
            alerting, notice_until = False, None
            if current == "home":
                refresh_widget()
            elif current != "off":
                show("home")
        if sleep_wanted.is_set() != asleep:
            asleep = sleep_wanted.is_set()
            if asleep:
                port.write(blank)
                alerting, notice_until, current = False, None, "home"
            else:
                view = "meteo"
                show("home")
                message_number = inbox["number"]
        # Détecter un Minitel rallumé : il se tait, puis répond à nouveau.
        if key == "PRESENT":
            if not answered_once:
                print("Minitel détecté", file=sys.stderr, flush=True)
            came_back, answered_once, waiting, silent = silent, True, False, False
            if came_back and asleep:
                port.write(blank)
            elif came_back and current != "off":
                print("Minitel rallumé : écran redessiné", file=sys.stderr, flush=True)
                show(current)
            continue
        if time.monotonic() - asked_at >= ASK_EVERY:
            silent = silent or (waiting and answered_once)
            port.write(ASK_ID)
            waiting, asked_at = True, time.monotonic()
        if asleep:
            if key == "SOMMAIRE":  # réveil depuis le Minitel
                sleep_wanted.clear()
            continue
        if key is not None and inbox["text"] and current == "home":
            inbox.update(text=None, number=inbox["number"] + 1)  # une touche efface
            continue
        if key is not None and alerting:  # une touche ferme l'alerte
            alerting = False
            refresh_widget()
        if key is None:
            now = time.monotonic()
            if current == "home" and notice_until and now >= notice_until:
                port.write(bytes([0x1F, 0x40 + 23, 0x41, 0x18]))  # efface le message
                notice_until = None
            if (scrolling and current == "home" and not alerting and not inbox["text"]
                    and now - scrolled_at >= SCROLL_EVERY):
                view = WIDGETS[(WIDGETS.index(view) + 1) % len(WIDGETS)]
                refresh_widget()
                scrolled_at = now
            if inbox["text"]:  # ni alerte ni défilement pendant un message
                if now >= inbox["until"]:
                    inbox.update(text=None, number=inbox["number"] + 1)
                    scrolled_at = now
            elif current == "home" and alerting:
                if now >= alert_end:
                    alerting = False
                    refresh_widget()
                    scrolled_at = now  # laisser au widget ses 20 secondes
            elif current == "home" and now >= next_alert:
                next_alert = now + ALERT_EVERY
                weather = get_weather()
                if weather and rain_alert(weather):
                    alerting, alert_end = True, now + ALERT_LASTS
                    refresh_widget()
            if (current == "home" and view == "metro" and not alerting and not inbox["text"]
                    and time.monotonic() - widget_drawn >= 30):
                refresh_widget()
            if current == "home" and time.strftime("%H:%M") != shown_minute:
                if time.monotonic() >= _cache["until"]:
                    show("home")  # la météo a expiré : tout redessiner
                else:
                    clock = Screen(clear=False)
                    draw_clock(clock)
                    port.write(clock.data)
                    shown_minute = time.strftime("%H:%M")
            elif current != "home" and time.monotonic() - idle_since > 120:
                show("home")
        elif current == "home" and key in ("GAUCHE", "DROITE", "SUITE", "RETOUR"):
            step = 1 if key in ("DROITE", "SUITE") else -1
            view = WIDGETS[(WIDGETS.index(view) + step) % len(WIDGETS)]
            refresh_widget()
            scrolled_at = time.monotonic()
        elif current == "home" and key == "ENVOI":
            scrolling = not scrolling
            scrolled_at = time.monotonic()
            note = Screen(clear=False)
            note.data += bytes([0x1F, 0x40 + 23, 0x41, 0x18])
            note.center(23, "Défilement " + ("activé" if scrolling else "désactivé"), CYAN)
            port.write(note.data)
            notice_until = time.monotonic() + 3
        elif current == "1" and key in ("GAUCHE", "DROITE", "SUITE"):
            show("jours")
        elif current == "jours" and key in ("GAUCHE", "DROITE", "RETOUR"):
            show("1")
        elif key in ("SOMMAIRE", "RETOUR"):
            view = "meteo"
            show("home")
        elif key == "REPETITION":
            show(current)
        elif current == "home" and key in PAGES:
            show(key)
        elif current == "4" and key == "ENVOI":
            shut_down(port)
            current, idle_since = "off", time.monotonic()


def open_port(device, speed):
    import serial  # package python3-serial

    port = serial.Serial(device, 1200, bytesize=7, parity="E", stopbits=1, timeout=0.5)
    if speed == 4800:  # not supported by the very first Minitel 1
        port.write(b"\x1b\x3a\x6b\x76")
        port.flush()
        time.sleep(0.5)
        port.baudrate = 4800
    return port


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", default="/dev/ttyUSB0")
    parser.add_argument("--speed", type=int, choices=(1200, 4800), default=1200)
    parser.add_argument("--preview", nargs="?", const="home", choices=list(PAGES))
    parser.add_argument("--web-port", type=int, default=CONFIG["web_port"])
    args = parser.parse_args()
    if args.preview:
        print(PAGES[args.preview]().preview())
        return
    global web_port
    web_port = args.web_port
    start_remote(web_port)
    with open_port(args.port, args.speed) as port:
        try:
            run(port)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
