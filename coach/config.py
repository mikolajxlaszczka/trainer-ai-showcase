from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    """Parametry zawodnika (przykładowe - ustaw własne; tętno spoczynkowe przychodzi z Garmina)."""

    hr_max: int = 190
    hr_rest: int = 60
    ftp_w: int = 180
    run_5k_pace_min_per_km: float = 6.0
    min_runs: int = 2
    gym_sessions: int = 2
    tz: str = "Europe/Warsaw"
