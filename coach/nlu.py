"""Rozumienie wiadomości użytkownika: Claude (ustrukturyzowany JSON) + awaryjny parser regułowy."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re

from . import state as st
from .declare import parse_declaration

log = logging.getLogger("coach.nlu")
MODEL = "claude-sonnet-5-5"  # tańszy od Opusa; do tego zadania w zupełności wystarcza
DAYS_PL = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]

def _items(props: dict) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": props,
                                       "required": list(props), "additionalProperties": False}}


_DAY = {"type": "string", "description": "YYYY-MM-DD"}
_SPORT = {"type": "string", "enum": sorted(st.SPORTS)}

SCHEMA = {
    "type": "object",
    "properties": {
        "sessions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "day": {"type": "string", "description": "YYYY-MM-DD"},
                "sport": {"type": "string", "enum": sorted(st.SPORTS)},
                "duration_min": {"type": "integer"},
                "intensity": {"type": "string", "enum": ["easy", "moderate", "hard"]},
            },
            "required": ["day", "sport", "duration_min", "intensity"],
            "additionalProperties": False}},
        "blocked": {"type": "array", "items": {"type": "string"}},
        "no_gym": {"type": "array", "items": {"type": "string"}},
        "health": {"type": "string", "enum": ["ok", "sick", "recovering"]},
        "done": _items({"day": _DAY, "sport": _SPORT, "duration_min": {"type": "integer"},
                        "intensity": {"type": "string", "enum": ["easy", "moderate", "hard"]}}),
        "not_done": _items({"day": _DAY, "sport": _SPORT}),
        "reply": {"type": "string"},
        "question": {"type": "string"},
    },
    "required": ["sessions", "blocked", "no_gym", "health", "done", "not_done", "reply", "question"],
    "additionalProperties": False,
}

SYSTEM = """Aktualizujesz tygodniową deklarację treningową użytkownika (po polsku).
Dostajesz: dzisiejszą datę, OBECNY stan (JSON) i nową wiadomość. Zwróć PEŁNY zaktualizowany stan (nie różnicę).

Pola stanu:
- sessions: zadeklarowane jednostki (day=YYYY-MM-DD, sport, duration_min, intensity). Sporty: bike (rower), run (bieg), gym (siłownia), football (piłka/mecz), surf (surfing), swim (pływanie), other.
- blocked: dni, w których użytkownik nie może trenować (YYYY-MM-DD).
- no_gym: dni bez dostępu do siłowni (np. wyjazd).
- health: ok | sick (chory - nie trenuje) | recovering (wraca po chorobie, np. „czuję się lepiej", „wyzdrowiałem").

Poza stanem zwróć (dotyczą tylko NOWEJ wiadomości, zwykle puste):
- done: treningi, które JUŻ się odbyły, a użytkownik je zgłasza („wczoraj grałem 90 min", „dziś rano pływałem"). Dzień nie może być z przyszłości.
- not_done: treningi, o których użytkownik pisze, że się nie odbyły („nie grałem wczoraj", „mecz w niedzielę wypadł").

Zasady:
- Nie wymyślaj jednostek, o których użytkownik nie napisał. Zachowuj poprzednie wpisy, chyba że wiadomość je zmienia lub odwołuje.
- „w czwartek" = najbliższy nadchodzący czwartek (dziś też, jeśli to ten dzień). „przyszły/kolejny tydzień" = tydzień od najbliższego poniedziałku. „codziennie" = każdy dzień wskazanego zakresu.
- Brak czasu trwania: rower 90, piłka 90, bieg 40, siłownia 50, surfing 120, pływanie 45 min. Intensywność domyślnie moderate (piłka hard; „lekko/spokojnie" = easy; „mocno/interwały" = hard).
- Wyjazd bez siłowni (np. wakacje) = wpisz dni do no_gym. Niepewne plany („pewnie", „jak będzie pogoda") wpisz, ale wspomnij o tym w reply.
- reply: 1-3 krótkie zdania po polsku: co zrozumiałeś i jakie przyjąłeś założenia. question: pytanie doprecyzowujące, tylko gdy naprawdę potrzebne (inaczej pusty string)."""


def _fallback(text: str, state: dict, today: dt.date, why: str) -> tuple[dict, str, str]:
    """Tryb uproszczony: parser regułowy. Zawsze mówi użytkownikowi, że AI nie zadziałało."""
    t = text.lower()
    ws = today - dt.timedelta(days=today.weekday())
    if re.search(r"przysz|nast|kolejn", t):
        ws += dt.timedelta(days=7)
    decl = parse_declaration(text, ws)
    new = json.loads(json.dumps(state))
    end = ws + dt.timedelta(days=7)
    new["sessions"] = [s for s in new["sessions"] if not (ws <= dt.date.fromisoformat(s["day"]) < end)]
    new["sessions"] += [{"day": f.day.isoformat(), "sport": f.sport, "duration_min": f.duration_min,
                         "intensity": f.intensity} for f in decl.fixed]
    new["blocked"] = sorted(set(new["blocked"]) | {d.isoformat() for d in decl.blocked})
    if re.search(r"wyzdrow|czuj\w* si\w* lepiej|jestem zdrow", t):
        new["health"] = "recovering"
    elif re.search(r"chor|przezi|grypa|gorączk|gorączk", t):
        new["health"] = "sick"
    reply = f"⚠️ Tryb uproszczony (AI niedostępne: {why}). Rozumiem tylko prosty format, np. „czw rower 3h, nd mecz”."
    q = ("Nie zrozumiałem: " + "; ".join(decl.unparsed)) if decl.unparsed else ""
    return st.sanitize(new, today), reply, q


def _performed(raw: dict, today: dt.date) -> tuple[list[dict], list[dict]]:
    """Walidacja done/not_done tymi samymi regułami co deklaracje; nic z przyszłości w done."""
    done = st.sanitize({"sessions": raw.get("done")}, today)["sessions"]
    not_done = st.sanitize({"sessions": [{**r, "duration_min": 60} for r in raw.get("not_done") or []]}, today)
    return ([s for s in done if s["day"] <= today.isoformat()],
            [{"day": s["day"], "sport": s["sport"]} for s in not_done["sessions"]])


def interpret(text: str, state: dict, today: dt.date) -> tuple[dict, str, str]:
    """Zwraca (nowy_stan, odpowiedź, pytanie). Błędy AI są jawne - nigdy nie połykane po cichu."""
    if not os.getenv("ANTHROPIC_API_KEY"):
        return _fallback(text, state, today, "brak ANTHROPIC_API_KEY")
    try:
        import anthropic

        client = anthropic.Anthropic()
        user = (f"Dzisiaj: {today.isoformat()} ({DAYS_PL[today.weekday()]}).\n"
                f"OBECNY STAN:\n{json.dumps(state, ensure_ascii=False)}\n\nWIADOMOŚĆ:\n{text}")
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": user}],
        )
        if resp.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError(f"stop_reason={resp.stop_reason}")
        raw = json.loads(next(b.text for b in resp.content if b.type == "text"))
        log.info("claude ok, request_id=%s, tokens in/out=%s/%s", resp._request_id,
                 resp.usage.input_tokens, resp.usage.output_tokens)
        new = st.sanitize(raw, today)
        new["done"], new["not_done"] = _performed(raw, today)
        return new, raw.get("reply", "").strip(), raw.get("question", "").strip()
    except Exception as exc:  # noqa: BLE001 - zamieniamy na tryb uproszczony i mówimy o tym użytkownikowi
        log.warning("claude failed: %s: %s", type(exc).__name__, exc)
        return _fallback(text, state, today, type(exc).__name__)
