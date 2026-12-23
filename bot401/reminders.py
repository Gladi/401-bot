"""Erinnerungshelfer (Paket 5.4, Stufe 2): eine Erinnerung hat einen Bezug (nach dem Start oder vor der Frist),
einmalige Schritte in Minuten (0..n) und optional einen Abstand in Minuten für weitere Erinnerungen danach.
Der Zustand liegt in der DB (Tabelle reminders), damit Neustarts nichts doppelt oder gar nicht senden.

Nur für neue Erinnerungen (5.1-5.3, 4.x, 2.x); bestehende Erinnerungen werden später einzeln umgestellt.
Draft-Pausen frieren nur Erinnerungen mit draft_id ein (db.pause_draft/unpause_draft verschieben sie).
Nach einer Pause des Bots wird nur der zuletzt fällige Schritt gesendet (kein Schwall alter Erinnerungen)."""
import logging
import time
from typing import Awaitable, Callable, Dict, List, Optional

log = logging.getLogger("bot401.reminders")

MINUTE = 60
MAX_REPEATS = 1000                     # Sicherung gegen endlose Abstände ohne Frist

# kind -> async handler(bot, reminder: dict, step: int) ; step = Nummer der gesendeten Erinnerung (0, 1, ...)
HANDLERS: Dict[str, Callable[..., Awaitable[None]]] = {}


def register(kind: str):
    """Decorator: Handler für eine Erinnerungsart anmelden."""
    def wrap(fn):
        HANDLERS[kind] = fn
        return fn
    return wrap


def times(base: str, start: float, deadline: Optional[float], steps: List[int], every: Optional[int],
          limit: int = MAX_REPEATS) -> List[float]:
    """Alle Zeitpunkte einer Erinnerung, aufsteigend und ohne Doppel. base 'start': Start + Schritt; base 'deadline':
    Frist - Schritt. every (Minuten): bei 'start' nach dem letzten Schritt (ohne Schritte ab dem Start) weiter im
    Abstand; bei 'deadline' ab dem Start im Abstand. Zeitpunkte ab der Frist und vor dem Start entfallen."""
    if base not in ("start", "deadline"):
        raise ValueError(base)
    if base == "deadline" and deadline is None:
        raise ValueError("deadline reminder without deadline")
    if base == "start":
        out = [start + int(m) * MINUTE for m in steps]
        last = max(out) if out else start
    else:
        out = [deadline - int(m) * MINUTE for m in steps]
        last = start
    if every and int(every) > 0:
        for _ in range(limit):
            last += int(every) * MINUTE
            if deadline is not None and last >= deadline:
                break
            out.append(last)
    return sorted({x for x in out if x >= start and (deadline is None or x < deadline)})


def next_time(rem: dict) -> Optional[float]:
    """Nächster Zeitpunkt nach `sent` gesendeten Erinnerungen (None = keine mehr)."""
    all_times = times(rem["base"], rem["start_at"], rem["deadline"], rem["steps"], rem["every"],
                      limit=rem["sent"] + 1 + len(rem["steps"]))
    return all_times[rem["sent"]] if rem["sent"] < len(all_times) else None


async def run_due(bot, now: Optional[float] = None, kinds: Optional[List[str]] = None) -> int:
    """Fällige Erinnerungen holen, je eine atomar beanspruchen (nur der zuletzt fällige Schritt) und senden."""
    from bot401 import db               # spät: db nutzt die Zeitrechnung dieses Moduls
    now = time.time() if now is None else now
    sent = 0
    for rem in await db.due_reminders(now, kinds):
        handler = HANDLERS.get(rem["kind"])
        if handler is None:             # Review R10 M1: ohne Handler nicht beanspruchen (bleibt fällig)
            log.warning("Erinnerung %s ohne Handler (%s)", rem["id"], rem["kind"])
            continue
        step = await db.claim_reminder(rem["id"], now)
        if step is None:                # anderer Takt war schneller oder inzwischen pausiert/erledigt
            continue
        try:
            await handler(bot, rem, step)
            sent += 1
        except Exception:  # noqa: BLE001 - einzelne Erinnerung darf den Takt nicht stoppen
            log.exception("Erinnerung %s (%s) nicht gesendet", rem["id"], rem["kind"])
            if not await db.retry_reminder(rem["id"], rem["sent"], now):
                log.error("Erinnerung %s (%s) nach %s Versuchen aufgegeben", rem["id"], rem["kind"],
                          db.REMINDER_RETRIES + 1)
    return sent
