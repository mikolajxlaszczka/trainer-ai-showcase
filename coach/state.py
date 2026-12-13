"""Stan deklaracji użytkownika (lokalny plik w state/, poza gitem)."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from .planner import Fixed

BASE = Path(__file__).resolve().parent.parent
STATE_DIR = BASE / "state"
SPORTS = {"bike", "run", "gym", "football", "surf", "swim", "other"}
INTENSITIES = {"easy", "moderate", "hard"}
HEALTH = {"ok", "sick", "recovering"}


def empty() -> dict:
    return {"sessions": [], "blocked": [], "no_gym": [], "health": "ok", "health_since": None}


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def load(path: Path | None = None) -> dict:
    path = path or STATE_DIR / "declarations.json"
    if not path.exists():
        return empty()
    return sanitize(json.loads(path.read_text(encoding="utf-8")), dt.date.min, strict_window=False)


def save(state: dict, path: Path | None = None) -> None:
    _atomic_write(path or STATE_DIR / "declarations.json", state)


def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def sanitize(raw: dict, today: dt.date, strict_window: bool = True) -> dict:
    """Walidacja odpowiedzi z modelu/pliku: nic spoza dozwolonych wartości nie przechodzi dalej."""
    def ok(d: dt.date | None) -> bool:
        if d is None:
            return False
        return not strict_window or today - dt.timedelta(days=14) <= d <= today + dt.timedelta(days=60)

    out = empty()
    for s in (raw.get("sessions") or [])[:80]:
        d = _date(s.get("day"))
        try:
            mins = int(s.get("duration_min"))
        except (TypeError, ValueError):
            continue
        if ok(d) and s.get("sport") in SPORTS and 5 <= mins <= 600:
            out["sessions"].append({"day": d.isoformat(), "sport": s["sport"], "duration_min": mins,
                                    "intensity": s.get("intensity") if s.get("intensity") in INTENSITIES else "moderate"})
    for key in ("blocked", "no_gym"):
        out[key] = sorted({d.isoformat() for d in map(_date, raw.get(key) or []) if ok(d)})
    out["health"] = raw.get("health") if raw.get("health") in HEALTH else "ok"
    since = _date(raw.get("health_since")) if raw.get("health_since") else None
    out["health_since"] = since.isoformat() if since else None
    return out


def week_fixed(state: dict, week_start: dt.date) -> list[Fixed]:
    end = week_start + dt.timedelta(days=7)
    res = []
    for s in state["sessions"]:
        d = dt.date.fromisoformat(s["day"])
        if week_start <= d < end:
            res.append(Fixed(d, s["sport"], s["duration_min"], s["intensity"]))
    return sorted(res, key=lambda f: f.day)


def dates(state: dict, key: str) -> set[dt.date]:
    return {dt.date.fromisoformat(d) for d in state[key]}
