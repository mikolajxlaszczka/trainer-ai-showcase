"""Zadania cykliczne (uruchamiane co ~godzinę): raport po aktywności, plan w poniedziałek,
pytanie o plan w niedzielę i alerty o awariach Garmina.

    venv/bin/python -m coach.jobs
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from . import bot as botmod
from . import garmin_sync, manual, review, tg
from . import state as st
from .config import Profile
from .load import Activity, activity_load
from .render import SPORT_PL, describe, hr_at

log = logging.getLogger("coach.jobs")
TZ = ZoneInfo("Europe/Warsaw")
SYNC_ALERT_AFTER = 4  # kolejne nieudane synchronizacje (~4 h przy próbie co godzinę)
SYNC_EVERY = dt.timedelta(minutes=50)  # job chodzi co 20 min, Garmina pytamy co godzinę
MORNING_FROM = 6
# Garmin zapisuje noc dopiero po przebudzeniu i synchronizacji zegarka - na to czekamy.
# Gdy danych brak, wiadomość idzie o tych porach (w tygodniu / w weekend).
MORNING_LATEST = (dt.time(8, 45), dt.time(10, 0))


def _read(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write(path: Path, data) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


SHORT_DAYS = ["Pn", "Wt", "Śr", "Cz", "Pt", "Sb", "Nd"]


def _short(s) -> str:
    d = SHORT_DAYS[s.day.weekday()]
    if s.kind == "run_easy":
        return f"{d}: bieg spokojny {s.duration_min} min"
    if s.kind == "run_quality":
        return f"{d}: bieg z akcentem {s.duration_min} min"
    if s.kind == "gym":
        return f"{d}: siłownia {s.duration_min} min"
    return f"{d}: {SPORT_PL.get(s.sport, s.sport)} {s.duration_min} min"


def compare(planned: dict | None, act: dict, p: Profile) -> list[str]:
    """Porównanie wykonania z planem (reguły, bez AI - przewidywalne i darmowe)."""
    if planned is None:
        return ["Tego nie było w planie - wliczam do obciążenia i przeliczam resztę tygodnia."]
    out = []
    pd, ad = planned["duration_min"], act["duration_min"]
    if pd:
        ratio = ad / pd
        if ratio < 0.8:
            out.append(f"Krócej niż w planie ({ad:.0f} z {pd} min).")
        elif ratio > 1.2:
            out.append(f"Dłużej niż w planie ({ad:.0f} zamiast {pd} min).")
        else:
            out.append("Czas zgodny z planem ✅")
    hr = act.get("avg_hr")
    if planned["kind"] == "run_easy" and hr:
        cap = hr_at(p, 0.70)
        if hr > cap + 5:
            out.append(f"Za mocno jak na spokojny bieg: śr. {hr:.0f} bpm przy limicie ~{cap}. "
                       "Zwolnij, żeby trening spokojny faktycznie regenerował.")
        else:
            out.append(f"Tętno w normie dla spokojnego biegu ({hr:.0f} bpm, limit ~{cap}) ✅")
    return out


def _fatigue_line(tsb: float) -> str:
    if tsb < -20:
        return f"⚠️ Zmęczenie wysokie (TSB {tsb:.0f}) - kolejne dni lżej."
    if tsb < -10:
        return f"Zmęczenie umiarkowane (TSB {tsb:.0f})."
    return f"Świeżość w normie (TSB {tsb:+.0f})."


def build_report(bot, act: dict, plans: dict, state: dict) -> str:
    day = dt.datetime.fromisoformat(act["start"]).date()
    tomorrow = day + dt.timedelta(days=1)
    acts, rhr, _ = bot.activities()
    monday = tomorrow - dt.timedelta(days=tomorrow.weekday())
    plan, p, fit = bot.plan_obj(monday, state, acts, rhr, tomorrow)

    week_plan = plans.get((day - dt.timedelta(days=day.weekday())).isoformat(), [])
    planned = next((s for s in week_plan if s["day"] == day.isoformat() and
                    (s["sport"] == act["sport"])), None)
    a = Activity(dt.datetime.fromisoformat(act["start"]), act["sport"], act["duration_min"], act.get("avg_hr"))
    label = SPORT_PL.get(act["sport"], act.get("type_key") or act["sport"])
    hr_txt = f", śr. tętno {act['avg_hr']:.0f} bpm" if act.get("avg_hr") else ""
    lines = [f"✅ {label} - {act['duration_min']:.0f} min{hr_txt}",
             f"Obciążenie: {activity_load(a, p):.0f}"
             + (f" (Garmin: {act['garmin_load']:.0f})" if act.get("garmin_load") else "")]
    lines += [f"• {c}" for c in compare(planned, act, p)]
    lines.append(_fatigue_line(fit.tsb))

    upcoming = [s for s in plan.sessions if s.kind != "rest"]
    if len(upcoming) < 2:
        nxt, _, _ = bot.plan_obj(monday + dt.timedelta(days=7), state, acts, rhr, tomorrow)
        upcoming += [s for s in nxt.sessions if s.kind != "rest"]
    if upcoming:
        lines += ["", "➡️ Najbliżej:"] + [f"• {_short(s)}" for s in upcoming[:3]]
    if plan.mode == "sick":
        lines.append("(Zdrowie: chory - plan to odpoczynek.)")
    return "\n".join(lines)


def _sleep_line(night: dict) -> str:
    if night.get("sleep_h") is None:
        return "😴 Sen: brak danych z tej nocy (zsynchronizuj zegarek z Garmin Connect)."
    parts = [f"{night['sleep_h']:.1f} h",
             f"wynik {night['sleep_score']:.0f}/100" if night.get("sleep_score") is not None else None,
             f"HRV {night['hrv']:.0f}" if night.get("hrv") is not None else None]
    return "😴 Sen: " + ", ".join(x for x in parts if x)


def _morning_text(night: dict, mode: str, warning: str | None, lines: list[str]) -> str:
    out = ["☀️ Dzień dobry!", _sleep_line(night)] + ([warning] if warning else []) + [""]
    if mode == "sick":
        out.append("🤒 Dziś: odpoczynek (tryb choroby). Gdy poczujesz się lepiej, napisz „wyzdrowiałem”.")
        out += lines
    else:
        out += ["📍 Dziś:"] + lines if lines else ["📍 Dziś: wolne, bez treningu."]
    return "\n".join(out)


def _deadline_passed(now: dt.datetime) -> bool:
    return now.time() >= MORNING_LATEST[now.weekday() >= 5]


def run_jobs(bot, send, now: dt.datetime, *, sync=garmin_sync.sync, store: Path | None = None,
             activities_file: Path | None = None, active_hours=(6, 23)) -> list[str]:
    """Wykonuje zaległe zadania. `send(text) -> bool`. Zwraca wysłane wiadomości."""
    store = store or st.STATE_DIR
    activities_file = activities_file or garmin_sync.OUT
    mem_path = store / "jobs.json"
    mem = _read(mem_path, {})
    sent: list[str] = []
    errors: list[str] = []

    def push(text: str) -> bool:
        ok = send(text)
        if ok:
            sent.append(text)
        return ok

    today = now.date()
    week = (today - dt.timedelta(days=today.weekday())).isoformat()
    state = st.load(bot.state_path)

    # 1) synchronizacja z Garminem + alert o awariach
    last = mem.get("sync_try")
    due = (not last or now - dt.datetime.fromisoformat(last) >= SYNC_EVERY
           or (now.hour >= MORNING_FROM and not _deadline_passed(now)
               and mem.get("morning") != now.date().isoformat()))
    if active_hours[0] <= now.hour < active_hours[1] and due:
        mem["sync_try"] = now.isoformat()
        try:
            sync()
            log.info("synchronizacja Garmin OK")
            if mem.get("sync_fail", 0) >= SYNC_ALERT_AFTER:
                push("✅ Garmin znowu odpowiada - dane odświeżone.")
            mem["sync_fail"] = 0
        except Exception as exc:  # noqa: BLE001
            mem["sync_fail"] = mem.get("sync_fail", 0) + 1
            log.warning("sync nieudany (%d z rzędu): %s: %s", mem["sync_fail"], type(exc).__name__, exc)
            n = mem["sync_fail"]
            if n == SYNC_ALERT_AFTER or (n > SYNC_ALERT_AFTER and n % 16 == 0):
                push(f"🚨 Nie mogę pobrać danych z Garmina od {n} prób z rzędu ({type(exc).__name__}). "
                     "Plany liczę na ostatnich zapisanych danych. Jeśli to się utrzymuje, zaloguj się ponownie "
                     "(venv/bin/python garmin_login.py).")

    # mecze zadeklarowane i już rozegrane - zegarek ich nie nagrywa
    try:
        for s in manual.auto_log(store, state, _read(activities_file, {}).get("activities", []), now):
            push(f"⚽ Doliczyłem mecz z {dt.date.fromisoformat(s['day']):%d.%m} ({s['duration_min']} min) "
                 "do obciążenia. Jeśli nie grałeś albo grałeś inaczej, napisz mi.")
    except Exception as exc:  # noqa: BLE001
        log.exception("mecze")
        errors.append(f"mecze: {type(exc).__name__}")

    # 2) raporty po nowych aktywnościach
    try:
        rows = _read(activities_file, {}).get("activities", [])
        log.info("aktywności w danych: %d, najnowsza: %s", len(rows), max((r["start"] for r in rows), default="brak"))
        ids = [r["id"] for r in rows if r.get("id")]
        if "reported" not in mem:  # pierwsze uruchomienie: nie zalewamy historią
            mem["reported"] = ids
            log.info("pierwsze uruchomienie: oznaczono %d aktywności jako zgłoszone", len(ids))
        else:
            plans = _read(store / "plans.json", {})
            done = set(mem["reported"])
            for r in sorted(rows, key=lambda r: r["start"]):
                if not r.get("id") or r["id"] in done:
                    continue
                if dt.datetime.fromisoformat(r["start"]).date() < today - dt.timedelta(days=3):
                    done.add(r["id"])  # stare, spóźnione - bez raportu
                    continue
                if push(build_report(bot, r, plans, state)):
                    done.add(r["id"])
            mem["reported"] = sorted(done)
    except Exception as exc:  # noqa: BLE001
        log.exception("raporty")
        errors.append(f"raporty: {type(exc).__name__}")

    # czy już wstałeś: Garmin ma dzisiejszą noc albo minęła pora awaryjna
    night = bot.wellness().get(today.isoformat()) or {}
    awake = now.hour >= MORNING_FROM and (night.get("sleep_h") is not None or _deadline_passed(now))

    # 3) poniedziałkowy plan
    try:
        if today.weekday() == 0 and awake and mem.get("monday_plan") != week:
            if push("📅 Plan na ten tydzień:\n\n" + bot.plans(state, today, [0])):
                mem["monday_plan"] = week
    except Exception as exc:  # noqa: BLE001
        log.exception("plan poniedziałkowy")
        errors.append(f"plan: {type(exc).__name__}")

    # 4) codzienna poranna wiadomość (sen + plan dnia) i ostrzeżenie o regeneracji
    try:
        morning = awake and now.hour < 12 and mem.get("morning") != today.isoformat()
        # wiadomość poszła bez snu, a zegarek zsynchronizował się później - dosyłamy wynik
        if mem.get("sleep_pending") == today.isoformat() and night.get("sleep_h") is not None and now.hour < 15:
            if push(_sleep_line(night)):
                del mem["sleep_pending"]
        alert_due = 8 <= now.hour < active_hours[1] and mem.get("ready_alert") != today.isoformat()
        if morning or alert_due:
            acts, rhr, _ = bot.activities()
            plan, p, _ = bot.plan_obj(today - dt.timedelta(days=today.weekday()), state, acts, rhr, today)
            todays = [s for s in plan.sessions if s.day == today and s.kind != "rest"]
            warning = next((n for n in plan.notes if n.startswith("⚠️ Słaba regeneracja")), None)
            lines = [f"• {describe(s, p)}" + (f" ({s.note})" if s.note else "") for s in todays]
            if morning:
                if push(_morning_text(night, plan.mode, warning, lines)):
                    mem["morning"] = today.isoformat()
                    if night.get("sleep_h") is None:
                        mem["sleep_pending"] = today.isoformat()
                    if warning:
                        mem["ready_alert"] = today.isoformat()
            elif warning and todays and push("\n".join([warning, "", "Na dziś:"] + lines)):
                mem["ready_alert"] = today.isoformat()
    except Exception as exc:  # noqa: BLE001
        log.exception("dziś")
        errors.append(f"dziś: {type(exc).__name__}")

    # 5) niedzielny przegląd mijającego tygodnia
    try:
        if today.weekday() == 6 and now.hour >= manual.DONE_AFTER_HOUR and mem.get("review") != week:
            acts, rhr, _ = bot.activities()
            monday = today - dt.timedelta(days=6)
            text = review.weekly_review(bot.saved_plans().get(week, []), acts, bot.wellness(), monday,
                                        Profile(hr_rest=int(rhr)) if rhr else Profile())
            if text is None or push(text):
                mem["review"] = week
    except Exception as exc:  # noqa: BLE001
        log.exception("przegląd tygodnia")
        errors.append(f"przegląd: {type(exc).__name__}")

    # 6) niedzielne pytanie o przyszły tydzień
    try:
        if today.weekday() == 6 and now.hour >= 18 and mem.get("sunday_prompt") != week:
            if bot._next_week_relevant(state, today):
                mem["sunday_prompt"] = week  # już zadeklarowane - nie męczymy
            elif push("👋 Niedziela wieczór - co planujesz na przyszły tydzień?\n\n"
                      "Napisz np. „czw rower 3h, nd mecz” albo „wyjazd, codziennie surfing, bez siłowni”. "
                      "Jeśli coś Ci wypadnie, też napisz. Bez odpowiedzi ułożę standardowy tydzień "
                      "(2 biegi + siłownia)."):
                mem["sunday_prompt"] = week
    except Exception as exc:  # noqa: BLE001
        log.exception("pytanie niedzielne")
        errors.append(f"niedziela: {type(exc).__name__}")

    if errors and mem.get("error_alert") != today.isoformat():  # max jeden alert o błędach dziennie
        if push("🚨 Trainer_AI: błąd w zadaniach cyklicznych (" + ", ".join(errors) + "). Szczegóły w logu."):
            mem["error_alert"] = today.isoformat()

    _write(mem_path, mem)
    return sent


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_dotenv(st.BASE / ".env")
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log.error("Brak TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
        return 2
    sent = run_jobs(botmod.Bot(), lambda t: tg.send(token, chat_id, t), dt.datetime.now(TZ))
    log.info("wysłano %d wiadomości", len(sent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
