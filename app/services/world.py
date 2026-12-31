"""Small everyday abilities: the weather, and opening things you have chosen to list."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from ..os_models import AppSetting

SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
       82: "heavy showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}
_cache: dict[str, tuple[float, dict]] = {}


def forecast(place: str, transport=None) -> dict:
    """From Open-Meteo, which needs no account. Only the place name and its coordinates are sent."""
    key = place.casefold().strip()
    if key in _cache and time.monotonic() - _cache[key][0] < 1800:
        return _cache[key][1]
    try:
        with httpx.Client(timeout=6, transport=transport) as c:
            found = c.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": place, "count": 1, "language": "en"}).raise_for_status().json().get("results")
            if not found:
                raise ValueError(f"I can't find a place called {place}")
            g = found[0]
            d = c.get("https://api.open-meteo.com/v1/forecast", params={"latitude": g["latitude"], "longitude": g["longitude"], "current": "temperature_2m,weather_code", "forecast_days": 3, "timezone": "auto",
                      "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}).raise_for_status().json()
            day = d["daily"]
            out = {"place": g["name"], "now": round(d["current"]["temperature_2m"]), "sky": SKY.get(d["current"]["weather_code"], "unsettled"),
                   "days": [{"sky": SKY.get(day["weather_code"][i], "unsettled"), "high": round(day["temperature_2m_max"][i]), "low": round(day["temperature_2m_min"][i]), "rain": day["precipitation_probability_max"][i] or 0}
                            for i in range(len(day["time"]))]}
    except (httpx.HTTPError, KeyError, TypeError, IndexError) as exc:
        raise ValueError("I couldn't get the weather just now") from exc
    _cache[key] = (time.monotonic(), out)
    return out


def weather_text(w: dict, ahead: int = 0) -> str:
    d = w["days"][min(ahead, len(w["days"]) - 1)]
    rain = f", {d['rain']}% chance of rain" if d["rain"] >= 20 else ""
    if ahead:
        return f"{w['place']} {'tomorrow' if ahead == 1 else 'in two days'}: {d['sky']}, {d['low']} to {d['high']} degrees{rain}."
    return f"{w['place']} is {w['now']} degrees and {w['sky']}. High of {d['high']}, low of {d['low']}{rain}."


# --- opening things -----------------------------------------------------------------------------
def shortcuts(db: Session) -> list[dict]:
    row = db.get(AppSetting, "shortcuts")
    return json.loads(row.value_json) if row else []


def check_target(target: str) -> str:
    """A web address, or a file, folder or program that exists. Never a command line."""
    target = target.strip().strip('"')
    u = urlsplit(target)
    if u.scheme in {"http", "https"} and u.hostname:
        return target
    if re.match(r"[a-z][a-z0-9+.\-]+:", target, re.I):
        raise ValueError("only web addresses, or files and programs on this computer, can be added")
    if target.startswith(("\\\\", "//")):
        raise ValueError("network locations cannot be added")
    path = Path(target)
    if not path.is_absolute() or not path.exists():
        raise ValueError("that file or program was not found; paste its full path")
    if path.suffix.lower() in {".bat", ".cmd", ".ps1", ".vbs", ".js", ".reg", ".msi", ".scr", ".hta", ".wsf"}:
        raise ValueError("scripts and installers cannot be added")
    return str(path)


def save_shortcuts(db: Session, items: list[dict]) -> list[dict]:
    clean = [{"name": i["name"].strip()[:40], "target": check_target(i["target"])} for i in items[:60]]
    if len({i["name"].casefold() for i in clean}) != len(clean) or any(not i["name"] for i in clean):
        raise ValueError("give each one its own name")
    row = db.get(AppSetting, "shortcuts") or AppSetting(key="shortcuts")
    row.value_json = json.dumps(clean)
    db.add(row)
    db.commit()
    return clean


def find_shortcut(db: Session, name: str) -> dict | None:
    want = re.sub(r"^(?:my|the)\s+", "", name.casefold().strip())
    scored = [(SequenceMatcher(None, want, s["name"].casefold()).ratio(), s) for s in shortcuts(db)]
    best = max(scored, key=lambda x: x[0], default=(0, None))
    return best[1] if best[0] >= 0.8 else None


def launch(target: str) -> None:
    target = check_target(target)  # checked again, because the file may have changed since
    if urlsplit(target).scheme in {"http", "https"}:
        webbrowser.open(target)
    elif sys.platform == "win32":
        os.startfile(target)  # noqa: S606 - a path the user listed, never a command line
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
