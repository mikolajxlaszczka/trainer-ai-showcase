"""Treningi spoza zegarka (np. mecze) w state/manual_activities.json - czyta je plan.load_history."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

FILE = "manual_activities.json"
AUTO_SPORTS = {"football"}  # zadeklarowane jednostki, których zegarek nie nagrywa
DONE_AFTER_HOUR = 21  # dzisiejszy mecz uznajemy za rozegrany dopiero wieczorem
LOOKBACK_DAYS = 14


def load(store: Path) -> list[dict]:
    path = store / FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _save(store: Path, rows: list[dict]) -> None:
    store.mkdir(mode=0o700, exist_ok=True)
    path = store / FILE
    path.write_text(json.dumps(sorted(rows, key=lambda r: r["start"]), ensure_ascii=False, indent=1), encoding="utf-8")
    path.chmod(0o600)


def _same(row: dict, day: str, sport: str) -> bool:
    return row["start"][:10] == day and row["sport"] == sport


def add(store: Path, day: str, sport: str, duration_min: float) -> None:
    """Jeden wpis na dzień i sport: ponowne zgłoszenie poprawia czas, nie dubluje."""
    rows = [r for r in load(store) if not _same(r, day, sport)]
    _save(store, rows + [{"start": f"{day}T18:00:00", "sport": sport, "duration_min": duration_min}])


def remove(store: Path, day: str, sport: str) -> None:
    rows = load(store)
    kept = [r for r in rows if not _same(r, day, sport)]
    if len(kept) != len(rows):
        _save(store, kept)


def auto_log(store: Path, state: dict, garmin_rows: list[dict], now: dt.datetime) -> list[dict]:
    """Dopisuje zadeklarowane, już rozegrane mecze, których nie ma w Garminie. Zwraca nowe wpisy."""
    if state.get("health") == "sick":
        return []
    today, manual, added = now.date(), load(store), []
    for s in state["sessions"]:
        day = dt.date.fromisoformat(s["day"])
        past = day < today or (day == today and now.hour >= DONE_AFTER_HOUR)
        if s["sport"] not in AUTO_SPORTS or not past or day < today - dt.timedelta(days=LOOKBACK_DAYS):
            continue
        if any(_same(r, s["day"], s["sport"]) for r in garmin_rows + manual):
            continue
        add(store, s["day"], s["sport"], s["duration_min"])
        added.append(s)
    return added
