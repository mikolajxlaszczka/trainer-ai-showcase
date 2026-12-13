"""Minimalny klient Telegram Bot API."""
from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger("coach.tg")
LIMIT = 4000  # Telegram: max 4096 znaków na wiadomość


def _split(text: str) -> list[str]:
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > LIMIT:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    return parts + [cur.rstrip("\n")] if cur.strip() else parts


def send(token: str, chat_id: str, text: str) -> bool:
    ok = True
    for part in _split(text):
        for attempt in range(1, 4):
            try:
                r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                  data={"chat_id": chat_id, "text": part}, timeout=15)
                if r.ok:
                    break
                log.error("sendMessage HTTP %s: %s", r.status_code, r.text[:200])
                if r.status_code in (400, 401, 403):  # błąd trwały - ponawianie nic nie da
                    ok = False
                    break
            except requests.RequestException as exc:
                log.warning("sendMessage próba %d: %s", attempt, exc)
            time.sleep(2 ** attempt)
        else:
            ok = False
    return ok


def get_updates(token: str, offset: int | None, timeout: int) -> list[dict]:
    params = {"timeout": timeout, "allowed_updates": '["message"]'}
    if offset is not None:
        params["offset"] = offset
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", params=params, timeout=timeout + 15)
    r.raise_for_status()
    return r.json().get("result", [])
