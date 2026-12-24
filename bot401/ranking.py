"""
401-Bot - Ranking-Datensatz je Season (SPEC 2.3): Termine rückwärts aus dem Season-Start, Season-Name, Rangliste mit
Reserve bis Rang 25. Keine Discord- oder Netzaufrufe - gut testbar.

Ablauf: Admins geben nur den Season-Start an. Ranking = Season-Start − 14 Tage (Regel 2.2.2) um 13:00 UTC,
Draftstart = Season-Start − draft_lead_days (Regel 1.3.4) um 12:00 UTC, Season-Start selbst 20:00 UTC.
"""
import datetime as dt
import re
from typing import Dict, Iterable, List, Optional, Sequence

from bot401 import rule_values as rv

SEASON_HOUR, DRAFT_HOUR, RANKING_HOUR = 20, 12, 13   # UTC (Nutzer 2026-12-12 / 2026-12-14)
RANKING_DAYS = 14                                     # Regel 2.2.2 (fest im Code, 2.1)
CARD_HOURS = 8                                        # F7/X14: Frist einer Admin-Karte mit Vorschlag


def card_deadline(posted: float, hours: int = CARD_HOURS) -> float:
    """F7/X14 [N]: Frist einer Admin-Karte - `hours` ab dem Posten, das Ende auf das nächste 06:00 bzw. 18:00 UTC
    aufgerundet (genau 06:00/18:00 bleibt)."""
    end = dt.datetime.fromtimestamp(posted + hours * 3600, dt.timezone.utc)
    for hour in (6, 18):
        cand = end.replace(hour=hour, minute=0, second=0, microsecond=0)
        if cand >= end:
            return cand.timestamp()
    return (end.replace(hour=6, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)).timestamp()
RESERVE = 25                                          # je Rang Kürzel + stfc.pro-ID bis Rang 25 (3.4)


def at_hour(day: dt.date, hour: int) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, hour, tzinfo=dt.timezone.utc)


def plan_dates(season_day: dt.date, lead_days: int) -> Dict[str, float]:
    """Season-Start-Tag -> Zeitstempel für Season-Start, Ranking und Draftstart."""
    if not 0 < lead_days < RANKING_DAYS:
        raise ValueError("lead_days")                 # 2.3: draft_lead_days muss < 14 sein
    return {"season_at": at_hour(season_day, SEASON_HOUR).timestamp(),
            "ranking_at": at_hour(season_day - dt.timedelta(days=RANKING_DAYS), RANKING_HOUR).timestamp(),
            "draft_at": at_hour(season_day - dt.timedelta(days=lead_days), DRAFT_HOUR).timestamp()}


def when_of(ts: float) -> str:
    """Zeitstempel -> JJJJMMTTHHMM (drafts.start_date, territory.lol)."""
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y%m%d%H%M")


def next_season_name(seasons: Iterable[str]) -> str:
    """Vorschlag „letzte Season + 1“ (W5): größte Zahl in den bekannten Season-Namen + 1, sonst leer."""
    numbers = [int(m[0]) for s in seasons if s and (m := re.search(r"\d+", str(s)))]
    return str(max(numbers) + 1) if numbers else ""


def build_entries(alliances: Iterable, eligible: Iterable[str], applied: Optional[Dict[int, str]] = None,
                  limit: int = RESERVE) -> List[dict]:
    """stfc.pro-Allianzen nach Stärke -> Rangliste der Allianzen mit RoE-Forum (eligible = Kürzel), bis Rang limit.
    applied: stfc.pro-ID -> im Bot umgesetztes Kürzel (solange Umbenennungen nur gemeldet werden)."""
    allowed, applied = set(eligible), applied or {}
    out = []
    for info in sorted(alliances, key=lambda a: -(getattr(a, "power", 0) or 0)):
        sid = getattr(info, "alliance_id", None)
        tag = applied.get(sid, info.tag)
        if tag not in allowed:
            continue
        out.append({"rank": len(out) + 1, "tag": tag, "stfc_id": sid if isinstance(sid, int) else None,
                    "name": getattr(info, "name", "") or tag, "power": int(getattr(info, "power", 0) or 0),
                    "players": getattr(info, "players", None),
                    "server_rank": getattr(info, "rank", None) or None})   # Platz unter allen Allianzen (Tabelle)
        if len(out) >= limit:
            break
    return out


def slots_from(entries: Sequence[dict], bands: List[List[int]]) -> List[tuple]:
    """Rangliste -> (Rang, Kürzel, Zahl) für alle Ränge mit Gebieten nach den eingefrorenen Bändern."""
    return [(e["rank"], e["tag"], n) for e in entries if (n := rv.count_for(bands, e["rank"]))]


def sheet_rows(entries: Sequence[dict], bands: List[List[int]]) -> List[List[str]]:
    """Anzeige im Blatt Territory Draft (nur Anzeige, T2): Rang, Zahl, Kürzel."""
    return [[str(e["rank"]), str(rv.count_for(bands, e["rank"]) or "–"), e["tag"], "", ""] for e in entries]


def top_tags(entries: Sequence[dict], top: int) -> List[str]:
    return [e["tag"] for e in entries[:top]]
