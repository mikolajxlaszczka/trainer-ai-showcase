"""CLI: python -m coach.plan --week-start 2026-12-14 --declare "czw rower 3h, nd mecz" [--history h.json]"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from .config import Profile
from .declare import parse_declaration
from .load import Activity, compute_fitness
from .planner import plan_week
from .render import render_week


def load_history(path: str | None) -> list[Activity]:
    if not path:
        return []
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(rows, dict):  # format z garmin_sync
        rows = rows["activities"]
    manual = Path(path).with_name("manual_activities.json")  # np. mecze niezapisane na zegarku
    if manual.exists():
        seen = {(r["start"][:10], r["sport"]) for r in rows}
        rows = rows + [r for r in json.loads(manual.read_text(encoding="utf-8"))
                       if (r["start"][:10], r["sport"]) not in seen]
    return [Activity(dt.datetime.fromisoformat(r["start"]), r["sport"], r["duration_min"], r.get("avg_hr")) for r in rows]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--week-start", required=True, help="poniedziałek tygodnia, YYYY-MM-DD")
    ap.add_argument("--declare", default="")
    ap.add_argument("--history")
    a = ap.parse_args()
    ws = dt.date.fromisoformat(a.week_start)
    if ws.weekday() != 0:
        raise SystemExit("--week-start musi być poniedziałkiem")
    p = Profile()
    decl = parse_declaration(a.declare, ws)
    fit = compute_fitness(load_history(a.history), ws, p)
    print(render_week(plan_week(ws, decl.fixed, decl.blocked, fit, p), p))
    if decl.unparsed:
        print("\n❓ Nie zrozumiałem: " + "; ".join(decl.unparsed))


if __name__ == "__main__":
    main()
