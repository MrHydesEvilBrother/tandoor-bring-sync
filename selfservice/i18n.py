"""Central translations and browser language negotiation; no authentication state."""
import json
import re
from pathlib import Path

CATALOGS = {path.stem: json.loads(path.read_text(encoding="utf-8"))
            for path in (Path(__file__).parent / "locales").glob("*.json")}
LANGUAGE_COOKIE = "bring_sync_language"


def select_language(header="", manual=None):
    if manual in CATALOGS:
        return manual
    preferences = []
    for index, part in enumerate(header[:4096].split(",")):
        pieces = part.strip().lower().split(";")
        tag = pieces[0]
        if not re.fullmatch(r"[a-z]{1,8}(?:-[a-z0-9]{1,8})*|\*", tag):
            continue
        quality = 1.0
        if len(pieces) > 1:
            value = pieces[1].strip()
            if len(pieces) != 2 or not re.fullmatch(r"q=(?:0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)", value):
                continue
            quality = float(value[2:])
        if quality > 0:
            preferences.append((-quality, index, tag.split("-")[0]))
    for _, _, language in sorted(preferences):
        if language in CATALOGS:
            return language
        if language == "*":
            return "en"
    return "en"


def translate(language, key, **values):
    return CATALOGS.get(language, CATALOGS["en"]).get(key, CATALOGS["en"].get(key, CATALOGS["en"]["internal_error"])).format(**values)
