"""
401-Bot - Gebiete für die Gebietswahl (Paket 8): Daten von territory.lol, Namen, Links, Prüfregeln, Kartenbild.

Reine Logik ohne Discord (gut testbar). Daten: territory.lol ("Gherkin's Territory Helper") - `static_eu.json`
(Gebiete mit Name, Tier, Nachbarn; Server 401 ist EU), `map_coords.json` (Umrisse), `system_data.json` (Rohstoffe je
System) und `materials.json` (Rohstoffnamen, Symbole). Einmal pro Saison abgerufen und im Datenordner zwischengespeichert,
nicht weitergegeben; die Quelle wird im Bot genannt. Die Rohstoff-Symbole sind Spielgrafiken von Scopely (Hinweis im Bild).

Teilen-Link `https://territory.lol/?d=<base64url>` mit `Server|JJJJMMTTHHMM|Allianz,Farbe,Modus,Gebiete;…`; Gebiete als
Base36-Index der nach ID sortierten Gebiete (Qoda zuletzt, wie auf der Seite).
"""
import base64
import difflib
import hashlib
import io
import json
import math
import os
import re
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, quote, unquote, urlparse

from bot401.texts import T as _T, tl as _tl

SITE = "https://territory.lol"


class Msg(str):
    """Prüfmeldung: verhält sich wie der englische Text (Admins, Logs, Vergleiche), trägt aber Schlüssel und Werte,
    damit Mitglieder sie in ihrer Sprache sehen (Paket 1.2): msg.tr(lang)."""

    def __new__(cls, key: str, **kw):
        obj = super().__new__(cls, _T[key].format(**kw))
        obj.key, obj.kw = key, kw
        return obj

    def tr(self, lang: str) -> str:
        return _tl(lang, self.key, **self.kw)

    def __reduce__(self):                      # copy/deepcopy/pickle (Prozess-Pool, Review R7): aus Schlüssel + Werten
        return _msg, (self.key, self.kw)

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


def _msg(key: str, kw: dict) -> "Msg":
    return Msg(key, **kw)


def tr_msg(msg, lang: str) -> str:
    """Meldung in der Sprache lang (fremde Texte bleiben, wie sie sind)."""
    return msg.tr(lang) if isinstance(msg, Msg) else str(msg)

DATA_FILES = {"static": "data/static_eu.json", "coords": "data/map_coords.json", "meta": "data/meta.json",
              "systems": "data/system_data.json", "materials": "data/materials.json"}
ISOGENITE = {"498024899": 1, "1136209286": 2, "288537760": 3}   # 1⇴/2⇴/3⇴ Raw Isogenite - zählt für die Wahl
ISOGENITE_IDS = {grade: rid for rid, grade in ISOGENITE.items()}
GEODE = "720389370"                              # Isogenit-Geode: kommt nach dem Abbau als Chance, wird ignoriert
SCOPELY = "Resource icons © Scopely, Inc. - Star Trek Fleet Command"
QODA_ID = "2088113723"
LATE_ADDITIONS = [QODA_ID]                      # bekommen auf territory.lol die letzten Indizes
QODA_A_SECOND = ("Framtid", "Duportas")         # Regel 3.5.2/3.5.3: A nimmt eins davon, B das andere
QODA_B_FIXED = "Nujord"
COLORS = ["#e53935", "#fb8c00", "#fdd835", "#7cb342", "#43a047", "#00897b", "#00acc1", "#1e88e5", "#3949ab",
          "#5e35b1", "#8e24aa", "#d81b60", "#6d4c41", "#546e7a", "#78909c", "#9e9d24"]
# fürs Bild: 20 gut unterscheidbare Farben (18 Allianzen) - die Links behalten die Palette von territory.lol
MAP_COLORS = ["#e6194b", "#3cb44b", "#ffe119", "#4363d8", "#f58231", "#911eb4", "#42d4f4", "#f032e6", "#bfef45",
              "#fabed4", "#469990", "#dcbeff", "#9a6324", "#fffac8", "#800000", "#aaffc3", "#808000", "#ffd8b1",
              "#000075", "#a9a9a9"]
FONT_FILES = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
RANK_COUNTS = [(1, 3, 5), (4, 6, 4), (7, 10, 3), (11, 18, 2)]       # Regel 2.3
SEARCH_LIMIT = 300_000                           # Obergrenze bei der Suche nach gültigen Auswahlen
FILL_BUDGET = 60_000                             # Obergrenze für can_fill (Schritte), danach "unbekannt"


def count_for_rank(rank: int) -> int:
    return next((n for low, high, n in RANK_COUNTS if low <= rank <= high), 0)


_FOLD = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ħ": "h", "ı": "i", "æ": "ae", "œ": "oe", "þ": "th"})


def _key(text: str) -> str:
    """Vergleichsschlüssel für Namen und Kürzel: ohne Akzente, Groß/klein und Sonderzeichen. Buchstaben, die NFKD nicht
    zerlegt (ø, ł, đ ...), werden vorher ersetzt - sonst wäre KØRN nicht KORN (so schreibt territory.lol es)."""
    text = unicodedata.normalize("NFKD", text.casefold().translate(_FOLD))
    return "".join(c for c in text if c.isalnum() and not unicodedata.combining(c))


@dataclass(frozen=True)
class Territory:
    tid: str
    name: str                    # Kurzname, z. B. "Perim"
    tier: int
    neighbors: FrozenSet[str]
    polygon: Tuple[Tuple[float, float], ...] = ()
    selectable: bool = True      # False: Tutorial-Zone (z. B. Tola) - auf der Karte, aber nicht wählbar

    @property
    def label(self) -> str:
        return f"{self.name} (T{self.tier})"


class TerritoryMap:
    def __init__(self, static: dict, coords: dict, season: str = "", systems: Optional[dict] = None,
                 materials: Optional[list] = None):
        polygons = {}
        for item in coords.get("territories", []):
            nums = [float(x) for x in str(item.get("points", "")).split()]
            polygons[str(item["id"])] = tuple(zip(nums[0::2], nums[1::2]))
        self.territories: Dict[str, Territory] = {}
        for tid, t in static["territories"].items():
            full = str(t["name"])
            name = full.split(" - ")[-1].strip()
            self.territories[str(tid)] = Territory(str(tid), name, int(t["tier"]),
                                                   frozenset(str(n) for n in t.get("neighbors", [])),
                                                   polygons.get(str(tid), ()),
                                                   not full.casefold().startswith("tutorial"))
        self.paths = [(p["x1"], p["y1"], p["x2"], p["y2"]) for p in coords.get("warp_paths", [])]
        self.systems = [(float(p["cx"]), float(p["cy"])) for p in coords.get("systems", [])]
        self.selectable = {tid for tid, terr in self.territories.items() if terr.selectable}
        self.season = season
        self.order = sorted(self.territories, key=lambda k: (k in LATE_ADDITIONS, int(k)))
        self.index = {tid: i for i, tid in enumerate(self.order)}
        self.by_key = {_key(t.name): tid for tid, t in self.territories.items()}
        # Rohstoffe je Gebiet (ohne Geoden): Isogenit zuerst, dann Art und Stufe
        self.materials = {str(e["id"]): e for e in (materials or [])}
        self.resources: Dict[str, List[str]] = {}
        for tid, t in static["territories"].items():
            found = []
            for node in t.get("node_ids", []):
                for rid in (systems or {}).get(str(node), {}).get("resource", []):
                    rid = str(rid)
                    if rid != GEODE and rid not in found:
                        found.append(rid)
            self.resources[str(tid)] = sorted(found, key=self._resource_order)
        self.iso = {tid: {ISOGENITE[r] for r in res if r in ISOGENITE} for tid, res in self.resources.items()}
        self.layouts: Dict[str, Dict[str, Tuple[float, float, int]]] = {}

    def _resource_order(self, rid: str):
        info = self.materials.get(rid, {})
        kind = str(info.get("resource_id", "")).split("_")[2:3] or [""]
        return rid not in ISOGENITE, kind[0], int(info.get("grade") or 0)

    # ---------- Namen ----------
    def tid(self, name: str) -> Optional[str]:
        return self.by_key.get(_key(name))

    def parse_names(self, text: str) -> Tuple[List[str], List[str]]:
        """Gebietsnamen aus freiem Text ("Perim, Tefkari and Hoobishan", mit "(T1)" o. ä.). -> (IDs, unbekannte
        Wörter mit Vorschlag). Tippfehler werden toleriert, wenn sie eindeutig nah an einem Namen sind."""
        text = re.sub(r"\(\s*t?\d\s*\)|\bt\d\b|\d\s*\*", " ", text, flags=re.I)
        parts = [p.strip(" .:-*'\"") for p in re.split(r",|;|\n|/|\+|&|\band\b|\bund\b", text, flags=re.I)]
        found, unknown = [], []
        keys = list(self.by_key)
        for part in filter(None, parts):
            k = _key(part)
            if not k:
                continue
            if k in self.by_key:
                found.append(self.by_key[k])
                continue
            close = difflib.get_close_matches(k, keys, n=2, cutoff=0.8)
            if len(close) == 1 or (close and difflib.SequenceMatcher(None, k, close[0]).ratio() >= 0.9):
                found.append(self.by_key[close[0]])
            else:
                hint = difflib.get_close_matches(k, keys, n=1, cutoff=0.5)
                unknown.append(Msg("terr_did_you_mean", part=part, name=self.territories[self.by_key[hint[0]]].name)
                               if hint else part)
        return list(dict.fromkeys(found)), unknown

    def names(self, tids: Iterable[str]) -> str:
        return ", ".join(self.territories[t].name for t in sorted(tids, key=lambda x: (-self.territories[x].tier,
                                                                                       self.territories[x].name)))

    # ---------- Links ----------
    def encode_link(self, alliances: Sequence[Tuple[str, int, Iterable[str]]], server: int = 401,
                    when: str = "") -> str:
        """alliances: (Name, Farbindex, Gebiets-IDs). when: JJJJMMTTHHMM (UTC) - Basis des Zeitplans auf der Seite."""
        parts = []
        for name, color, tids in alliances:
            idx = sorted(self.index[t] for t in tids if t in self.index)
            parts.append(",".join([quote(name), str(color % len(COLORS)), "0", "-".join(_b36(i) for i in idx)]))
        raw = "|".join([str(server), when or "000000000000", ";".join(parts)])
        return f"{SITE}/?d={base64.urlsafe_b64encode(raw.encode()).decode().rstrip('=')}"

    def decode_link(self, url: str) -> Dict[str, List[str]]:
        """Teilen-Link -> {Allianzname: Gebiets-IDs}. ValueError bei fremden/kaputten Links."""
        query = parse_qs(urlparse(url.strip("<> ")).query)
        if "d" not in query:
            raise ValueError("no d= parameter")
        data = query["d"][0]
        if len(data) > 20_000:                          # echte Links sind wenige hundert Zeichen lang
            raise ValueError("too large")
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode()
        fields = raw.split("|")
        if len(fields) < 3:
            raise ValueError("format")
        out = {}
        for entry in filter(None, fields[2].split(";")):
            cols = entry.split(",")
            if len(cols) < 4:
                continue
            name = unquote(",".join(cols[:-3]))         # Name mit rohem Komma: die letzten drei Spalten sind fest
            tids = []
            for token in cols[-1].split("-") if cols[-1] else []:
                token = re.sub(r"[({].*$", "", token).lower()  # Basis 36: Groß-/Kleinschreibung egal
                if not re.fullmatch(r"[0-9a-z]+", token):   # "-1--2", leere Stücke, Fremdzeichen: kaputter Link
                    raise ValueError("index")
                number = int(token, 36)
                if number >= len(self.order):                # Gebiet gibt es auf dieser Karte nicht
                    raise ValueError("index")
                tids.append(self.order[number])
            out[name] = list(dict.fromkeys(tids))       # ein Gebiet mehrfach im Link zählt einmal (Review R8)
        return out

    # ---------- Regeln ----------
    def connected(self, tids: Iterable[str]) -> bool:
        tids = set(tids)
        if len(tids) <= 1:
            return True
        start = next(iter(tids))
        seen, todo = {start}, [start]
        while todo:
            for n in self.territories[todo.pop()].neighbors:
                if n in tids and n not in seen:
                    seen.add(n)
                    todo.append(n)
        return seen == tids

    def isolated(self, taken: Set[str], reach: Optional[int] = None, min_tier: int = 2) -> Set[str]:
        """Regel 4.2: freie Gebiete ab T2, die niemand mehr nehmen kann - von keinem freien T1 über freie Gebiete
        erreichbar (eine Auswahl braucht ein T1 und muss zusammenhängen). reach: höchste Gebietszahl, die noch
        gewählt wird - weiter entfernte Gebiete (kürzester Weg ab einem freien T1 länger als reach Gebiete) kann
        keiner mehr nehmen, sie zählen schon als isoliert.
        min_tier: Stufe aus Regel 4.2 („2* or higher“). Ab 3 dürfen T2 isoliert werden; bei 1 (Paket 2.5) zählt
        auch ein freies T1 ohne freien Nachbarn - es kann nur noch allein genommen werden -, sofern noch jemand mehr
        als 1 Gebiet wählt (reach ≥ 2)."""
        free = self.selectable - set(taken)
        dist = {t: 1 for t in free if self.territories[t].tier == 1}
        todo = deque(dist)
        while todo:
            cur = todo.popleft()
            if reach is not None and dist[cur] >= reach:
                continue
            for n in self.territories[cur].neighbors:
                if n in free and n not in dist:
                    dist[n] = dist[cur] + 1
                    todo.append(n)
        out = {t for t in free - set(dist) if self.territories[t].tier >= max(2, min_tier)}
        if min_tier <= 1 and (reach is None or reach >= 2):
            out |= {t for t in free if self.territories[t].tier == 1 and not (self.territories[t].neighbors & free)}
        return out

    def validate(self, picks: Sequence[str], count: int, taken: Set[str], qoda: Optional[str] = None,
                 qoda_taken: Iterable[str] = (), strict: bool = True,
                 reach: Optional[int] = None, min_tier: int = 2,
                 least: Optional[int] = None) -> Tuple[List[str], List[str]]:
        """-> (Fehler, Hinweise). qoda: "A"/"B" für die Qoda-Allianzen der Regel 3.5, "solo" für den alleinigen
        Halter (8.2: muss Qoda nehmen), sonst None.
        qoda_taken: Gebiete, die Alliance A schon gewählt hat (für B). strict=False: Regel 4.2 ist nicht mehr
        einzuhalten (keine Wahl ohne Isolierung) - dann kein Fehler, siehe stranded. reach: siehe isolated."""
        errors, hints = [], []
        picks = list(dict.fromkeys(picks))
        chosen = set(picks)
        if not 1 <= len(picks) <= count:              # Paket 8.1: weniger erlaubt („up to“), mindestens 1
            errors.append(Msg("terr_count", count=count, n=len(picks)) if count == 1
                          else Msg("terr_count_range", count=count, n=len(picks)))
        busy = sorted(chosen & taken)
        if busy:
            errors.append(Msg("terr_taken", names=self.names(busy)))
        blocked = sorted(chosen - self.selectable)
        if blocked:
            errors.append(Msg("terr_tutorial", names=self.names(blocked)))
        if chosen and not any(self.territories[t].tier == 1 for t in chosen):
            errors.append(Msg("terr_need_t1"))
        if not self.connected(chosen):
            errors.append(Msg("terr_connected"))
        q, n = self.tid("Qoda"), self.tid(QODA_B_FIXED)
        pair = {self.tid(x) for x in QODA_A_SECOND}
        if qoda == "A":
            if q not in chosen or len(chosen & pair) != 1:
                errors.append(Msg("terr_qoda_a"))
            if n in chosen:
                errors.append(Msg("terr_nujord_reserved", nujord=QODA_B_FIXED))
        elif qoda == "solo" and q not in chosen:       # 8.2: alleiniger Halter (3.4.4) - Claim heißt Qoda nehmen
            errors.append(Msg("terr_qoda_solo"))
        elif qoda == "B":
            rest = pair - set(qoda_taken)
            if n not in chosen or not rest <= chosen or len(chosen & pair) != len(rest):
                errors.append(Msg("terr_qoda_b", nujord=QODA_B_FIXED, rest=self.names(rest)) if self.names(rest)
                              else Msg("terr_qoda_b_any", nujord=QODA_B_FIXED))
        before = self.isolated(taken, reach, min_tier)
        new_isolated = self.isolated(taken | chosen, reach, min_tier) - before
        if not strict and new_isolated and not errors:
            # Review R13 M2 (Sonnet) [A-auto, Z43]: 5.1.4 „cannot avoid“ - nur so wenig Verstoß wie unvermeidbar
            # (least = Minimum über alle gültigen Wahlen derselben Größe mit denselben Qoda-Vorgaben, least_isolated;
            # vom Aufrufer einmal je Zug gerechnet)
            if least is not None and len(new_isolated) > least:
                errors.append(Msg("terr_isolated_more", names=self.names(new_isolated), n=least))
        if strict and new_isolated and not errors:
            far = {x for x in new_isolated if self.territories[x].tier >= 2}
            if far:
                errors.append(Msg("terr_isolated", names=self.names(far)))
            if new_isolated - far:                   # Stufe 1: T1 ohne freien Nachbarn (Paket 2.5)
                errors.append(Msg("terr_isolated_t1", names=self.names(new_isolated - far)))
        if not errors:
            hints += self.hints(taken, chosen)
            # Keine Einnahme-Reihenfolge nach Tiers mehr (To-do 33, Nutzer 2026-12-18): im Spiel reicht T1 + zusammenhängend.
        return errors, hints

    def role_ok(self, subset: Set[str], qoda: Optional[str], qoda_taken: Iterable[str] = ()) -> bool:
        """Qoda-Vorgaben 3.5 für eine Auswahl (wie in validate)."""
        q, n = self.tid("Qoda"), self.tid(QODA_B_FIXED)
        pair = {self.tid(x) for x in QODA_A_SECOND}
        if qoda == "A":
            return q in subset and len(subset & pair) == 1 and n not in subset
        if qoda == "B":
            rest = pair - set(qoda_taken)
            return n in subset and rest <= subset and len(subset & pair) == len(rest)
        if qoda == "solo":
            return q in subset
        return True

    def least_isolated(self, k: int, taken: Set[str], qoda: Optional[str] = None, qoda_taken: Iterable[str] = (),
                       reach: Optional[int] = None, min_tier: int = 2, before: Optional[Set[str]] = None
                       ) -> Optional[int]:
        """Kleinste Zahl neu gegen 4.2 verstoßender Gebiete über alle gültigen Wahlen der Größe k (T1, zusammenhängend,
        Qoda-Vorgaben). None = keine gültige Wahl dieser Größe."""
        taken = set(taken)
        before = self.isolated(taken, reach, min_tier) if before is None else before
        best = None
        for subset in self._connected_subsets(self.selectable - taken, k):
            if not any(self.territories[t].tier == 1 for t in subset) or not self.role_ok(subset, qoda, qoda_taken):
                continue
            n = len(self.isolated(taken | subset, reach, min_tier) - before)
            if best is None or n < best:
                best = n
                if best == 0:
                    break
        return best

    def stranded(self, taken: Set[str], chosen: Set[str], reach: Optional[int] = None,
                 min_tier: int = 2) -> List[str]:
        """Freie Gebiete, die erst durch diese Wahl gegen Regel 4.2 verstoßen (Stufe min_tier, siehe isolated)."""
        return sorted(self.isolated(set(taken) | set(chosen), reach, min_tier)
                      - self.isolated(set(taken), reach, min_tier))

    def lonely_t1(self, taken: Set[str], chosen: Set[str]) -> List[str]:
        """Freie T1, die durch diese Wahl keinen freien Nachbarn mehr haben - spätere Allianzen bekommen dort nur noch
        1 Gebiet. Kein Regelverstoß, muss aber ausdrücklich bestätigt werden."""
        free = self.selectable - (taken | chosen)
        free_before = self.selectable - taken
        return sorted(t for t in free if self.territories[t].tier == 1 and not (self.territories[t].neighbors & free)
                      and self.territories[t].neighbors & free_before)

    def hints(self, taken: Set[str], chosen: Set[str]) -> List[str]:
        """Folgen für die nächsten Allianzen (keine Regelverstöße; isolierte T1 siehe lonely_t1)."""
        out = []
        free = self.selectable - (taken | chosen)
        free_before = self.selectable - taken
        for t in sorted(free, key=lambda x: self.territories[x].name):
            terr = self.territories[t]
            if terr.tier < 2:
                continue
            ways = terr.neighbors & free
            before = terr.neighbors & free_before
            if len(ways) == 1 and len(before) > 1:
                only = next(iter(ways))
                out.append(Msg("terr_hint_only_with", name=terr.name, other=self.territories[only].name))
        return out

    def max_possible(self, count: int, taken: Set[str], strict: bool = True, reach: Optional[int] = None,
                     min_tier: int = 2, qoda: Optional[str] = None, qoda_taken: Iterable[str] = ()) -> int:
        """Größte Anzahl <= count, für die es noch eine gültige Auswahl gibt (T1, zusammenhängend, Regel 4.2 nur
        bei strict; reach siehe isolated; mit qoda die Vorgaben 3.5 der Rolle - Review R14 M2)."""
        free = self.selectable - set(taken)
        before = self.isolated(taken, reach, min_tier)
        qoda_taken = list(qoda_taken)
        for k in range(count, 0, -1):
            for subset in self._connected_subsets(free, k):
                if any(self.territories[t].tier == 1 for t in subset) and \
                        (qoda is None or self.role_ok(subset, qoda, qoda_taken)) and \
                        (not strict or not (self.isolated(set(taken) | subset, reach, min_tier) - before)):
                    return k
        return 0

    def can_fill(self, sizes: Sequence[int], taken: Set[str], budget: int = FILL_BUDGET) -> Optional[bool]:
        """Bekommen alle folgenden Ränge noch ihre volle Anzahl (To-do 34)? Jede Auswahl zusammenhängend mit mindestens
        einem T1, alle gegenseitig frei - die Reihenfolge spielt dafür keine Rolle. True/False; None, wenn die Suche
        das Budget überschreitet (dann lieber keine Warnung als eine falsche). Regel 4.2 und die Qoda-Vorgaben zählen
        hier nicht."""
        need = sorted((k for k in sizes if k > 0), reverse=True)
        free = frozenset(self.selectable - set(taken))
        if not need:
            return True
        steps, failed = [0], set()
        tier1 = {t for t in self.territories if self.territories[t].tier == 1}

        def components(area):
            out, seen = [], set()
            for start in area:
                if start in seen:
                    continue
                comp, todo = {start}, [start]
                while todo:
                    for n in self.territories[todo.pop()].neighbors:
                        if n in area and n not in comp:
                            comp.add(n)
                            todo.append(n)
                seen |= comp
                out.append(comp)
            return out

        def grow(root, area, k):
            """Alle zusammenhängenden Mengen der Größe k mit root (ESU, jede genau einmal)."""
            stack = [({root}, {n for n in self.territories[root].neighbors if n in area})]
            while stack:
                sub, ext = stack.pop()
                if len(sub) == k:
                    yield sub
                    continue
                rest = sorted(ext, key=int)
                excl = set(sub)
                for u in sub:
                    excl |= self.territories[u].neighbors
                while rest:
                    w = rest.pop()
                    new = {n for n in self.territories[w].neighbors if n in area and n not in excl}
                    stack.append((sub | {w}, set(rest) | new))

        def solve(area, need):
            if not need:
                return True
            key = (area, need)
            if key in failed:
                return False
            steps[0] += 1
            if steps[0] > budget:
                raise TimeoutError
            slack = len(area) - sum(need)
            if slack < 0 or len(area & tier1) < len(need):
                failed.add(key)
                return False
            wasted = 0                     # Teile ohne T1 oder kleiner als die kleinste Auswahl bleiben sicher frei
            for comp in components(area):
                if not comp & tier1 or len(comp) < need[-1]:
                    wasted += len(comp)
            if wasted > slack:
                failed.add(key)
                return False
            # das am schwersten erreichbare Gebiet zuerst: es wird entweder Teil einer Auswahl oder bleibt frei
            root = min(area, key=lambda t: (sum(n in area for n in self.territories[t].neighbors), int(t)))
            for k in sorted(set(need), reverse=True):
                rest_need = list(need)
                rest_need.remove(k)
                for sub in grow(root, area, k):
                    if sub & tier1 and solve(area - sub, tuple(rest_need)):
                        return True
            if slack > 0 and solve(area - {root}, need):
                return True
            failed.add(key)
            return False

        try:
            return solve(free, tuple(need))
        except TimeoutError:
            return None

    def can_fill_ordered(self, turns: Sequence[Tuple[int, Optional[str]]], taken: Set[str], min_tier: int = 2,
                         qoda_taken: Iterable[str] = (), deadline: Optional[float] = None,
                         first_sizes: Optional[Sequence[int]] = None) -> Optional[bool]:
        """Paket 2.6: bekommen alle diese Züge (in Reihenfolge, je (Zahl, Qoda-Rolle)) ihre volle Zahl - jede Wahl
        zusammenhängend, mit T1, mit den Qoda-Vorgaben und ohne neuen Verstoß gegen Regel 4.2 (Stufe min_tier,
        reach = größte Zahl der Züge danach)? True/False; None, wenn die Zeitgrenze (deadline, time.time()) in der
        Suche erreicht ist (Threads sind nicht abbrechbar - die Suche prüft sie selbst).
        first_sizes: erlaubte Größen für den ersten Zug (Ausnahmetest 2.6: irgendeine Wahl 1..volle Zahl), sonst
        nur seine volle Zahl. qoda_taken: Gebiete der Qoda-A-Allianz, falls A schon gewählt hat."""
        import time as _time
        turns = [(int(k), role) for k, role in turns if int(k) > 0]
        if not turns:
            return True
        if first_sizes is None and self.can_fill([k for k, _r in turns], taken) is False:
            return False                                  # schon ohne Regel 4.2 unmöglich
        tier1 = {t for t in self.territories if self.territories[t].tier == 1}
        failed: Set[Tuple[frozenset, int, frozenset]] = set()
        ticks = [0]

        def check_time():
            ticks[0] += 1
            if deadline is not None and ticks[0] % 64 == 1 and _time.time() > deadline:
                raise TimeoutError

        def solve(taken_now: frozenset, i: int, a_picks: frozenset) -> bool:
            if i == len(turns):
                return True
            key = (taken_now, i, a_picks)
            if key in failed:
                return False
            reach = max((k for k, _r in turns[i + 1:]), default=0)
            before = self.isolated(set(taken_now), reach, min_tier)
            free = self.selectable - taken_now
            sizes = [turns[i][0]] if i or first_sizes is None else sorted(set(first_sizes), reverse=True)
            role = turns[i][1]
            for k in sizes:
                for sub in self._connected_subsets(free, k):
                    check_time()
                    if not sub & tier1 or (role and not self.role_ok(sub, role, a_picks)):
                        continue
                    if self.isolated(set(taken_now | sub), reach, min_tier) - before:
                        continue
                    rest = [kk for kk, _r in turns[i + 1:]]
                    if rest and self.can_fill(rest, set(taken_now | sub), budget=2_000) is False:
                        continue                          # schneller Ausschluss ohne Regel 4.2 (gleiche Grenze)
                    if solve(taken_now | sub, i + 1, sub if role == "A" else a_picks):
                        return True
            failed.add(key)
            return False

        try:
            return solve(frozenset(taken), 0, frozenset(qoda_taken))
        except TimeoutError:
            return None

    def _connected_subsets(self, free: Set[str], k: int):
        """Zusammenhängende Teilmengen der Größe k (ESU-Aufzählung, jede Menge genau einmal)."""
        order = {t: i for i, t in enumerate(sorted(free, key=int))}
        produced = 0
        for v in order:
            stack = [({v}, {n for n in self.territories[v].neighbors if n in free and order[n] > order[v]})]
            while stack:
                sub, ext = stack.pop()
                if len(sub) == k:
                    produced += 1
                    if produced > SEARCH_LIMIT:
                        return
                    yield frozenset(sub)
                    continue
                rest = sorted(ext, key=order.__getitem__)     # feste Reihenfolge: gleiche Vorschläge nach Neustart
                excl = set()
                for u in sub:
                    excl |= self.territories[u].neighbors
                while rest:
                    w = rest.pop()
                    new = {n for n in self.territories[w].neighbors
                           if n in free and order[n] > order[v] and n not in sub and n not in excl}
                    stack.append((sub | {w}, set(rest) | new))

    # ---------- Bild ----------
    # ---------- Kartenbild ----------
    def label_text(self, tid: str, owner: Optional[str] = None) -> str:
        terr = self.territories[tid]
        if not terr.selectable:
            return f"{terr.name}\nnot selectable"
        return f"{terr.name}\nT{terr.tier}" + (f" · {owner}" if owner else "")

    def layout_signature(self) -> str:
        raw = json.dumps([LAYOUT_VERSION, sorted((t, terr.polygon) for t, terr in self.territories.items()),
                          self.paths, self.systems, sorted(self.resources.items())])
        return hashlib.sha1(raw.encode()).hexdigest()

    def compute_layouts(self) -> Dict[str, Dict[str, Tuple[float, float, int]]]:
        """Freieste Stelle je Gebiet für den Block aus Name (+ Rohstoffen): ganz im Gebiet, möglichst weit weg von
        Warp-Wegen, Systemen und Rand. Dauert einige Sekunden - einmal pro Kartenstand, siehe save_layouts."""
        from PIL import Image, ImageDraw, ImageFont
        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        font = _font(ImageFont, 0, 14)
        out: Dict[str, Dict[str, Tuple[float, float, int]]] = {"owner": {}, "resources": {}}
        for tid, terr in self.territories.items():
            if len(terr.polygon) < 3:
                continue
            for mode in out:
                text = self.label_text(tid, "WWWWW" if terr.selectable else None)    # Platz für ein Kürzel
                tw, th = _text_size(draw, text, font)
                res = self.resources.get(tid, []) if mode == "resources" and terr.selectable else []
                best = None
                for variant in (range(len(VARIANTS)) if res else [0]):
                    w, h, _t, _i = _block(tw, th, res, variant)
                    found = _free_spot(terr.polygon, w, h, self.paths, self.systems)
                    if not found:
                        continue
                    # ohne Überschneidung vor allem anderen, dann die größeren Symbole, dann der Abstand
                    rank = (found[0][0] > 0, -variant, found[0])
                    if best is None or rank > best[0]:
                        best = (rank, found[1], variant)
                    if found[0][0] > 0:
                        break
                if best:
                    out[mode][tid] = (best[1][0], best[1][1], best[2])
        self.layouts = out
        return out

    def render(self, owners: Dict[str, Tuple[str, int]], highlight: Iterable[str] = (), title: str = "",
               resources="free") -> bytes:
        """PNG der Karte. owners: Gebiets-ID -> (Allianz, Farbindex). highlight: zuletzt gewählte Gebiete.
        resources: Rohstoffe unter den Namen (Isogenit größer) und Legende mit Hinweis auf Scopely - True auf allen
        Gebieten (Start, Abschluss), "free" nur auf freien (während der Wahl), False gar nicht."""
        from PIL import Image, ImageDraw, ImageFont
        width, height, legend_w = 1515, 1000, 300
        img = Image.new("RGBA", (width + legend_w, height), "#0b1220")
        draw = ImageDraw.Draw(img, "RGBA")
        small, big = _font(ImageFont, 0, 14), _font(ImageFont, 1, 22)
        highlight = set(highlight)
        for tid, terr in self.territories.items():
            if len(terr.polygon) < 3:
                continue
            owner = owners.get(tid)
            if not terr.selectable:
                fill = (22, 28, 40, 255)
            else:
                fill = _rgba(MAP_COLORS[owner[1] % len(MAP_COLORS)], 175) if owner else (40, 52, 78, 220)
            outline = (255, 255, 255, 255) if tid in highlight else (150, 165, 190, 160)
            draw.polygon(terr.polygon, fill=fill, outline=outline, width=4 if tid in highlight else 1)
        # Warp-Wege über den Flächen: dunkler Rand + helle Linie, damit sie auf jeder Farbe zu sehen sind
        for x1, y1, x2, y2 in self.paths:
            draw.line([(x1, y1), (x2, y2)], fill=(8, 12, 22, 200), width=6)
        for x1, y1, x2, y2 in self.paths:
            draw.line([(x1, y1), (x2, y2)], fill=(235, 240, 250, 235), width=3)
        for cx, cy in self.systems:
            draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(235, 240, 250, 255), outline=(8, 12, 22, 255), width=2)
        for tid, terr in self.territories.items():
            if len(terr.polygon) < 3:
                continue
            owner = owners.get(tid)
            text = self.label_text(tid, owner[0] if owner else None)
            show = resources is True or (resources == "free" and owner is None)
            res = self.resources.get(tid, []) if show and terr.selectable else []
            spot = self.layouts.get("resources" if res else "owner", {}).get(tid)
            if spot is None:
                spot = (sum(p[0] for p in terr.polygon) / len(terr.polygon),
                        sum(p[1] for p in terr.polygon) / len(terr.polygon), 0)
            tw, th = _text_size(draw, text, small)
            w, h, (tx, ty), placed = _block(tw, th, res, spot[2])
            left, top = spot[0] - w / 2, spot[1] - h / 2
            draw.multiline_text((left + tx, top + ty), text, font=small, fill=(240, 244, 250, 255), anchor="ma",
                                align="center", stroke_width=2, stroke_fill=(10, 16, 28, 255))
            for rid, size, dx, dy in placed:
                self._paste_icon(img, draw, rid, size, int(left + dx), int(top + dy), small)
        x, y = width + 20, 24
        draw.text((x, y), title or f"Territories {self.season}".strip(), font=big, fill=(240, 244, 250, 255))
        y += 40
        seen = {}
        for tid, (name, color) in owners.items():
            seen.setdefault(name, color)
        for name, color in seen.items():
            n = sum(1 for o in owners.values() if o[0] == name)
            draw.rectangle([x, y + 3, x + 18, y + 21], fill=_rgba(MAP_COLORS[color % len(MAP_COLORS)], 255))
            draw.text((x + 28, y + 2), f"{name}  ({n})", font=small, fill=(230, 236, 245, 255))
            y += 26
        if resources:
            y = self._legend(img, draw, x, y + 10, small)
            draw.text((width - 12, height - 12), SCOPELY, font=_font(ImageFont, 0, 13), fill=(200, 208, 222, 150),
                      anchor="rb")
            draw.text((x, height - 84), "Resource icons © Scopely, Inc.", font=small, fill=(140, 150, 170, 255))
        free = len(self.selectable - set(owners))
        draw.text((x, height - 60), f"Free: {free}", font=small, fill=(180, 190, 210, 255))
        draw.text((x, height - 36), "Map data: territory.lol", font=small, fill=(140, 150, 170, 255))
        out = io.BytesIO()
        img.convert("RGB").save(out, "PNG", optimize=True)
        return out.getvalue()

    def _legend(self, img, draw, x: int, y: int, font) -> int:
        draw.text((x, y), "Isogenite (counts for the choice):", font=font, fill=(240, 244, 250, 255))
        y += 24
        for rid, grade in sorted(ISOGENITE.items(), key=lambda kv: kv[1]):
            where = {1: "T1", 2: "T2", 3: "T3, Qoda"}[grade]
            self._paste_icon(img, draw, rid, 26, x, y, font)
            draw.text((x + 36, y + 5), f"{grade}⇴ Isogenite ({where})", font=font, fill=(230, 236, 245, 255))
            y += 32
        others = sorted({r for res in self.resources.values() for r in res if r not in ISOGENITE},
                        key=self._resource_order)
        if others:
            draw.text((x, y + 6), "Other resources (display only):", font=font, fill=(180, 190, 210, 255))
            y += 30
            kinds = {}
            for rid in others:                                  # je Art ein Beispiel (das Symbol zeigt die Stufe)
                info = self.materials.get(rid, {})
                kind = re.sub(r"^\S+\s+(Raw\s+)?", "", str(info.get("text", rid)))
                kinds.setdefault(kind, rid)
            for kind, rid in kinds.items():
                self._paste_icon(img, draw, rid, 22, x, y, font)
                draw.text((x + 32, y + 3), kind, font=font, fill=(200, 208, 222, 255))
                y += 26
        return y

    def _paste_icon(self, img, draw, rid: str, size: int, x: int, y: int, font):
        icon = _icon(self.materials.get(rid, {}).get("path", ""), size)
        if icon is not None:
            img.alpha_composite(icon, (x, y))
            return
        grade = ISOGENITE.get(rid) or self.materials.get(rid, {}).get("grade", "?")   # Ersatz ohne Symbol
        draw.ellipse([x, y, x + size, y + size], fill=(120, 130, 150, 255) if rid not in ISOGENITE else (171, 71, 188, 255))
        draw.text((x + size / 2, y + size / 2), str(grade), font=font, fill=(255, 255, 255, 255), anchor="mm")


# ---------- Bild: Blöcke aus Name und Rohstoffen ----------
LAYOUT_VERSION = 4
VARIANTS = [(28, 20, 4, "below"), (24, 18, 4, "below"), (22, 17, 3, "side")]   # Isogenit, andere, je Zeile, Lage
CLEAR = 8                                      # so viel Abstand zu Warp-Wegen/Systemen gilt als frei
_ICONS: Dict[Tuple[str, int], object] = {}


def _text_size(draw, text: str, font) -> Tuple[float, float]:
    box = draw.multiline_textbbox((0, 0), text, font=font, anchor="ma", align="center", stroke_width=2)
    return box[2] - box[0], box[3] - box[1]


def _block(tw: float, th: float, res: Sequence[str], variant: int):
    """Maße des Blocks und Lage von Text (Mitte oben) und Symbolen relativ zur linken oberen Ecke."""
    iso_size, other_size, per_row, side = VARIANTS[variant]
    rows = [list(res[i:i + per_row]) for i in range(0, len(res), per_row)]
    sizes = [[iso_size if r in ISOGENITE else other_size for r in row] for row in rows]
    row_w = [sum(sz) - 3 * (len(sz) - 1) for sz in sizes]
    row_h = [max(sz) for sz in sizes]
    icons_w, icons_h = max(row_w or [0]), sum(row_h) + 2 * max(len(rows) - 1, 0)
    placed = []
    if side == "side" and rows:
        w, h = tw + 6 + icons_w, max(th, icons_h)
        text_pos = (tw / 2, (h - th) / 2)
        ox, oy = tw + 6, (h - icons_h) / 2
    else:
        w, h = max(tw, icons_w), th + (4 + icons_h if rows else 0)
        text_pos = (w / 2, 0)
        ox, oy = None, th + 4
    y = oy
    for row, sz, rw, rh in zip(rows, sizes, row_w, row_h):
        x = ox if ox is not None else (w - rw) / 2
        for rid, size in zip(row, sz):
            placed.append((rid, size, x, y + (rh - size) / 2))
            x += size - 3
        y += rh + 2
    return w + 4, h + 2, (text_pos[0] + 2, text_pos[1] + 1), [(r, s, dx + 2, dy + 1) for r, s, dx, dy in placed]


def _inside(x: float, y: float, poly) -> bool:
    c = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _point_box(px: float, py: float, box) -> float:
    return math.hypot(max(box[0] - px, 0, px - box[2]), max(box[1] - py, 0, py - box[3]))


def _point_seg(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _seg_box(ax, ay, bx, by, box) -> float:
    """Abstand Strecke - Rechteck (0, wenn sie sich schneiden; Clipping nach Liang-Barsky)."""
    x0, y0, x1, y1 = box
    t0, t1, dx, dy = 0.0, 1.0, bx - ax, by - ay
    hit = True
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q < 0:
                hit = False
                break
        else:
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
            if t0 > t1:
                hit = False
                break
    if hit:
        return 0.0
    corners = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
    return min([_point_box(ax, ay, box), _point_box(bx, by, box)] + [_point_seg(cx, cy, ax, ay, bx, by) for cx, cy in corners])


def _free_spot(poly, w: float, h: float, paths, systems, step: int = 4):
    """-> ((Abstand zu Wegen/Systemen gedeckelt, Abstand zum Rand), (x, y)) oder None, wenn der Block nicht passt."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    reach = (min(xs) - w, min(ys) - h, max(xs) + w, max(ys) + h)
    near_paths = [p for p in paths if _seg_box(*p, reach) == 0]
    near_systems = [s for s in systems if _point_box(s[0], s[1], reach) == 0]
    edges = [(a[0], a[1], b[0], b[1]) for a, b in zip(poly, poly[1:] + poly[:1])]
    best = None
    for gx in range(int(min(xs) + w / 2), int(max(xs) - w / 2) + 1, step):
        for gy in range(int(min(ys) + h / 2), int(max(ys) - h / 2) + 1, step):
            box = (gx - w / 2, gy - h / 2, gx + w / 2, gy + h / 2)
            if not _inside(gx, gy, poly):
                continue
            d_edge = min(_seg_box(*e, box) for e in edges)
            if d_edge == 0 or not _inside(box[0], box[1], poly):
                continue
            d_obst = min([_seg_box(*p, box) for p in near_paths] +
                         [max(_point_box(sx, sy, box) - 6, 0) for sx, sy in near_systems] + [CLEAR * 2])
            score = (min(d_obst, CLEAR), d_edge)
            if best is None or score > best[0]:
                best = (score, (gx, gy))
    return best


def _icon(path: str, size: int):
    """Symbol aus dem Datenordner (einmal von territory.lol geladen), skaliert und zwischengespeichert."""
    if not path:
        return None
    key = (path, size)
    if key not in _ICONS:
        try:
            from PIL import Image
            _ICONS[key] = Image.open(os.path.join(ICON_DIR, os.path.basename(path))).convert("RGBA").resize(
                (size, size), Image.LANCZOS)
        except (OSError, ValueError):
            _ICONS[key] = None
    return _ICONS[key]


def _font(image_font, index: int, size: int):
    """DejaVu (kann Ø, Ä …), sonst die eingebaute Schrift von Pillow."""
    try:
        return image_font.truetype(FONT_FILES[index], size)
    except OSError:
        return image_font.load_default(size=size)


def _b36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        number, rest = divmod(number, 36)
        out = digits[rest] + out
        if number == 0:
            return out


def _rgba(color: str, alpha: int) -> Tuple[int, int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16), alpha


# ---------- Daten holen und zwischenspeichern ----------
DATA_DIR = "/app/data" if os.path.isdir("/app/data") else "."
CACHE_FILE = os.environ.get("BOT401_TERRITORY_CACHE") or os.path.join(DATA_DIR, "territory_cache.json")
LAYOUT_FILE = os.path.join(DATA_DIR, "territory_layout.json")
ICON_DIR = os.path.join(DATA_DIR, "territory_icons")
UA = {"User-Agent": "401-Bot (STFC server 401 community)"}
MAX_JSON_BYTES = 20 * 1024 * 1024      # je Datendatei (heute einige hundert KB)
MAX_ICON_BYTES = 2 * 1024 * 1024       # je Symbol (heute bis ~250 KB)


async def _limited(resp, limit: int) -> bytes:
    """Ganzen Inhalt bis zum Ende lesen, höchstens limit Bytes. (content.read(n) liefert nur, was gerade im Puffer
    liegt - so wurden die Symbole 2026-12-12 nach ~16 KB abgeschnitten, To-do 30.)"""
    parts, size = [], 0
    async for chunk in resp.content.iter_chunked(64 * 1024):
        size += len(chunk)
        if size > limit:
            raise ValueError(f"{resp.url} larger than {limit} bytes")
        parts.append(chunk)
    return b"".join(parts)


def _png_ok(data: bytes) -> bool:
    """Lässt sich das Bild vollständig lesen? (abgeschnittene Dateien scheitern beim load())"""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as img:
            img.load()
        return True
    except Exception:  # noqa: BLE001 - jede Art von kaputter Datei
        return False


async def fetch(session) -> dict:
    """Aktuelle Daten von territory.lol (static_eu, map_coords, meta, Rohstoffe) - ein Abruf pro Datei."""
    out = {}
    for key, path in DATA_FILES.items():
        async with session.get(f"{SITE}/{path}", headers=UA, timeout=30, allow_redirects=False) as resp:
            resp.raise_for_status()
            if resp.status != 200:                  # auch keine Weiterleitung zu einem anderen Ziel
                raise ValueError(f"{path}: HTTP {resp.status}")
            out[key] = json.loads(await _limited(resp, MAX_JSON_BYTES))
    return out


async def fetch_icons(session, m: "TerritoryMap") -> int:
    """Fehlende Symbole der Rohstoffe auf der Karte einmal laden (Spielgrafiken von Scopely, über territory.lol)."""
    os.makedirs(ICON_DIR, exist_ok=True)
    loaded = 0
    for rid in sorted({r for res in m.resources.values() for r in res}):
        path = str(m.materials.get(rid, {}).get("path", ""))
        target = os.path.join(ICON_DIR, os.path.basename(path))
        if not re.fullmatch(r"assets/[\w.-]+\.png", path):
            continue
        if os.path.exists(target):                  # vorhandene Datei nur behalten, wenn sie vollständig ist
            with open(target, "rb") as fh:
                if _png_ok(fh.read()):
                    continue
        async with session.get(f"{SITE}/{path}", headers=UA, timeout=30, allow_redirects=False) as resp:
            if resp.status != 200 or resp.content_type != "image/png":
                continue
            try:
                data = await _limited(resp, MAX_ICON_BYTES)
            except ValueError:
                continue
        if not _png_ok(data):
            continue
        with open(target + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(target + ".tmp", target)
        loaded += 1
    _ICONS.clear()
    return loaded


def from_data(data: dict) -> TerritoryMap:
    return TerritoryMap(data["static"], data["coords"], str(data.get("meta", {}).get("tcSeason", "")),
                        data.get("systems"), data.get("materials"))


def save_cache(data: dict, path: str = CACHE_FILE):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def load_cache(path: str = CACHE_FILE) -> Optional[TerritoryMap]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return from_data(data)


def ensure_layouts(m: TerritoryMap, path: str = LAYOUT_FILE) -> bool:
    """Gespeicherte Namenspositionen nehmen, wenn sie zum Kartenstand passen; sonst neu berechnen und speichern.
    -> True, wenn neu berechnet wurde."""
    sig = m.layout_signature()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("signature") == sig:
            m.layouts = {mode: {tid: tuple(v) for tid, v in spots.items()} for mode, spots in data["layouts"].items()}
            return False
    except (OSError, ValueError, KeyError):
        pass
    layouts = m.compute_layouts()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"signature": sig, "layouts": layouts}, fh)
    os.replace(tmp, path)
    return True
