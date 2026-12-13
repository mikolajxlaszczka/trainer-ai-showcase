"""Sen, HRV, tętno spoczynkowe i Body Battery z Garmina oraz ocena dzisiejszej regeneracji."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

HISTORY_DAYS = 28
REFRESH_DAYS = 2  # dzisiejsze i wczorajsze dane mogą jeszcze dopłynąć z zegarka
MIN_BASELINE = 7  # tyle dni potrzeba, żeby porównywać z "Twoją normą"


@dataclass(frozen=True)
class Ready:
    level: str  # ok | caution | low | unknown
    reasons: list[str] = field(default_factory=list)


def fetch_day(api, day: dt.date) -> tuple[dict, int]:
    """(rekord dnia, liczba nieudanych zapytań). Brak pomiaru to None, nie błąd."""
    d, errors = day.isoformat(), 0

    def get(call):
        nonlocal errors
        try:
            return call(d) or {}
        except Exception:  # noqa: BLE001 - liczone i raportowane przez wywołującego
            errors += 1
            return {}

    night = get(api.get_sleep_data).get("dailySleepDTO") or {}
    sleep = night.get("sleepTimeSeconds")
    score = ((night.get("sleepScores") or {}).get("overall") or {}).get("value")
    hrv = (get(api.get_hrv_data).get("hrvSummary") or {}).get("lastNightAvg")
    stats = get(api.get_stats)
    return {"sleep_h": round(sleep / 3600, 1) if sleep else None, "sleep_score": score, "hrv": hrv,
            "rhr": stats.get("restingHeartRate"), "body_battery": stats.get("bodyBatteryHighestValue")}, errors


def update(days: dict, api, today: dt.date, history_days: int = HISTORY_DAYS, max_fetch: int = 10) -> tuple[dict, int]:
    """Dociąga brakujące dni (porcjami, od najnowszych) i odświeża ostatnie. Zwraca (dni, błędy)."""
    window = [today - dt.timedelta(days=i) for i in range(history_days)]
    wanted = [d for i, d in enumerate(window) if i < REFRESH_DAYS or d.isoformat() not in days]
    out = {d.isoformat(): days[d.isoformat()] for d in window if d.isoformat() in days}
    errors = 0
    for d in wanted[:max_fetch]:
        record, failed = fetch_day(api, d)
        errors += failed
        if not failed:
            out[d.isoformat()] = record
    return out, errors


def readiness(days: dict, today: dt.date) -> Ready:
    now = days.get(today.isoformat()) or {}
    if all(v is None for v in now.values()):
        return Ready("unknown")

    def baseline(key):
        vals = [days.get((today - dt.timedelta(days=i)).isoformat(), {}).get(key) for i in range(1, HISTORY_DAYS + 1)]
        vals = [v for v in vals if v is not None]
        return sum(vals) / len(vals) if len(vals) >= MIN_BASELINE else None

    reasons = []
    sleep, hrv, rhr, bb = (now.get(k) for k in ("sleep_h", "hrv", "rhr", "body_battery"))
    if sleep is not None and sleep < 6:
        reasons.append(f"sen {sleep:.1f} h")
    base = baseline("hrv")
    if hrv is not None and base and hrv < base * 0.85:
        reasons.append(f"HRV {hrv:.0f} przy normie ~{base:.0f}")
    base = baseline("rhr")
    if rhr is not None and base and rhr >= base + 7:
        reasons.append(f"tętno spoczynkowe {rhr:.0f} przy normie ~{base:.0f}")
    if bb is not None and bb < 40:
        reasons.append(f"Body Battery maks. {bb:.0f}")
    return Ready("low" if len(reasons) >= 2 else "caution" if reasons else "ok", reasons)
