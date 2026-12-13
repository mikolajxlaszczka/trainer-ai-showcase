"""Import aktywności z Garmin Connect do lokalnego pliku (state/activities.json)."""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

from . import wellness

log = logging.getLogger("coach.garmin")

BASE = Path(__file__).resolve().parent.parent
TOKENS = BASE / "state" / "garmin_tokens.json"
OUT = BASE / "state" / "activities.json"
WELLNESS = BASE / "state" / "wellness.json"

SPORT_MAP = {
    "bike": {"cycling", "road_biking", "virtual_ride", "mountain_biking", "gravel_cycling",
             "indoor_cycling", "e_bike_fitness", "e_bike_mountain"},
    "run": {"running", "treadmill_running", "trail_running", "track_running", "indoor_running"},
    "gym": {"strength_training", "hiit", "indoor_cardio", "fitness_equipment"},
    "football": {"soccer", "football", "futsal"},
}


def map_sport(type_key: str) -> str:
    for sport, keys in SPORT_MAP.items():
        if type_key in keys:
            return sport
    return "other"


def normalize(raw: dict) -> dict:
    return {
        "id": raw.get("activityId"),
        "start": raw["startTimeLocal"].replace(" ", "T"),
        "sport": map_sport(raw.get("activityType", {}).get("typeKey", "")),
        "type_key": raw.get("activityType", {}).get("typeKey", ""),
        "duration_min": round((raw.get("duration") or 0) / 60, 1),
        "avg_hr": raw.get("averageHR"),
        "garmin_load": raw.get("activityTrainingLoad"),
    }


def login():
    from garminconnect import Garmin

    api = Garmin()
    api.login(str(TOKENS))
    return api


def sync(days: int = 180, today: dt.date | None = None) -> dict:
    """Pobiera ostatnie `days` dni i zapisuje. Rzuca wyjątek przy błędzie (nie połyka go)."""
    today = today or dt.date.today()
    api = login()
    raw = api.get_activities_by_date((today - dt.timedelta(days=days)).isoformat(), today.isoformat())
    acts = sorted((normalize(a) for a in raw), key=lambda a: a["start"])
    rhr = None
    try:
        v = api.get_rhr_day(today.isoformat())["allMetrics"]["metricsMap"]["WELLNESS_RESTING_HEART_RATE"]
        rhr = v[0]["value"] if v else None
    except Exception:  # RHR jest dodatkiem - brak nie blokuje synchronizacji
        pass
    payload = {"synced_at": dt.datetime.now().isoformat(timespec="seconds"), "resting_hr": rhr, "activities": acts}
    OUT.parent.mkdir(mode=0o700, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT.chmod(0o600)
    _sync_wellness(api, today)
    return payload


def _sync_wellness(api, today: dt.date) -> None:
    """Sen/HRV są dodatkiem: awaria nie blokuje aktywności, ale zostaje w logu. Logujemy tylko liczniki."""
    try:
        old = json.loads(WELLNESS.read_text(encoding="utf-8")) if WELLNESS.exists() else {}
        days, errors = wellness.update(old, api, today)
        WELLNESS.parent.mkdir(mode=0o700, exist_ok=True)
        WELLNESS.write_text(json.dumps(days, indent=1), encoding="utf-8")
        WELLNESS.chmod(0o600)
        count = lambda k: sum(d.get(k) is not None for d in days.values())  # noqa: E731
        log.log(logging.WARNING if errors else logging.INFO,
                "regeneracja: dni %d, sen %d, HRV %d, RHR %d, Body Battery %d, błędy %d",
                len(days), count("sleep_h"), count("hrv"), count("rhr"), count("body_battery"), errors)
    except Exception as exc:  # noqa: BLE001
        log.warning("dane regeneracji nieudane: %s", type(exc).__name__)


if __name__ == "__main__":
    p = sync()
    print(f"Zapisano {len(p['activities'])} aktywności, RHR={p['resting_hr']} -> {OUT}")
