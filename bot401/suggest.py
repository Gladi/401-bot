"""
401-Bot - Vorschläge für die Gebietswahl ("faule" Allianzen): ein Klick statt Namen oder Link (reine Logik).

- community: volle Anzahl, kein T1 isolieren, nichts für Regel 4.2 liegen lassen, und die folgenden Ränge sollen ihre
  volle Anzahl noch bekommen können (Vorausrechnung, Heuristik); erst dann Isogenit.
- isogenite: volle Anzahl, zuerst möglichst jede Isogenit-Stufe (1⇴ T1, 2⇴ T2, 3⇴ T3/Qoda), dann die höhere Stufe -
  ohne Menge (entschieden 2026-10-27). Bei gleicher Abdeckung: mehr Gebiete mit 3⇴, dann mit 2⇴, dann mit 1⇴
  (Nutzer 2026-12-13, statt Summe der Stufen). Geoden zählen nicht, andere Rohstoffe nur auf der Karte.

Der Vorschlag ist nur eine Vorlage: die Allianz sieht ihn in der Vorschau und bestätigt wie bei einer eigenen Wahl.
"""
from typing import Callable, Iterable, List, Optional, Sequence, Set, Tuple

from bot401.territory import TerritoryMap

LOOKAHEAD = 12                  # so viele beste Kandidaten bekommen die Vorausrechnung (community)


def iso_value(m: TerritoryMap, tids: Iterable[str]) -> Tuple[int, int, int, int]:
    """(verschiedene Isogenit-Stufen, Gebiete mit 3⇴, mit 2⇴, mit 1⇴) - größer ist besser, z. B. 3⇴+3⇴+2⇴+1⇴ ->
    (3, 2, 1, 1) schlägt 3⇴+2⇴+2⇴+2⇴+1⇴ -> (3, 1, 3, 1)."""
    grades = [g for t in tids for g in m.iso.get(t, ())]
    return (len(set(grades)),) + tuple(grades.count(g) for g in (3, 2, 1))


def candidates(m: TerritoryMap, count: int, taken: Set[str], qoda: Optional[str] = None,
               qoda_taken: Sequence[str] = (), strict: bool = True, reach: Optional[int] = None,
               min_tier: int = 2) -> List[frozenset]:
    """Alle gültigen Auswahlen genau dieser Anzahl (gleiche Prüfung wie bei der Abgabe, Stufe aus Regel 4.2; ohne
    strict nur die mit dem kleinsten unvermeidbaren Verstoß, Z43)."""
    least = None if strict else m.least_isolated(count, set(taken), qoda, qoda_taken, reach, min_tier)
    return [sub for sub in m._connected_subsets(m.selectable - set(taken), count)
            if not m.validate(list(sub), count, set(taken), qoda, qoda_taken, strict=strict, reach=reach,
                              min_tier=min_tier, least=least)[0]]


def _quick_pick(m: TerritoryMap, count: int, taken: Set[str], min_tier: int = 2) -> Set[str]:
    """Für die Vorausrechnung: die erste gültige Auswahl ohne isoliertes T1 (sonst irgendeine, sonst weniger)."""
    for strict in (True, False):
        for k in range(count, 0, -1):
            fallback = None
            for sub in m._connected_subsets(m.selectable - taken, k):
                if m.validate(list(sub), k, taken, strict=strict, min_tier=min_tier)[0]:
                    continue
                if not m.lonely_t1(taken, set(sub)):
                    return set(sub)
                fallback = fallback or set(sub)
            if fallback:
                return fallback
    return set()


def shortfall(m: TerritoryMap, taken: Set[str], later: Sequence[int], min_tier: int = 2) -> int:
    """Wie viele Gebiete fehlen den folgenden Rängen am Ende, wenn jede danach einfach gemeinschaftlich wählt."""
    taken, missing = set(taken), 0
    for count in later:
        pick = _quick_pick(m, count, taken, min_tier)
        missing += count - len(pick)
        taken |= pick
    return missing


def suggest(m: TerritoryMap, mode: str, count: int, taken: Set[str], qoda: Optional[str] = None,
            qoda_taken: Sequence[str] = (), later: Sequence[int] = (),
            reach: Optional[int] = None, min_tier: int = 2,
            keep_full: Optional[Callable[[frozenset], Optional[bool]]] = None) -> Optional[List[str]]:
    """Vorschlag für die Allianz am Zug. later: Gebietszahlen der folgenden Ränge in ihrer Reihenfolge.
    reach, min_tier: Regel 4.2 wie bei der Abgabe (siehe TerritoryMap.isolated).
    keep_full (2.6 Stufe 1): Prüfung „behalten alle Späteren ihre volle Zahl?“ - dann nur Kandidaten ohne Fehlbestand
    (in Rangfolge der Vorschläge, höchstens KEEP_FULL_TRIES Prüfungen); gibt es keinen, bleibt der beste Vorschlag."""
    taken = set(taken)
    strict = m.max_possible(count, taken, reach=reach, min_tier=min_tier,          # Review R12 H1 (Z40)
                            qoda=qoda, qoda_taken=qoda_taken) == count             # Review R15 L2: mit Qoda-Rolle
    found = candidates(m, count, taken, qoda, qoda_taken, strict, reach, min_tier)
    if not found:
        return None
    if mode == "isogenite":
        order = sorted(found, key=lambda s: (iso_value(m, s), -len(m.lonely_t1(taken, set(s))), _tiers(m, s)),
                       reverse=True)
        return _ordered(m, _first_full(order, keep_full))
    # community: erst grob (keine isolierten T1, freie Nachbarschaft erhalten), dann die besten vorausrechnen
    def rough(s):
        rest = taken | set(s)
        return len(m.lonely_t1(taken, set(s))), len(m.stranded(taken, set(s), reach, min_tier)), -_open_t1(m, rest), \
            tuple(-x for x in iso_value(m, s))
    short = sorted(found, key=rough)[:LOOKAHEAD]
    order = sorted(short, key=lambda s: (shortfall(m, taken | set(s), later, min_tier),) + rough(s))
    if keep_full is not None:
        order += [s for s in sorted(found, key=rough)[LOOKAHEAD:]]
    return _ordered(m, _first_full(order, keep_full))


KEEP_FULL_TRIES = 40


def _first_full(order: List[frozenset], keep_full) -> frozenset:
    """Erster Kandidat, bei dem alle Späteren ihre volle Zahl behalten (keep_full nicht False); sonst der erste."""
    if keep_full is not None:
        for cand in order[:KEEP_FULL_TRIES]:
            if keep_full(cand) is not False:
                return cand
    return order[0]


def _tiers(m: TerritoryMap, tids: Iterable[str]) -> int:
    return sum(m.territories[t].tier for t in tids)


def _open_t1(m: TerritoryMap, taken: Set[str]) -> int:
    """Freie T1, die noch einen freien Nachbarn haben - Startpunkte für Allianzen mit 2+ Gebieten."""
    free = m.selectable - taken
    return sum(1 for t in free if m.territories[t].tier == 1 and m.territories[t].neighbors & free)


def _ordered(m: TerritoryMap, tids: Iterable[str]) -> List[str]:
    return sorted(tids, key=lambda t: (-m.territories[t].tier, m.territories[t].name))
