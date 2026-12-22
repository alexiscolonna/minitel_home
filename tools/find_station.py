#!/usr/bin/env python3
"""Find the PRIM identifiers of a metro station, ready to paste into config.json.

    python3 tools/find_station.py "Bastille" 1
"""

import json
import sys
import urllib.parse
import urllib.request

API = "https://data.iledefrance-mobilites.fr/api/explore/v2.1/catalog/datasets"


def records(dataset, where):
    url = f"{API}/{dataset}/records?" + urllib.parse.urlencode({"where": where, "limit": 100})
    with urllib.request.urlopen(url, timeout=20) as reply:
        return json.load(reply)["results"]


def quote(text):
    return '"' + text.replace("\\", "").replace('"', "") + '"'


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    name, line = sys.argv[1], sys.argv[2]
    stops = records("arrets-lignes",
                    f'stop_name like {quote(name)} and shortname={quote(line)} and mode="Metro"')
    if not stops:
        raise SystemExit("No station found. Check the spelling (accents count) and the line.")

    found = {}
    for stop in stops:
        arrid = stop["stop_id"].split(":")[-1]
        for relation in records("relations", f"arrid={quote(arrid)}"):
            found[(stop["stop_name"], stop["id"].split(":")[-1])] = relation["zdcid"]

    for (station, line_id), zone in sorted(found.items()):
        print(f'\n  "metro_stop": "STIF:StopArea:SP:{zone}:",')
        print(f'  "metro_line": "STIF:Line::{line_id}:",')
        print(f'  "metro_name": "M{line} - {station}",')


if __name__ == "__main__":
    main()
