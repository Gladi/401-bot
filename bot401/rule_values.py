"""
401-Bot - Werte, die der Bot aus dem Text der Gebietsregeln liest (SPEC 2.1), und ihre Gültigkeit je Season (2.4).

Gelesen werden: 2.3 Rangbänder, 4.2 Mindeststufe ("2* or higher"), 4.3 Stunden je Zug, 1.2 Tage Vorlauf einer
Abstimmung, 3.1 "top 6". Nicht gelesen (fest im Code oder Sheet): "72 hours", "30 weeks", "8 hours", "14 days",
"10 days" - ändert sich so etwas, meldet der Bot nur "check whether the bot needs an update".

Muster sind robust gegen Unicode-Striche und "Five (5)" (dann zählt nur die Zahl in Klammern). Ist ein Wert nicht
lesbar, bleibt der alte (der Aufrufer meldet das). Keine Discord-Aufrufe - gut testbar.
"""
import datetime as dt
import re
from typing import Dict, List, Optional, Tuple

# Abschnitt -> Wertname (nur Gebietsregeln)
WATCHED = {"2.3": "bands", "4.2": "min_tier", "4.3": "hours", "1.2": "vote_days", "3.1": "qoda_top"}
KEY_OF = {name: key for key, name in WATCHED.items()}
# Werte, falls die Regeln (noch) nicht importiert sind oder ein Abschnitt fehlt - Stand der Regeln vom 2026-12-12
DEFAULTS = {"bands": [[1, 3, 5], [4, 6, 4], [7, 10, 3], [11, 18, 2]], "min_tier": 2, "hours": 16, "vote_days": 21,
            "qoda_top": 6}
LIMITS = {"min_tier": (1, 5), "hours": (1, 168), "vote_days": (0, 84), "qoda_top": (2, 25)}
SEASON_WEEKS = 12

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"), "-")
_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_WORD_RE = "|".join(sorted(_WORDS, key=len, reverse=True))
# Zahl: "Five (5)" -> 5 (nur die Klammer zählt), "5", "five"
# Ziffern nie als Teil einer Dezimalzahl ("1.5" ist unlesbar, nicht 5 - Review R8)
NUM = rf"(?P<{{g}}x>[A-Za-z]+\s*\(\s*(?P<{{g}}p>\d+)\s*\)|(?<![\d.,])(?P<{{g}}d>\d+)(?![.,]\d)|(?P<{{g}}w>{_WORD_RE}))"
_WORD_NEXT = re.compile(rf"[\s-]+(?:{_WORD_RE}|hundred)\b", re.I)
_WORD_PREV = re.compile(rf"\b(?:{_WORD_RE})[\s-]+$", re.I)


def _num(name: str) -> str:
    return NUM.replace("{g}", name)


def _value(m: re.Match, name: str) -> Tuple[Optional[int], Tuple[int, int]]:
    if m.group(name + "p") is not None:
        return int(m.group(name + "p")), m.span(name + "x")
    if m.group(name + "d") is not None:
        return int(m.group(name + "d")), m.span(name + "d")
    word = m.group(name + "w")
    if word is None:
        return None, (0, 0)
    start, end = m.span(name + "w")
    if _WORD_NEXT.match(m.string, end) or _WORD_PREV.search(m.string[:start]):
        return None, (start, end)                   # "twenty four": zusammengesetztes Zahlwort -> unlesbar
    return _WORDS[word.lower()], (start, end)


def normalize(text: str) -> str:
    """Striche vereinheitlichen; Review R15 M5 (Opus): Discord-Fett (**) und das Escape \\* längengleich entschärfen,
    damit "**1*** or higher" und "1\\* or higher" wie "1* or higher" gelesen werden (Fundstellen bleiben gültig)."""
    return text.translate(_DASHES).replace("\\*", " *").replace("**", "  ")


BAND_RE = re.compile(rf"Ranks?\s+(?P<lo>\d+)(?:\s*-\s*(?P<hi>\d+))?\s*[:*\s]*\s*{_num('n')}\s+territor", re.I)
# Stufe nur mit Kennzeichen: "T2", "tier 2", "2*" oder "2 stars" - nicht jede Zahl vor "or higher" (Review R8)
TIER_RE = re.compile(r"(?:\bT(?P<t1>\d)\b|\btier\s*(?P<t2>\d)\b|(?<![\d.,])(?P<t3>\d)\s*(?:\*|-?\s*stars?))"
                     r"\s*(?:or|and)\s+(?:higher|above|more)", re.I)
HOURS_RE = re.compile(rf"\b{_num('h')}\s*(?:-\s*)?(?:hours?|hrs?|h)\b", re.I)   # R15 M5: auch "16h", "16 hrs"
OTHER_UNIT_RE = re.compile(rf"\b{_num('u')}\s*(?:-\s*)?(?:days?|weeks?|minutes?|mins?)\b", re.I)   # R13 N4
DAYS_RE = re.compile(rf"\b{_num('d')}\s*days?\s+before\b", re.I)
TOP_RE = re.compile(rf"\btop\s+{_num('n')}\b", re.I)


def _bands(text: str):
    bands, spans = [], []
    for m in BAND_RE.finditer(text):
        lo = int(m["lo"])
        hi = int(m["hi"]) if m["hi"] else lo
        n, span = _value(m, "n")
        bands.append([lo, hi, n])
        spans += [m.span("lo"), span] + ([m.span("hi")] if m["hi"] else [])
    bands.sort()
    ok = bool(bands) and bands[0][0] == 1 and all(lo <= hi and n and n > 0 for lo, hi, n in bands) and all(
        b[0] == a[1] + 1 for a, b in zip(bands, bands[1:]))
    return (bands if ok else None), spans


def _first(regex: re.Pattern, group: str, text: str, digits_only: bool = False):
    """Der Wert des Musters im Abschnitt. Mehrere Treffer mit verschiedenen Werten -> unlesbar (Review R8:
    „Within 2 hours … up to 16 hours“ darf nicht 2 ergeben)."""
    found, spans = [], []
    for m in regex.finditer(text):
        value, span = (int(m[group]), m.span(group)) if digits_only else _value(m, group)
        found.append(value)
        spans.append(span)
    if not found:
        return None, []
    return (found[0] if len(set(found)) == 1 else None), spans


def read_one(name: str, text: str):
    """(Wert oder None, Fundstellen) für einen Wertnamen aus dem Text seines Abschnitts."""
    text = normalize(text)
    if name == "bands":
        return _bands(text)
    if name == "min_tier":
        found, spans = [], []
        for m in TIER_RE.finditer(text):
            group = next(g for g in ("t1", "t2", "t3") if m[g] is not None)
            found.append(int(m[group]))
            spans.append(m.span(group))
        value = found[0] if found and len(set(found)) == 1 else None
    elif name == "hours":
        value, spans = _first(HOURS_RE, "h", text)
        if value is not None and OTHER_UNIT_RE.search(text):   # Review R13 N4 (Sonnet): „1 day 4 hours“ -> unlesbar
            value = None
    elif name == "vote_days":
        value, spans = _first(DAYS_RE, "d", text)
    else:
        value, spans = _first(TOP_RE, "n", text)
    low, high = LIMITS[name]
    return (value if value is not None and low <= value <= high else None), spans


def residue(name: str, text: str) -> str:
    """Abschnittstext ohne die gelesenen Zahlen - unterscheidet sich der Rest, hat sich mehr als der Wert geändert."""
    text = normalize(text)
    _value_, spans = read_one(name, text)
    for start, end in sorted(spans, reverse=True):
        if end > start:
            text = text[:start] + "#" + text[end:]
    return re.sub(r"\s+", " ", text).strip()


def read_all(blocks: List[dict], previous: Optional[dict] = None) -> Tuple[dict, List[str]]:
    """Alle Werte aus den Blöcken einer Fassung. Nicht lesbar -> Wert der vorigen Fassung (sonst Standard).
    -> (Werte, Namen der nicht lesbaren)."""
    base = dict(DEFAULTS, **(previous or {}))
    texts = {b["key"]: b["text"] for b in blocks}
    values, unreadable = {}, []
    for key, name in WATCHED.items():
        value = read_one(name, texts[key])[0] if key in texts else None
        if name == "bands" and value is not None and value[-1][1] < base["bands"][-1][1]:
            value = None                            # R8: Bänder müssen mindestens bis zum bisher letzten Rang reichen
        if value is None:
            unreadable.append(name)
            value = base[name]
        values[name] = value
    return values, unreadable


def changed_keys(old: List[dict], new: List[dict]) -> List[str]:
    """Schlüssel der Abschnitte, die sich zwischen zwei Fassungen geändert haben (geändert, neu, entfernt)."""
    before = {b["key"]: b["text"] for b in old}
    after = {b["key"]: b["text"] for b in new}
    keys = [k for k in after if before.get(k) != after[k]] + [k for k in before if k not in after]
    return keys


def count_for(bands: List[List[int]], rank: int) -> int:
    return next((n for low, high, n in bands if low <= rank <= high), 0)


def fmt(name: str, value) -> str:
    if name == "bands":
        return ", ".join(f"{lo}-{hi}: {n}" if lo != hi else f"{lo}: {n}" for lo, hi, n in value)
    if name == "min_tier":
        return f"{value}*"
    return str(value)


# ---------- Gültigkeit (2.4) ----------
def day(ts: float) -> dt.date:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date()


def in_time(vote_start: float, season_start: float, days: int) -> bool:
    """Regel 1.2: Abstimmung hat >= days Tage vor dem Season-Start begonnen. Tagesgenau (UTC-Kalendertag), im
    Zweifel zugunsten der Abstimmung."""
    return day(vote_start) <= day(season_start) - dt.timedelta(days=days)


def next_season(estimate: Optional[float], after: float) -> Optional[float]:
    """Der erste Season-Start nach `after`, ausgehend von einer Schätzung (in 12-Wochen-Schritten weitergezählt)."""
    if estimate is None:
        return None
    step = SEASON_WEEKS * 7 * 86400
    while estimate <= after:
        estimate += step
    return estimate


def is_valid(version: dict, season_start: float) -> bool:
    """Gilt diese Fassung für die Season mit diesem Start? Erste Fassung (Import) immer. Abstimmungen, die beim
    Übernehmen als rechtzeitig galten, bleiben gültig (R9.1); "Apply now" (1.4) gilt für die nächste Season."""
    if version.get("source") == "import" or version.get("version") == 1:
        return True
    created = version.get("created_at") or 0
    if created >= season_start:
        return False
    judged = version.get("season_start")             # R8: Urteil/„Apply now“ nur für die Season, gegen die es fiel
    same = judged is None or abs(judged - season_start) < SEASON_WEEKS * 7 * 86400 / 2
    if version.get("apply_now_at") and same:
        return True
    if version.get("verdict") == "season" and same:
        return True
    start = version.get("vote_start")
    if start is None:
        start = created
    return in_time(start, season_start, DEFAULTS["vote_days"] if version.get("vote_days") is None else version["vote_days"])


def effective(versions: List[dict], season_start: float) -> Tuple[dict, Dict[str, int]]:
    """Für die Season gültige Werte, bestimmt je Wert (2.4). versions: Fassungen mit "values" (dict), aufsteigend.
    Eine ungültige Fassung trägt ihre Änderungen nicht bei; eine spätere gültige Änderung desselben Werts schon.
    -> (Werte, Name -> Fassung, aus der der Wert stammt)."""
    values, source = dict(DEFAULTS), {}
    previous = None
    for v in versions:
        current = v.get("values") or {}
        if previous is None:
            values.update(current)
            source = {name: v["version"] for name in current}
        elif is_valid(v, season_start):
            for name, value in current.items():
                if previous.get(name) != value:
                    values[name] = value
                    source[name] = v["version"]
        previous = current
    return values, source
