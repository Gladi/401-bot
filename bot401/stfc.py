"""
401-Bot - Allianzen und Mitglieder von stfc.pro (nur lesen, nur normale Seiten, nie /api/ - siehe robots.txt).

`/servers/<n>` enthält im eingebetteten Next.js-Payload (self.__next_f.push) alle Allianzen des Servers,
`/alliances/<id>` die vollständige Mitgliederliste (Spieler-ID, Name, Level, Rang, beigetreten). Jede Seite wird
höchstens alle CACHE_SECONDS einmal abgerufen (nur im Arbeitsspeicher), mit eigenem User-Agent und kurzem Timeout.
Nichts davon landet auf der Platte - gespeichert wird nur die Verknüpfung verifizierter Nutzer (siehe db).
"""
import difflib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import aiohttp

log = logging.getLogger("bot401.stfc")

HOME_SERVER = 401
BASE = "https://stfc.pro"
USER_AGENT = "401-Bot (Discord bot of the STFC server 401 community; contact via stfc.pro)"
CACHE_SECONDS = 15 * 60
RETRY_AFTER_FAILURE = 120
_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', re.S)


@dataclass(frozen=True)
class AllianceInfo:
    alliance_id: int
    tag: str
    name: str
    server: int
    power: int = 0               # für den Ranglisten-Vorschlag der Gebietswahl
    rank: int = 0                # Platz auf dem Server (stfc.pro "server_rank"; 0 = unbekannt)
    players: int = 0             # Spielerzahl der Allianz


@dataclass(frozen=True)
class Player:
    player_id: int
    name: str
    tag: str
    rank: str
    level: int
    joined: str        # Datum, seit dem der Spieler in der Allianz ist (wie stfc.pro es liefert)
    server: int = 0    # 0 = unbekannt (Allianzseiten von Server 401)
    alliance: str = ""  # Name der Allianz (nur von der Spielerseite)


def _payload(html: str) -> str:
    return "".join(json.loads('"' + chunk + '"') for chunk in _PUSH_RE.findall(html))


def _arrays(payload: str, key: str):
    """Alle JSON-Arrays hinter "key":[ im Payload. raw_decode liest bis zum passenden Ende - Klammern in Namen
    ("Ab]c") zählen dabei nicht mit."""
    decoder = json.JSONDecoder()
    pos = 0
    marker = f'"{key}":['
    while (m := payload.find(marker, pos)) != -1:
        start = m + len(marker) - 1
        try:
            value, end = decoder.raw_decode(payload, start)
        except ValueError:
            pos = start + 1                 # kaputtes Stück überspringen, weitersuchen
            continue
        yield value
        pos = end


def parse_ranking(html: str, server: int) -> List[AllianceInfo]:
    """Alle Allianzen einer /servers/<n>-Seite in Ranglisten-Reihenfolge (Platz 0 = unbekannt, ans Ende)."""
    out: Dict[int, AllianceInfo] = {}
    for items in _arrays(_payload(html), "alliances"):
        for a in items:
            if isinstance(a, dict) and a.get("id") and a.get("tag"):
                tag = str(a["tag"]).strip().upper()
                out.setdefault(int(a["id"]), AllianceInfo(int(a["id"]), tag, str(a.get("name") or tag), server,
                                                          _int(a.get("power")), _int(a.get("server_rank")),
                                                          _int(a.get("players"))))
    return sorted(out.values(), key=lambda a: (a.rank == 0, a.rank))


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def by_tag(ranking: List[AllianceInfo]) -> Dict[str, AllianceInfo]:
    """Kürzel (groß) -> Allianz; bei doppeltem Kürzel gilt die höher platzierte."""
    out: Dict[str, AllianceInfo] = {}
    for a in ranking:
        out.setdefault(a.tag, a)
    return out


def parse_server(html: str, server: int) -> Dict[str, AllianceInfo]:
    """Kürzel (groß) -> Allianz, aus einer /servers/<n>-Seite."""
    return by_tag(parse_ranking(html, server))


def parse_players(html: str) -> Dict[int, Player]:
    """Spieler einer /alliances/<id>-Seite (Einträge kommen doppelt vor -> nach playerid zusammengefasst)."""
    out = {}
    for items in _arrays(_payload(html), "players"):
        for p in items:
            if isinstance(p, dict) and p.get("playerid") and p.get("owner"):
                out[int(p["playerid"])] = Player(int(p["playerid"]), str(p["owner"]), str(p.get("tag") or ""),
                                                 str(p.get("rankdesc") or ""), int(p.get("level") or 0),
                                                 str(p.get("ajoined") or ""))
    return out


PROFILE_URL_RE = re.compile(r"stfc\.pro/players/(\d{1,15})", re.I)


def profile_id(text: str) -> Optional[int]:
    """Spieler-ID aus einem stfc.pro-Link ("https://stfc.pro/players/123…") oder der reinen Zahl; sonst None."""
    text = (text or "").strip()
    if m := PROFILE_URL_RE.search(text):
        return int(m.group(1))
    return int(text) if text.isdigit() and 1 <= len(text) <= 15 else None


def parse_profile(html: str) -> Optional[Player]:
    """Spieler einer /players/<id>-Seite ("initialPlayer"): auch ohne Allianz und von jedem Server. Ohne Allianz sind
    Rang und Beitrittsdatum leer (stfc.pro behält dort den alten Rang)."""
    payload = _payload(html)
    marker = '"initialPlayer":'
    if (m := payload.find(marker)) == -1:
        return None
    try:
        p, _end = json.JSONDecoder().raw_decode(payload, m + len(marker))
    except ValueError:
        return None
    if not isinstance(p, dict) or not p.get("playerid") or not p.get("owner"):
        return None
    member = bool(p.get("allianceid"))
    return Player(int(p["playerid"]), str(p["owner"]), str(p.get("tag") or "").strip().upper() if member else "",
                  str(p.get("rankdesc") or "") if member else "", int(p.get("level") or 0),
                  str(p.get("ajoined") or "") if member else "", int(p.get("server") or 0),
                  str(p.get("name") or "") if member else "")


def normalize(name: str) -> str:
    """Für den Vergleich: klein, ohne Akzente, ohne Leer- und Sonderzeichen."""
    key = "".join(c for c in unicodedata.normalize("NFKD", name).lower() if c.isalnum())
    return key or "".join(name.casefold().split())      # Namen nur aus Sonderzeichen ("★★") nicht verlieren


def find(players: Dict[int, Player], name: str) -> Optional[Player]:
    key = normalize(name)
    return next((p for p in players.values() if normalize(p.name) == key), None) if key else None


def suggestions(players: Dict[int, Player], name: str, limit: int = 5, cutoff: float = 0.6) -> List[Player]:
    by_norm = {normalize(p.name): p for p in players.values()}
    return [by_norm[h] for h in difflib.get_close_matches(normalize(name), list(by_norm), n=limit, cutoff=cutoff)]


SERVER_HOOK = None   # async (server, Liste AllianceInfo) - jede frisch geladene Serverseite (X12: Stand mit Abrufzeit)


class StfcPro:
    """Abrufe mit Zwischenspeicher; liefert None, wenn stfc.pro nicht erreichbar ist."""

    def __init__(self, session: Optional[aiohttp.ClientSession] = None):
        self.session = session
        self._cache: Dict[str, tuple] = {}             # URL -> (Zeitpunkt, Daten)
        self._failed: Dict[str, float] = {}            # URL -> letzter Fehlschlag (je Seite - eine kaputte Server-
                                                       # nummer sperrt nicht alle übrigen Abrufe)

    async def _get(self, path: str, parse, max_age: float = CACHE_SECONDS, stale_ok: bool = True):
        """stale_ok=False: bei einem Fehlschlag None statt alter Daten (der Abgleich soll nicht mit altem Stand
        entscheiden)."""
        hit = self._cache.get(path)
        if hit and time.monotonic() - hit[0] < max_age:
            return hit[1]
        fallback = hit[1] if hit and stale_ok else None
        if time.monotonic() - self._failed.get(path, -1e9) < RETRY_AFTER_FAILURE:
            return fallback
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        try:
            async with self.session.get(BASE + path, headers={"User-Agent": USER_AGENT},
                                        timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status != 200:
                    raise aiohttp.ClientResponseError(resp.request_info, (), status=resp.status)
                data = parse(await resp.text())
        except (aiohttp.ClientError, TimeoutError) as exc:
            log.warning("stfc.pro %s nicht erreichbar: %s", path, type(exc).__name__)
            self._failed[path] = time.monotonic()
            return fallback
        if not data:
            log.warning("stfc.pro %s: nichts gefunden (Format geändert?)", path)
            return fallback
        self._failed.pop(path, None)
        self._cache[path] = (time.monotonic(), data)
        if SERVER_HOOK is not None and path.startswith("/servers/"):
            try:
                await SERVER_HOOK(int(path.rsplit("/", 1)[1]), data)
            except Exception:                           # noqa: BLE001 - Speichern darf den Abruf nie stören
                log.warning("Serverseite nicht gespeichert", exc_info=True)
        return data

    async def ranking(self, server: int = HOME_SERVER, stale_ok: bool = True) -> Optional[List[AllianceInfo]]:
        """Alle Allianzen des Servers nach Platz (dieselbe Seite und derselbe Zwischenspeicher wie alliances())."""
        return await self._get(f"/servers/{server}", lambda html: parse_ranking(html, server), stale_ok=stale_ok)

    async def alliances(self, server: int = HOME_SERVER, stale_ok: bool = True) -> Optional[Dict[str, AllianceInfo]]:
        ranking = await self.ranking(server, stale_ok)
        return by_tag(ranking) if ranking else None

    async def players(self, alliance_id: int, max_age: float = CACHE_SECONDS,
                      stale_ok: bool = True) -> Optional[Dict[int, Player]]:
        return await self._get(f"/alliances/{alliance_id}", parse_players, max_age, stale_ok)

    async def alliance_page(self, alliance_id: int) -> Tuple[str, Optional[Dict[int, Player]]]:
        """R18-9 [N]: die eigene Seite einer Allianz, ohne Zwischenspeicher. "ok" = Seite mit Mitgliedern, "gone" = 404
        oder eine Seite ohne Mitglieder, "unreachable" = Netz, Zeitüberschreitung oder eine andere Antwort (5xx, 429)."""
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        try:
            async with self.session.get(BASE + f"/alliances/{int(alliance_id)}", headers={"User-Agent": USER_AGENT},
                                        timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status == 404:
                    return "gone", None
                if resp.status != 200:
                    return "unreachable", None
                players = parse_players(await resp.text())
        except (aiohttp.ClientError, TimeoutError):
            return "unreachable", None
        if players:
            self._cache[f"/alliances/{int(alliance_id)}"] = (time.monotonic(), players)
            return "ok", players
        return "gone", None

    async def profile(self, player_id: int, max_age: float = CACHE_SECONDS,
                      stale_ok: bool = True) -> Optional[Player]:
        """Ein Spieler über seine eigene Seite (normale Seite, kein /api/) - für Spieler ohne Allianz und Gäste."""
        return await self._get(f"/players/{int(player_id)}", parse_profile, max_age, stale_ok)

    async def close(self):
        if self.session is not None and not self.session.closed:
            await self.session.close()
