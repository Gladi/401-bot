"""
401-Bot - vorübergehendes Modul: noch nicht verknüpfte Mitglieder von Hand mit stfc.pro verbinden (reine Logik).

Die Karte im Management-Bereich (cogs/linking.py) zeigt immer eine Person; hier stehen Reihenfolge, Blättern und die
Namensvorschläge. Vorschläge sind nur eine Schätzung, verknüpft wird erst nach Bestätigung eines Admins.
"""
import bisect
import difflib
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from bot401 import names, stfc

PAREN_TAG_RE = re.compile(r"^\(([^\W_]{1,6})\)\s*(.*)$", re.S)     # "(ZA)Jo Example" -> ZA
CUTOFF = 0.6
SAME_TAG_BONUS = 0.05


def split_display(display: str) -> Tuple[Optional[str], str]:
    """Kürzel und Namensteil aus dem Server-Profilnamen: "[ZA] zockTORA", "(ZA)Jo", "[78] [ABC] Name", "Name"."""
    _server, tag, rest = names.split_nick(display)
    if tag is None and (m := PAREN_TAG_RE.match(rest)):
        tag, rest = m.group(1).upper(), m.group(2).strip()
    return tag, rest


def name_keys(*raw: Optional[str]) -> List[str]:
    """Vergleichsschlüssel aus Profilname, globalem Namen und Benutzernamen (normalisiert, ohne Dubletten)."""
    out = []
    for value in raw:
        if not value:
            continue
        key = stfc.normalize(split_display(value)[1])
        if len(key) >= 2 and key not in out:
            out.append(key)
    return out


def similarity(key: str, other: str) -> float:
    """0..1. Enthält ein Name den anderen (Saisonnamen: "Sleepy65" in "SleepySpock65"), zählt das hoch."""
    score = difflib.SequenceMatcher(None, key, other).ratio()
    short, long = sorted((key, other), key=len)
    if len(short) >= 4 and short in long:
        score = max(score, 0.8 + 0.2 * len(short) / len(long))
    return score


def candidates(keys: Sequence[str], tag: Optional[str], players: Iterable[stfc.Player], taken: Iterable[int] = (),
               limit: int = 5, cutoff: float = CUTOFF) -> List[Tuple[stfc.Player, float]]:
    """Beste stfc.pro-Spieler zu den Namensschlüsseln; schon verknüpfte Spieler-IDs (taken) fallen weg.
    Gleiche Allianz wie im Profilnamen gibt einen kleinen Bonus (nur für die Reihenfolge, nicht für den Wert)."""
    taken = set(taken)
    scored = []
    for p in players:
        if p.player_id in taken:
            continue
        norm = stfc.normalize(p.name)
        score = max((similarity(k, norm) for k in keys), default=0.0)
        if score >= cutoff:
            scored.append((score + (SAME_TAG_BONUS if tag and p.tag.upper() == tag else 0), score, p))
    scored.sort(key=lambda x: (-x[0], x[2].name.casefold(), x[2].player_id))
    return [(p, score) for _rank, score, p in scored[:limit]]


def sort_key(display: str, user_id: int) -> Tuple[str, str, int]:
    """Reihenfolge der Karte: nach Kürzel im Profilnamen (ohne Kürzel ans Ende), dann Name."""
    tag, rest = split_display(display)
    return (tag or "￿", rest.casefold(), user_id)


def neighbour(order: List[Tuple[str, str, int]], current: Optional[Tuple[str, str, int]], step: int) -> Optional[int]:
    """Nachbar in der sortierten Liste (im Kreis). current muss nicht (mehr) in der Liste stehen - etwa weil die Person
    gerade verknüpft wurde: dann zählt ihre Stelle in der Sortierung. step 0 = current selbst bzw. der nächste."""
    if not order:
        return None
    if current is None:
        return order[0][2] if step >= 0 else order[-1][2]
    i = bisect.bisect_left(order, current)
    present = i < len(order) and order[i] == current
    if step == 0:
        return order[i % len(order)][2]
    if step > 0:
        return order[(i + (1 if present else 0)) % len(order)][2]
    return order[(i - 1) % len(order)][2]


def flatten(pool: Dict[str, Optional[Dict[int, stfc.Player]]]) -> Dict[int, stfc.Player]:
    return {pid: p for roster in pool.values() if roster for pid, p in roster.items()}
