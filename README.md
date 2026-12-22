# Minitel home screen

Turn a French Minitel into a home dashboard, driven by a Raspberry Pi: a giant
clock, weather, hourly rain, the next metro, and messages sent from your phone.
The screen text is in French.

| Weather | Next metro |
|---|---|
| ![Clock and four-day weather](docs/screenshots/weather.svg) | ![Clock and next metro departures](docs/screenshots/metro.svg) |
| **Almanac** | **Rain, next 12 hours** |
| ![Saint of the day, sun and moon](docs/screenshots/almanac.svg) | ![Hourly rain chart](docs/screenshots/rain.svg) |
| **Umbrella alert** | **Message from your phone** |
| ![Umbrella alert](docs/screenshots/umbrella.svg) | ![A message on screen](docs/screenshots/message.svg) |

Phone page:

<img src="docs/screenshots/phone.png" alt="Web page to send a message or put the screen to sleep" width="300">

These are not photos: the screens are rendered from the bytes the program sends
to the Minitel, with made-up data. Fonts and grey levels differ on real hardware.

## Features

- Widgets under the clock: weather, almanac, metro (arrow keys to change)
- Auto-scroll through the widgets every 20 seconds (ENVOI)
- Umbrella alert every 5 minutes when rain is due within 12 hours
- Web page on your Wi-Fi: send a message, put the screen to sleep
- Redraws by itself when the Minitel is switched back on

## What you need

- A Minitel with the DIN socket on the back (tried on a Minitel 1)
- A Raspberry Pi (tried on Raspberry Pi OS Bullseye, Python 3.9)
- A Minitel-to-USB cable, or your own level shifter

> **Do not wire the DIN socket straight to the Pi's GPIO pins.** The Minitel
> uses 5 V signals and pin 5 carries about 8.5 V; the Pi only accepts 3.3 V.

## Settings

Copy the example file and edit your copy. `config.json` is ignored by git, so
your key stays out of the repository.

    cp config.example.json config.json

| Name | What it is |
|---|---|
| `city`, `latitude`, `longitude` | Where the weather is for |
| `prim_key` | Your API key for the metro times |
| `metro_stop` | Station identifier, such as `STIF:StopArea:SP:00000:` |
| `metro_line` | Line identifier, such as `STIF:Line::C00000:` (may be empty) |
| `metro_name` | Title shown above the departures |
| `web_port` | Port of the phone page |

### Metro times (Paris region)

1. Create a free account on [PRIM](https://prim.iledefrance-mobilites.fr/),
   generate an API key and put it in `prim_key`. You may also have to subscribe
   to the "Prochains passages" API.
2. Find your station's identifiers, then paste the three lines printed into
   `config.json`:

       python3 tools/find_station.py "Bastille" 1

Without a key or station, the rest works and the metro widget says it is not
configured.

## Install

From your computer:

    ./deploy.sh youruser@raspberrypi.local

Or copy this folder to the Pi and run `./install.sh` there. Both install
`python3-serial`, give your user access to the serial port and start the program
at every boot. They expect the cable on `/dev/ttyUSB0`; if yours differs, edit
`minitel-home.service` first.

After changing `config.json` on the Pi:

    sudo systemctl restart minitel-home

`deploy.sh` overwrites the Pi's `config.json` if you have one on your computer.

To draw a screen in your terminal without a Minitel:

    python3 minitel_home.py --preview

## Keys

| Key | Action |
|---|---|
| Arrows, SUITE, RETOUR | Change widget |
| ENVOI | Auto-scroll on/off |
| 1 | Hourly rain (then an arrow: four-day forecast) |
| 2 | Raspberry Pi status |
| 3 | Help, with the phone page address |
| 4 then ENVOI | Shut down the Pi |
| SOMMAIRE | Home screen, or wake the screen |
| REPETITION | Redraw the page |

Arrow keys are not on every Minitel keyboard. Shutting down needs `sudo` without
a password for `shutdown`; if the screen says it is not allowed, run
`sudo visudo -f /etc/sudoers.d/minitel` and add, with your user name:

    youruser ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now

## Phone page

Open `http://raspberrypi.local:8080` (or your Pi's name) on the same Wi-Fi.
Messages are limited to 200 characters and stay 30 seconds.

**The page has no password.** Anyone on your network can send a message or put
the screen to sleep. Do not expose the port to the internet.

## Known limits

- The almanac's saint calendar was typed from memory: check dates that matter.
- The moon phase is approximate, to within a day or two.
- The small "F" in the top corner is drawn by the Minitel and stays on.

## Data

- Weather: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0, free for
  non-commercial use), Météo-France model
- Transport: [Île-de-France Mobilités](https://prim.iledefrance-mobilites.fr/)

Screenshots are regenerated with `python3 tools/screenshots.py`.
