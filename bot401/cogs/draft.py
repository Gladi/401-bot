"""
401-Bot - Gebietswahl je Saison (Paket 8, "Territory Draft").

/draft ranking  Vorschlag der Rangliste aus stfc.pro (Power, nur RoE-bestätigte Allianzen) ins Blatt "Territory Draft"
/draft start    season, season_start (Datum, 20:00 UTC), optional draft_start (Datum, 12:00 UTC = geplanter Start).
                Rangliste aus dem Sheet, Qoda-Vorschlag (Blatt "Qoda History", Regel 3, "Change Qoda" in der Vorschau)
                -> Admins bestätigen ("Start anyway", wenn früher als Regel 1.3.4) -> sofort oder zur geplanten Zeit:
                A und B werden gefragt ("Pass on Qoda?"), danach wählt Allianz für Allianz (16 Stunden, Config).
Am Zug: Ping nur an die Territory-Person (ohne sie: Admiral), nach 8 Stunden (Config) ohne bestätigte Wahl eine
Erinnerung an Territory-Person, Admiral und Vize - ebenso bei der Qoda-Frage; Abgabe über den Button (Gebietsnamen oder territory.lol-Link),
Prüfung nach den Regeln (bot401.territory), Vorschau mit "Confirm", danach Kartenbild + Link für alle.
Kanäle (Nutzer 2026-12-20): Qoda (Historie + A/B-Frage), Draft-Kanal (jeder Schritt, Buttons, beim Start geleert),
zwei Diskussionskanäle EN/DE (YATB-Brücke, der Bot schreibt dort nur kurze Hinweise mit Link - in der Sprache des
Kanals, ohne Pings; YATB übernimmt keine Nachrichten anderer Bots), Final Allocations (alle Endergebnisse).
Jeder Beitrag im Draft-Kanal und jede Erinnerung bekommt so einen Hinweis in beiden Diskussionskanälen.
Frist verpasst (Regel 4.4): einen Rang nach unten, die nächste Allianz rückt auf (Anzahl folgt dem Rang); Rang 18 bzw.
die letzte Allianz bleibt und bekommt eine neue Frist (Hinweis im Admin-Kanal).
Abgeben dürfen nur die Allianz-Zuständigen - auf dem Test-Server (BOT401_DEV_GUILD) auch Admins.
"""
import asyncio
import datetime as dt
import io
import json
import logging
import os
import time
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import access, db, locks, logs, ranking as rk, reminders, rule_values as rv, sheets, stfc, suggest, \
    territory as tt
from bot401.cogs.draft_alliance import AllianceMixin, NoContactButton, excluded_of, without_excluded
from bot401.cogs.draft_help import (CHECK_CONFIRM, CHECK_PREVIEW, HELP_CARD_KINDS, CheckCardButton, HelpButton,
                                    HelpCardButton, HelpMixin, upcoming_turns)
from bot401.cogs.draft_ranking import RankCacheButton, RankingMixin, RankKeepButton, RankProposalButton, RankQodaButton
from bot401.cogs.setup import _channel, _role, admin_channel
from bot401.cogs.verify import is_admin
from bot401.texts import lang_of, t, tl, tu
from bot401.util import MAX_MESSAGE, SafeView, fit as _fit, fit_lines, guarded, loop_safe

log = logging.getLogger("bot401.draft")

NONE_MENTIONS = discord.AllowedMentions.none()
AMEND_STATUS = ("qoda", "running", "paused")      # /draft amend nur während der Wahl (danach /draft correct)
DISCUSSION = (("territory_discuss_en", "en"), ("territory_discuss_de", "de"))   # Diskussionskanäle und ihre Sprache
NO_T1 = "no_t1"         # Slot-Status: automatisch übersprungen, weil kein freies T1 mehr da war
QODA_CARDS = ("qoda_rules_msg", "qoda_history_msg")      # Config-Schlüssel der Karten im Qoda-Kanal, in Reihenfolge
HOUR = 3600
QODA_MISS_HOURS = 4               # G1 [N]: B-Kette - versäumter Qoda-Zug, je Stufe 4 h mehr
QODA_B_FIXED_SETS = {"Framtid": ("Aylus", "Duportas", "Nujord"),    # G1 [N]: feste Zuteilung für B bei 3 Gebieten,
                     "Duportas": ("Nujord", "Framtid", "Hrojost")}  # je nachdem, was A genommen hat
QODA_CARD_REMIND_STEPS = (240, 420)   # W9/X3 [A]: Erinnerungen der 8-h-Karte „Change Qoda“ beim Neustart
QODA_REMIND_STEPS = (480, 840)    # 4.2 U6.1 [A]: Qoda-Erinnerungen nach 480 und 840 Min (Frage + 2 = 3 Pings)
SNAPSHOT_PAUSE = 1.0    # Pause zwischen stfc.pro-Spielerabrufen beim Start-Snapshot (2c)
HEALTH_CHECK_EVERY = 6 * HOUR    # Auflösungs-/Fusionserkennung während des Drafts alle 6 h (schont stfc.pro)
HEALTH_PAUSE = 1.0               # Pause zwischen stfc.pro-Spielerabrufen bei Fusions-Scan (2c)
DISSOLVE_AFTER = 24 * HOUR       # Auflösung erst nach >= 24 h und >= 2 Beobachtungen
MERGE_CHOICE_AFTER = 24 * HOUR   # 24-h-Frist für Auswahlkarte wenn A und B beide gewählt haben
MERGE_THRESHOLD = 0.60           # 60 % der Start-Mitglieder in anderer Allianz (Q4-B)
MERGE_SHRINK_MAX = 5             # fehlend oder <= 5 Spieler -> Fusionskandidat
SHRINK_ALERT = 0.30              # R18-10 [N]: mehr als 30 % weniger Spieler als beim Start ohne Fusion -> Admin-Karte
SHRINK_CANDIDATES = 3            # R18-10: höchstens so viele „Merged into [X]“-Knöpfe
SHRINK_MIN_RATIO = 0.10          # Prüfrunde 18: Kandidat nur mit mindestens 10 % der Start-Mitglieder
SHRINK_CONFIRM = 1800            # Prüfrunde 18: zweite Beobachtung frühestens 30 Min nach der ersten
SHRINK_MASS = 1 / 3              # Prüfrunde 18: „schrumpft“ mehr als ein Drittel auf einmal -> Datenfehler, keine Karten
# Schalter 1 (b3/b4): aus = Auflösungen und Fusionen nur erkennen und melden, nie automatisch ausführen (auch nicht
# über Flush oder /draft resume). Seit Paket 4 an; aufgestaute Ereignisse werden vor der Ausführung frisch geprüft.
AUTO_HEALTH_ACTIONS = True
OUTBOX_RETRY = (300, 900, 1800, 3600, 3600, 3600)   # Z50: Abstände der Nachholversuche (s), danach aufgeben
STALL_AFTER = 180                 # Review R15 H1/M1: so lange muss ein Zug ohne Karte bzw. ohne Zug bestehen
REPOST_MAX_WAIT = 3600            # Review R16 M5: Nachposten der Zugkarte nach Fehlschlag 6, 12, 24 … Min, höchstens 1 h
REPOST_TELL_EVERY = 3600          # … und höchstens einmal je Stunde eine laute Admin-Meldung
# Review R11 M2 [A-auto, Z36]: X + Y -> neue Allianz Z vor dem Start erst mit V2 (Paket 4, Ansprechpartner beider
# Quellen am Platz) automatisch übernehmen - bis dahin nur melden, die Quellen behalten ihre Plätze.
MERGE_NEW_AT_START = False

def _fit_errors(template_key: str, lines: List[str], limit: int = MAX_MESSAGE) -> str:
    """Kopfzeile behalten, Fehlerliste zeilenweise auf <= limit kürzen (keine halbe Zeile, mit '… and N more')."""
    full = t(template_key, errors="\n".join(lines) or "–")
    if len(full) <= limit or not lines:
        return _fit(full, limit)
    kept: List[str] = []
    for idx, line in enumerate(lines):
        more = len(lines) - (idx + 1)
        tail = [f"… and {more} more"] if more else []
        cand = t(template_key, errors="\n".join(kept + [line] + tail))
        if len(cand) <= limit:
            kept.append(line)
        else:
            break
    if not kept:
        return _fit(full, limit)
    dropped = len(lines) - len(kept)
    return t(template_key, errors="\n".join(kept + ([f"… and {dropped} more"] if dropped else [])))


async def still_admin(interaction: discord.Interaction, user_id: int) -> bool:
    """Vorschau-Buttons: nur die Person, die sie geöffnet hat - und nur, solange sie noch Admin ist."""
    if interaction.user.id != user_id:
        return False
    if is_admin(interaction.user, await db.get_config(interaction.guild_id)):
        return True
    await interaction.response.send_message(t("admin_only"), ephemeral=True)
    return False


def test_server() -> bool:
    return bool(os.getenv("BOT401_DEV_GUILD")) and not os.getenv("BOT401_GUILD")


def pos(slot: dict) -> int:
    """Wirksamer Rang eines Platzes (Paket 4: `position`; `rank` ist nur noch die feste Zeile)."""
    return slot.get("position") or slot["rank"]


def picks_of(slot: dict) -> List[str]:
    return json.loads(slot["picks"] or "[]")


def taken_by(slots: List[dict], except_rank: Optional[int] = None) -> set:
    return {tid for s in slots if s["status"] == "done" and s["rank"] != except_rank for tid in picks_of(s)}


def _inactive_key(draft: Optional[dict], slot: Optional[dict]) -> str:
    """Klick auf eine Zugkarte, die gerade nicht gilt: in einer Pause eigener Hinweis statt „Zug vorbei“."""
    if draft and draft["status"] == "paused" and slot and slot["status"] == "active":
        return "draft_click_paused"
    return "draft_not_active"


def holders(draft: dict) -> List[str]:
    """Qoda-Allianzen, die zuerst wählen (nicht gepasst, Frist nicht verpasst)."""
    return [tag for tag, choice in ((draft["qoda_a"], draft["a_choice"]), (draft["qoda_b"], draft["b_choice"]))
            if tag and choice == "keep"]


def qoda_role(draft: dict, tag: str) -> Optional[str]:
    """Regel 3.5 gilt nur, wenn beide behalten. Behält nur eine den Claim, wählt sie zuerst und muss Qoda nehmen
    (8.2, Rolle „solo“; 3.5/3.6 entfallen, 3.4.4)."""
    keep = holders(draft)
    if len(keep) == 2:
        return "A" if tag == draft["qoda_a"] else "B" if tag == draft["qoda_b"] else None
    if keep == [tag]:
        return "solo"
    return None


def turn_fields(deadend: bool) -> dict:
    """Felder, die mit jedem neu geöffneten Zug zurückgesetzt werden (2.6/2.7: Prüfung, Hilfe, Sperre, Hinweis)."""
    return {"full_ok": 0, "help_json": None, "rejected_json": None, "submitted_at": None, "submitted_json": None,
            "deadend": int(deadend)}


def next_slot(draft: dict, slots: List[dict]) -> Optional[dict]:
    waiting = [s for s in slots if s["status"] == "waiting"]
    for tag in holders(draft):
        hit = next((s for s in waiting if s["tag"] == tag), None)
        if hit:
            return hit
    return waiting[0] if waiting else None


def qoda_passed(draft: dict, slots: Optional[List[dict]] = None) -> List[str]:
    """Wer auf Qoda gepasst hat (3.4.3). G2 [N]: haben beide Halter gepasst und nimmt einer der beiden Qoda danach im
    normalen Zug, zählt das als Qoda-Besitz für die Rotation (3.1.1) - er gilt dann nicht als gepasst. Nimmt eine
    andere Allianz Qoda, zählt das nicht. slots: Plätze des Drafts (Wahlen), sonst nur die Antworten."""
    pairs = ((draft["qoda_a"], draft["a_choice"]), (draft["qoda_b"], draft["b_choice"]))
    passed = [tag for tag, c in pairs if tag and c != "keep"]
    if slots and draft["qoda_a"] and draft["qoda_b"] and len(passed) == 2:
        took = {s["tag"] for s in slots if tt.QODA_ID in picks_of(s)}
        passed = [x for x in passed if x not in took]
    return passed


def qoda_rows(history: List[Tuple[str, str, str, List[str]]], draft: Optional[dict] = None,
              slots: Optional[List[dict]] = None):
    """Blatt Qoda History plus die laufende Entscheidung, sobald A und B geantwortet haben (bis sie im Sheet steht)."""
    rows = list(history)
    if draft and (draft["qoda_a"] or draft["qoda_b"]) and draft["status"] != "cancelled" \
            and "pending" not in (draft["a_choice"], draft["b_choice"]) \
            and draft["season"] not in {season for season, *_ in rows}:
        rows.append((draft["season"], draft["qoda_a"] or "", draft["qoda_b"] or "", qoda_passed(draft, slots)))
    return rows


def season_top(draft: Optional[dict], slots: Optional[List[dict]], n: int = 6) -> List[str]:
    """Top N der Season in der Reihenfolge beim Start (initial_ranking, sonst die Plätze nach Rang) - für die Spalte
    „Top 6“ der Qoda History und die Zeilen „Last 3“ der Karte."""
    items = []
    if draft and draft.get("initial_ranking"):
        try:
            items = sorted(json.loads(draft["initial_ranking"]), key=lambda i: int(i.get("rank") or 0))
        except (TypeError, ValueError):
            items = []
    tags = [i.get("tag") for i in items if i.get("tag")] or [s["tag"] for s in sorted(slots or [], key=lambda s: s["rank"])]
    return list(dict.fromkeys(tags))[:n]


def qoda_history_lines(history: List[Tuple[str, str, str, List[str]]], draft: Optional[dict] = None,
                       slots: Optional[List[dict]] = None, lost: Optional[Dict[str, Set[str]]] = None) -> List[str]:
    """Qoda-Entscheidungen je Saison als Zeilen der Karte "Qoda history". lost: weggefallene Halter je Saison (4.2,
    T9) - Anzeige „passed (lost)“."""
    lost = {k: set(v) for k, v in (lost or {}).items()}
    if draft:
        gone = {draft[f"qoda_{x}"] for x in ("a", "b") if draft.get(f"{x}_choice") == "lost" and draft.get(f"qoda_{x}")}
        if gone:
            lost.setdefault(str(draft["season"]).casefold(), set()).update(gone)

    def side(tag: str, passed: List[str], season: str) -> str:
        if not tag:
            return "–"
        if tag in lost.get(str(season).casefold(), ()):
            return t("qoda_history_lost", tag=f"[{tag}]")
        return t("qoda_history_passed", tag=f"[{tag}]") if tag in passed else f"**[{tag}]**"
    return [t("qoda_history_line", season=season, a=side(a, passed, season), b=side(b, passed, season))
            for season, a, b, passed in qoda_rows(history, draft, slots)]


def correction(m: tt.TerritoryMap, entries: Dict[str, List[str]], slots: List[dict],
               season: str, allow_qoda_drop: bool = False,
               values: Optional[dict] = None) -> Tuple[Dict[str, List[str]], List[str], List[str]]:
    """Korrigierte Karte (territory.lol-Link) nach Abschluss -> (neue Gebiete je Kürzel, Fehler, Hinweise).
    Meist geben Allianzen etwas ab, damit die letzten Ränge noch Gebiete bekommen. Die Gebietsregeln gelten weiter
    (Fehler): fremde/fehlende Allianzen, doppelte Gebiete, Tola, je geänderter Allianz T1 + zusammenhängend +
    höchstens die Zahl ihres Rangs, Qoda-Vorgaben 3.5. Weniger Gebiete sind erlaubt. Hinweis: freie Gebiete ab T2,
    die danach niemand mehr nehmen kann. values: eingefrorene Regelwerte der Season (Bänder 2.3, Stufe 4.2)."""
    values = values or {}
    bands, min_tier = values.get("bands"), int(values.get("min_tier") or 2)
    by_key = {tt._key(s["tag"]): s["tag"] for s in slots}
    new: Dict[str, List[str]] = {}
    errors, hints = [], []
    for name, tids in entries.items():
        tag = by_key.get(tt._key(name))
        if tag is None:
            if tids:
                errors.append(t("draft_correct_unknown", name=name, season=season))
            continue
        new[tag] = list(dict.fromkeys(tids))
    missing = [s["tag"] for s in slots if s["tag"] not in new]
    if missing:
        errors.append(t("draft_correct_missing", tags=", ".join(f"[{x}]" for x in missing)))
    seen: Dict[str, str] = {}
    for tag, tids in new.items():
        for tid in tids:
            if tid in seen and seen[tid] != tag:
                errors.append(t("draft_correct_double", name=m.names([tid])))
            seen[tid] = tag
    blocked = sorted(set(seen) - m.selectable)
    if blocked:
        errors.append(t("draft_correct_blocked", names=m.names(blocked)))
    if errors:
        return new, sorted(set(errors), key=errors.index), hints
    qoda_a = [x for s in slots if s["qoda"] == "A" for x in new.get(s["tag"], [])]
    for slot in slots:
        tids = new.get(slot["tag"], [])
        if not tids or set(tids) == set(picks_of(slot)):
            continue
        limit = amend_limit(bands, slot)
        if len(tids) > limit:
            errors.append(t("draft_correct_count", tag=slot["tag"], n=len(tids), rank=pos(slot), count=limit))
        others = set(seen) - set(tids)
        qoda_check = None if allow_qoda_drop else slot["qoda"]
        problems = m.validate(tids, len(tids), others, qoda_check, qoda_a, strict=False, min_tier=min_tier)[0]
        if allow_qoda_drop and slot["qoda"] in ("A", "B"):
            chosen, old_set = set(tids), set(picks_of(slot))
            gained = chosen - old_set
            q_tid, n_tid = m.tid("Qoda"), m.tid(tt.QODA_B_FIXED)
            pair = {m.tid(x) for x in tt.QODA_A_SECOND}
            if slot["qoda"] == "A":
                if n_tid and n_tid in gained:
                    problems.append(f"{tt.QODA_B_FIXED} is reserved for Alliance B (rule 3.5.3).")
                if len(chosen & pair) > 1 and (gained & pair):
                    problems.append("Alliance A (rule 3.5.2): take at most one of Framtid or Duportas.")
            elif slot["qoda"] == "B":
                if q_tid and q_tid in gained:
                    problems.append("Qoda is reserved for Alliance A (rule 3.5.2).")
        errors += [f"[{slot['tag']}] {e}" for e in problems]
    stranded = m.isolated(set(seen), min_tier=min_tier)
    if stranded:
        hints.append(t("draft_correct_stranded", names=m.names(stranded)))
    return new, errors, hints


def changes(m: tt.TerritoryMap, slots: List[dict], new: Dict[str, List[str]]) -> List[str]:
    """Unterschiede je Allianz: "[ZA] +Aylus · −Nujord"."""
    out = []
    for slot in slots:
        old, now = set(picks_of(slot)), set(new.get(slot["tag"], []))
        if old != now:
            parts = [f"+{m.names([x])}" for x in sorted(now - old, key=lambda x: m.territories[x].name)]
            parts += [f"−{m.names([x])}" for x in sorted(old - now, key=lambda x: m.territories[x].name)]
            out.append(f"[{slot['tag']}] " + " · ".join(parts))
    return out


def reach_of(slots: List[dict], exclude: Optional[int] = None) -> int:
    """Regel 4.2 schützt nur Gebiete, die noch jemand nehmen kann: höchste Gebietszahl, die noch gewählt wird.
    exclude: Rang der Allianz, deren Wahl gerade geprüft wird - für den Zustand nach ihrer Wahl zählen nur die
    Allianzen danach (Review R7: mit der eigenen Zahl blieb ein neu unerreichbares Gebiet unerkannt)."""
    return max((s["count"] for s in slots if s["status"] in ("active", "waiting") and s["rank"] != exclude),
               default=0)


def band_count(bands: Optional[List[List[int]]], rank: int) -> int:
    """Gebietszahl eines Rangs nach den eingefrorenen Bändern (2.3); ohne Bänder die festen aus Regel 2.3."""
    return rv.count_for(bands, rank) if bands else tt.count_for_rank(rank)


def qoda_sheet_note(draft: dict, took: List[str]) -> str:
    """Spalte „Note“ der Qoda History: vom Bot angehängt, G2 (Qoda im normalen Zug), 4.2 weggefallene Halter und
    R17-6 [N] der Tausch nach versäumtem Zug - in Klartext, nicht „G1“."""
    note = "added by the bot" + "".join(f"; [{x}] took Qoda in its regular turn" for x in took)
    note += "".join(f"; [{draft[f'qoda_{x}']}] {sheets.LOST_NOTE}" for x in ("a", "b")
                    if draft.get(f"{x}_choice") == "lost" and draft.get(f"qoda_{x}"))   # 4.2 (T9)
    if int(draft.get("qoda_swapped") or 0):
        note += f"; A/B swapped {int(draft['qoda_swapped'])}x - missed turn"
    return note


GONE = ("dissolved", "merged", "excluded")


def _qoda_merge_pause(draft: dict, choice: dict) -> bool:
    """R17-1b: Die Qoda-Fusionskarte ist in ihrer eigenen Pause klickbar (kein anderer Pausengrund)."""
    try:
        reasons = json.loads(draft.get("pause_reasons") or "[]")
    except (TypeError, ValueError):
        reasons = []
    return bool(choice.get("qoda")) and draft.get("status") == "paused" and reasons == ["qoda_merge"]


def ghost_aheads(slots: List[dict], snaps: Dict[int, dict]) -> Dict[int, set]:
    """Weggefallene Plätze mit gemerkter Vorgänger-Menge: {feste Zeile: Zeilen, die beim Wegfall davor lagen}."""
    dropped = {s["tag"].upper(): s["rank"] for s in slots if s["status"] in GONE}
    out: Dict[int, set] = {}
    for snap in snaps.values():
        rank = dropped.get(str(snap.get("tag") or "").upper())
        if rank is not None and snap.get("prev_ahead"):
            try:
                out[rank] = set(json.loads(snap["prev_ahead"]))
            except (TypeError, ValueError):
                continue
    return out


def ahead_set(slots: List[dict], slot: dict, position: int, ghosts: Dict[int, set]) -> List[int]:
    """4.1 restore (Review R17 M3): feste Zeilen, die beim Wegfall vor `slot` liegen - alle verbliebenen auf einem
    höheren Platz und die schon weggefallenen, deren eigene Vorgänger alle davor liegen. So kommt jeder Platz bei
    mehreren Restores in beliebiger Reihenfolge an seine alte Stelle zurück."""
    ahead = {s["rank"] for s in slots if s["rank"] != slot["rank"] and s["status"] not in GONE and pos(s) < position}
    grew = True
    while grew:
        grew = False
        for rank, before in ghosts.items():
            if rank != slot["rank"] and rank not in ahead and before <= ahead:
                ahead.add(rank)
                grew = True
    return sorted(ahead)


def restore_position(slots: List[dict], slot: dict, ahead: Optional[List[int]], fallback: int) -> int:
    """Platz beim Restore: direkt hinter der letzten noch vorhandenen Zeile, die beim Wegfall davor lag."""
    if ahead is None:
        return fallback
    before = [pos(s) for s in slots if s["rank"] in set(ahead) and s["rank"] != slot["rank"] and s["status"] not in GONE]
    return max(before, default=0) + 1


def amend_limit(bands: Optional[List[List[int]]], slot: dict) -> int:
    """4.1: Wer gewählt hat, behält seine Zahl (Spalte `allowed`, beim Wählen gesetzt) - auch als Amend-Grenze nach
    Aufrücken oder Fusion und nach „Fewer territories“. Sonst (oder ohne gespeicherten Wert) die Zahl der Position."""
    if slot.get("status") == "done" and slot.get("allowed"):
        return int(slot["allowed"])
    return band_count(bands, pos(slot))


def upcoming(draft: dict, slots: List[dict], rank: int, bands: Optional[List[List[int]]] = None) -> List[int]:
    """Gebietszahlen der Ränge, die nach diesem Zug noch wählen - in der Reihenfolge des Bots (Qoda zuerst)."""
    rest = [dict(s, status="done" if s["rank"] == rank else s["status"]) for s in slots]
    out = []
    while True:
        nxt = next_slot(draft, rest)
        if nxt is None:
            return out
        out.append(band_count(bands, pos(nxt)))
        nxt["status"] = "done"


STARTED = ("launching", "qoda", "running", "paused", "done", "failed")   # ein Draft der Season hat begonnen
RANKING_DELAY_RETRY = 3600         # stfc.pro beim Ranking nicht erreichbar: stündlich erneut (W4)
RANKING_DELAY_PING = 12 * 3600     # ... nach 12 h Admin-Ping, danach alle 12 h
LAUNCH_WAIT = 3600                 # Draftstart fällig, Ranking noch nicht eingefroren: 1 h später erneut
LAUNCH_WAIT_PING = 12 * 3600       # ... Admin-Ping höchstens alle 12 h (wie W4, Review R9 N4)
STFC_RETRY = 1800                  # 3.4: stfc.pro beim geplanten Start nicht erreichbar - alle 30 Min erneut
ORPHAN_AFTER = 300                 # Review R13 M1: angehaltener Draft ohne Karte -> nach 5 Min fortsetzen
UNCHECKED_CUTOFF_HOUR = 18         # ... längstens bis 18:00 UTC am Starttag, dann Karte „Start unchecked / Wait“
SAME_SEASON_WINDOW = 42 * 86400     # Review R11 M1: offener Datensatz < 6 Wochen entfernt = dieselbe Season
WAIT_MIN_WINDOW = 6 * 3600          # Review R10 N1: mindestens 6 h Versuche, auch bei spätem Start
CACHE_OFFER_AFTER = 24 * 3600      # X12: Karte „Use cached stfc.pro data“ nach 24 h Ranking-Verzug
STRICT_SEEN = 0.9                  # P3 [N]: ohne zweite Beobachtung erst ab 90 % gefundenen Ranking-IDs streichen
RESTART_STFC_WAIT = 2 * 3600       # Z42: Senats-Neustart wartet höchstens 2 h auf stfc.pro (alle 30 Min), dann Stand


def parse_day(text: str) -> dt.date:
    """Datum ohne Uhrzeit: "2026-12-24" oder "24.12.2026"."""
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(text)


class SubmitButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"b401:draft:submit:(?P<did>\d+):(?P<rank>\d+)"):
    def __init__(self, draft_id: int, rank: int):
        super().__init__(discord.ui.Button(label=t("draft_btn_submit"), emoji="🗺️", style=discord.ButtonStyle.primary,
                                           custom_id=f"b401:draft:submit:{draft_id}:{rank}"))
        self.draft_id, self.rank = draft_id, rank

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["did"]), int(match["rank"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").open_submit(interaction, self.draft_id, self.rank)


class SuggestButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"b401:draft:suggest:(?P<mode>community|isogenite):(?P<did>\d+):(?P<rank>\d+)"):
    """Für "faule" Allianzen: Vorschlag per Klick (gemeinschaftlich oder auf Isogenit), danach Vorschau + Confirm."""

    def __init__(self, mode: str, draft_id: int, rank: int):
        super().__init__(discord.ui.Button(label=t(f"draft_btn_{mode}"), emoji="🤝" if mode == "community" else "⛏️",
                                           style=discord.ButtonStyle.secondary,
                                           custom_id=f"b401:draft:suggest:{mode}:{draft_id}:{rank}"))
        self.mode, self.draft_id, self.rank = mode, draft_id, rank

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["mode"], int(match["did"]), int(match["rank"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").suggest(interaction, self.draft_id, self.rank, self.mode)


class QodaButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"b401:qoda:(?P<act>keep|pass):(?P<side>[ab]):(?P<did>\d+)"):
    def __init__(self, act: str, side: str, draft_id: int, tag: str = ""):
        label = t("draft_btn_keep" if act == "keep" else "draft_btn_pass", tag=tag or side.upper())
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.success if act == "keep"
                                           else discord.ButtonStyle.secondary,
                                           custom_id=f"b401:qoda:{act}:{side}:{draft_id}"))
        self.act, self.side, self.draft_id = act, side, draft_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], match["side"], int(match["did"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").qoda_answer(interaction, self.draft_id, self.side, self.act)


class AmendButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:amend:(?P<act>ok|x):(?P<id>\d+)"):
    """Änderung während der Wahl (To-do 31): Zustimmung der betroffenen Allianzen bzw. Abbruch durch Admins."""

    def __init__(self, act: str, amend_id: int):
        super().__init__(discord.ui.Button(label=t("draft_btn_agree" if act == "ok" else "draft_btn_amend_cancel"),
                                           emoji="✅" if act == "ok" else "🛑",
                                           style=discord.ButtonStyle.success if act == "ok"
                                           else discord.ButtonStyle.secondary,
                                           custom_id=f"b401:amend:{act}:{amend_id}"))
        self.act, self.amend_id = act, amend_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["id"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("DraftCog")
        await (cog.amend_agree(interaction, self.amend_id) if self.act == "ok"
               else cog.amend_cancel(interaction, self.amend_id))


class MergeChoiceButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:merge:(?P<pick>a|b):(?P<id>\d+)"):
    """24-h-Auswahlkarte bei Fusion zweier bereits gewählter Allianzen (A's vs. B's Gebiete)."""

    def __init__(self, pick: str, choice_id: int, tag: str = ""):
        label = t("draft_merge_btn_keep", tag=tag)[:80] if tag else ("Keep A" if pick == "a" else "Keep B")
        super().__init__(discord.ui.Button(
            label=label, emoji="🗺️",
            style=discord.ButtonStyle.primary if pick == "a" else discord.ButtonStyle.secondary,
            custom_id=f"b401:merge:{pick}:{choice_id}",
        ))
        self.pick, self.choice_id = pick, choice_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["pick"], int(match["id"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("DraftCog")
        await cog.merge_choice_click(interaction, self.choice_id, self.pick)


class SubmitModal(discord.ui.Modal):
    def __init__(self, cog: "DraftCog", draft_id: int, rank: int, tag: str, count: int, lang: str = "en"):
        super().__init__(title=tl(lang, "draft_modal_title", tag=tag)[:45], timeout=900)
        self.cog, self.draft_id, self.rank = cog, draft_id, rank
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=2000, required=True,
                                         placeholder=tl(lang, "draft_modal_placeholder"))
        self.add_item(discord.ui.Label(text=tl(lang, "draft_modal_label", count=count), description=tl(lang, "draft_modal_hint"),
                                       component=self.text))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.check_submission(interaction, self.draft_id, self.rank, self.text.value)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Abgabe fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class ConfirmView(SafeView):
    def __init__(self, cog: "DraftCog", user_id: int, draft_id: int, rank: int, picks: List[str],
                 isolates: List[str] = (), short: bool = False, fewer: Optional[Tuple[int, int]] = None):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.draft_id, self.rank, self.picks = cog, user_id, draft_id, rank, picks
        self.isolates, self.short, self.asked = list(isolates), short, 0
        self.fewer = fewer                     # (gewählt, Zahl) bei weniger Gebieten (Paket 8.1)
        # Rückfragen der Reihe nach: weniger Gebiete „Bist du sicher?“ -> „Wirklich?“, Fehlbestand ebenso (To-do 34)
        self.steps: List[Tuple[str, dict, str]] = []
        if fewer:
            self.steps.append(("draft_fewer_sure", {"n": fewer[0], "count": fewer[1]}, "Yes, I'm sure"))
        if short:
            self.steps.append(("draft_short_sure", {}, "Yes, I'm sure"))
        if self.steps:
            self.steps.append(("draft_fewer_really" if not short else "draft_short_really", {}, "Yes, really"))
        if self.isolates or short or fewer:    # isoliert ein T1 / Fehlbestand / weniger Gebiete: bewusst bestätigen
            self.confirm.label, self.confirm.style = "Confirm anyway", discord.ButtonStyle.danger

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Confirm", emoji="✅", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.asked < len(self.steps):
            key, kw, label = self.steps[self.asked]
            self.asked += 1
            button.label = label
            await interaction.response.edit_message(content=tu(interaction, key, **kw), view=self)
            return
        await interaction.response.edit_message(content=None, view=None)
        self.stop()
        await self.cog.confirm(interaction, self.draft_id, self.rank, self.picks, self.isolates, short_ok=self.short)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content=tu(interaction, "draft_cancelled_pick"), view=None, embed=None,
                                                attachments=[])
        self.stop()


class StartView(SafeView):
    """Vorschau für /draft start - erst nach "Start" geht es los (Admins bestätigen Rangliste und Qoda A/B).
    Liegt der Start vor dem Termin aus Regel 1.3.4 oder besteht ein Kürzel-Konflikt (Y7b, Review R16 M5 Opus), heißt
    der Knopf "Start anyway" (rot). Beim Kürzel-Konflikt startet erst der zweite Klick ("Yes, start anyway")."""

    def __init__(self, cog: "DraftCog", user_id: int, plan: dict):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.plan = cog, user_id, plan
        self.confirmed = not plan.get("conflicts")          # A7 [N]: Kürzel-Konflikt -> zweiter Klick nötig
        if plan["early"] or plan.get("conflicts"):
            self.go.label, self.go.style = "Start anyway", discord.ButtonStyle.danger

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Start", emoji="🗺️", style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.confirmed:                              # A7 [N]: erst nachfragen, dann starten
            self.confirmed = True
            button.label = "Yes, start anyway"
            await interaction.response.edit_message(view=self)
            await interaction.followup.send(t("draft_dup_confirm"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.begin(interaction, self.plan)

    @discord.ui.button(label="Change Qoda", emoji="👑", style=discord.ButtonStyle.secondary)
    async def qoda(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(QodaModal(self))


class UncheckedButton(discord.ui.DynamicItem[discord.ui.Button],
                      template=r"b401:card:unchecked:(?P<act>start|wait):(?P<cid>\d+)"):
    """3.4/R15: stfc.pro beim geplanten Start bis 18:00 UTC nicht erreichbar - Admins: ungeprüft starten oder warten."""

    def __init__(self, act: str, card_id: int):
        label = "rank_btn_unchecked_start" if act == "start" else "rank_btn_unchecked_wait"
        super().__init__(discord.ui.Button(label=t(label), style=discord.ButtonStyle.danger if act == "start"
                                           else discord.ButtonStyle.secondary,
                                           custom_id=f"b401:card:unchecked:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").unchecked_click(interaction, self.card_id, self.act)


class HeldGoneButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:card:heldgone:(?P<act>dissolve|keep):(?P<cid>\d+)"):
    """R18-12 [N]: beim Start gehaltene Allianz auch auf der eigenen Seite weg - „Dissolve [TAG]“ / „Keep [TAG]“."""

    def __init__(self, act: str, card_id: int, tag: str = "?"):
        label = t("draft_held_btn_dissolve" if act == "dissolve" else "draft_held_btn_keep", tag=tag)
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.danger if act == "dissolve"
                                           else discord.ButtonStyle.success,
                                           custom_id=f"b401:card:heldgone:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").held_gone_click(interaction, self.card_id, self.act)


class ShrinkButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"b401:card:shrink:(?P<act>merge|keep):(?P<cid>\d+):(?P<i>\d+)"):
    """R18-10 [N]: Allianz um mehr als 30 % geschrumpft, keine Fusion erkannt - „Merged into [X]“ / „No merge“."""

    def __init__(self, act: str, card_id: int, index: int, tag: str = "?"):
        label = t("draft_shrink_btn_merge" if act == "merge" else "draft_shrink_btn_keep", tag=tag)
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.danger if act == "merge"
                                           else discord.ButtonStyle.secondary,
                                           custom_id=f"b401:card:shrink:{act}:{card_id}:{index}"))
        self.act, self.card_id, self.index = act, card_id, index

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]), int(match["i"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").shrink_click(interaction, self.card_id, self.act, self.index)


class StartMissingButton(discord.ui.DynamicItem[discord.ui.Button],
                         template=r"b401:card:startmiss:(?P<act>drop|keep|dropall):(?P<cid>\d+):(?P<i>\d+)"):
    """R18-9 [N]: beim Start fehlt eine Allianz (eigene Seite zweimal leer bzw. 404) - Admins bestätigen den Wegfall
    oder lassen sie im Ranking."""

    def __init__(self, act: str, card_id: int, index: int, tag: str = "?"):
        label = t({"drop": "rank_btn_start_drop", "keep": "rank_btn_start_keep",
                   "dropall": "rank_btn_start_dropall"}[act], tag=tag)
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.success if act == "keep"
                                           else discord.ButtonStyle.danger,
                                           custom_id=f"b401:card:startmiss:{act}:{card_id}:{index}"))
        self.act, self.card_id, self.index = act, card_id, index

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]), int(match["i"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").start_missing_click(interaction, self.card_id, self.act,
                                                                         self.index)


class MergeNewButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:card:mergenew:(?P<act>z|drop):(?P<cid>\d+)"):
    """F12 [N]: Fusion X + Y -> neue Allianz Z vor dem Start - Z bekommt den höheren Platz oder beide fallen weg."""

    def __init__(self, act: str, card_id: int, target: str = "Z"):
        label = t("rank_btn_merge_new_z", target=target) if act == "z" else t("rank_btn_merge_new_drop")
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.primary if act == "z"
                                           else discord.ButtonStyle.danger,
                                           custom_id=f"b401:card:mergenew:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").merge_new_click(interaction, self.card_id, self.act)


@reminders.register("qoda_card")
async def _qoda_card_reminder(bot, rem: dict, step: int):
    """W9/X3 [A]: Erinnerung an die wartende Karte „Change Qoda“ (240/420 Min) - nur solange der Neustart wartet."""
    cog, guild = bot.get_cog("DraftCog"), bot.get_guild(rem["guild_id"])
    ranking = await db.get_ranking(int(rem.get("ref") or 0))
    until = ranking.get("qoda_wait_until") if ranking else None
    if cog is None or guild is None or not until or until <= time.time():
        return
    await cog._admin(guild, t("draft_log_qoda_card_reminder", season=ranking["season"], until=f"<t:{int(until)}:F>"),
                     ping=True)


@reminders.register("qoda_answer")
async def _qoda_answer_reminder(bot, rem: dict, step: int):
    """4.2 U6.1 [A]: Qoda-Erinnerung nach 480 bzw. 840 Min (Erinnerungshelfer 5.4)."""
    cog, guild = bot.get_cog("DraftCog"), bot.get_guild(rem["guild_id"])
    draft = await db.get_draft(rem["draft_id"]) if rem.get("draft_id") else None
    if cog is None or guild is None or draft is None or draft["status"] != "qoda":
        return
    await cog.remind_qoda_open(guild, draft)


class QodaUndoButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:card:qundo:(?P<act>undo|extend):(?P<cid>\d+)"):
    """4.2 V7/W1: „Undo timeout pass ([TAG])“ während des Rücknahme-Fensters; R22: „Extend 8 h“, wenn eine
    Qoda-Allianz niemanden hat, der antworten kann."""

    def __init__(self, act: str, card_id: int, tag: str = "?"):
        label = t("draft_qundo_btn", tag=tag) if act == "undo" else t("draft_qnocontact_btn")
        super().__init__(discord.ui.Button(label=label[:80], style=discord.ButtonStyle.primary,
                                           custom_id=f"b401:card:qundo:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").qoda_undo_click(interaction, self.card_id, self.act)


class QodaLostButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:card:qlost:(?P<act>repick|senate24|senate48|restart|note):(?P<cid>\d+)"):
    """4.2 [N, R17/R18.2, T8]: Qoda-Halter fällt im Draft weg - Regeln sind angewendet; Admins: B wählt neu (nur wenn
    B's neuer Satz ungültig ist), Senat fragen (Neustart-Abstimmung 24/48 h), Neustart oder „Make a note“."""
    LABELS = {"repick": ("draft_qlost_btn_repick", discord.ButtonStyle.primary),
              "senate24": ("draft_qlost_btn_senate24", discord.ButtonStyle.secondary),
              "senate48": ("draft_qlost_btn_senate48", discord.ButtonStyle.secondary),
              "restart": ("draft_qlost_btn_restart", discord.ButtonStyle.danger),
              "note": ("draft_qlost_btn_note", discord.ButtonStyle.success)}

    def __init__(self, act: str, card_id: int, tag: str = "B"):
        key, style = self.LABELS[act]
        super().__init__(discord.ui.Button(label=t(key, tag=tag)[:80], style=style,
                                           custom_id=f"b401:card:qlost:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").qoda_lost_click(interaction, self.card_id, self.act)


class TagConflictButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:card:dup:start:(?P<cid>\d+)"):
    """Y7b [N]: doppeltes Kürzel vor dem Start - Admins starten trotzdem (die Umbenennung bleibt offen)."""

    def __init__(self, card_id: int):
        super().__init__(discord.ui.Button(label=t("rank_btn_dup_start"), style=discord.ButtonStyle.danger,
                                           custom_id=f"b401:card:dup:start:{card_id}"))
        self.card_id = card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").tag_conflict_click(interaction, self.card_id)


class LateStartButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:card:late:start:(?P<cid>\d+)"):
    """Review R13 M1 [A-auto, Z45]: Start erst nach dem Season-Start fällig - nur nach Admin-Klick."""

    def __init__(self, card_id: int):
        super().__init__(discord.ui.Button(label=t("rank_btn_late_start"), style=discord.ButtonStyle.danger,
                                           custom_id=f"b401:card:late:start:{card_id}"))
        self.card_id = card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").late_click(interaction, self.card_id)


class EarlyRankingView(SafeView):
    """/draft ranking vor dem Ranking-Termin (Review R9 M7): erst nach Bestätigung, Admin-Log."""

    def __init__(self, cog: "DraftCog", user_id: int, ranking_id: int):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.ranking_id = cog, user_id, ranking_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Take the ranking now", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(view=None)
        row = await db.get_ranking(self.ranking_id)
        if row is None or row["status"] not in ("planned", "frozen"):
            await interaction.followup.send(t("card_closed"), ephemeral=True)
            return
        await self.cog.freeze_now(interaction, row, early=row["status"] == "planned")

    @discord.ui.button(label="Keep the date", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="👍", view=None)


class LateStartConfirmView(SafeView):
    """F10 [N]: /draft start nach dem Season-Start - doppelte Rückfrage, dann plant der Bot den Start mit dem
    eingefrorenen Datensatz der Season; gestartet wird über die Admin-Karte „Start now (late)“."""

    def __init__(self, cog: "DraftCog", user_id: int, ranking_id: int, step: int = 1):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.ranking_id, self.step = cog, user_id, ranking_id, step
        if step == 2:
            self.go.label = "Yes, prepare the late start"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Use the frozen ranking", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        if self.step == 1:
            await interaction.response.edit_message(content=t("rank_late_confirm2"),
                                                    view=LateStartConfirmView(self.cog, self.user_id, self.ranking_id, 2))
            return
        await interaction.response.edit_message(view=None)
        await self.cog.plan_late_start(interaction, self.ranking_id)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="👍", view=None)


class ForceRankingView(SafeView):
    """Notausgang `/draft ranking force` [N]: doppelte Rückfrage, dann neu einfrieren (gilt erst für einen Neustart)."""

    def __init__(self, cog: "DraftCog", user_id: int, ranking_id: int, step: int = 1):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.ranking_id, self.step = cog, user_id, ranking_id, step
        if step == 2:
            self.go.label = "Yes, freeze again now"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Freeze again (emergency)", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        if self.step == 1:
            await interaction.response.edit_message(content=t("rank_force_confirm2"),
                                                    view=ForceRankingView(self.cog, self.user_id, self.ranking_id, 2))
            return
        await interaction.response.edit_message(view=None)
        await self.cog.force_refreeze(interaction, self.ranking_id)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="👍", view=None)


class ResumeConfirmView(SafeView):
    """/draft resume bei offenen Karten-Gründen (help, unknown_check ...): erst nach Rückfrage, dann alle Gründe weg."""

    def __init__(self, cog: "DraftCog", draft_id: int, user_id: int, reasons: Optional[List[str]] = None):
        super().__init__(timeout=900)
        self.cog, self.draft_id, self.user_id = cog, draft_id, user_id
        self.reasons = reasons                        # Review R10 M8: nur die angezeigten Gründe entfernen

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Resume anyway", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await self.cog.resume_all(interaction, self.draft_id, self.reasons)

    @discord.ui.button(label="Keep paused", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="👍", view=None)


class QodaKeepView(SafeView):
    """Review R10 H3 / R11 M3 [A-auto, Z26]: /draft resume in der Qoda-Phase ohne Pause - offene Antworten gelten erst
    nach Rückfrage als „pass“ (wie nach Fristablauf, U6.1 [N]; Notausstieg bis zur Qoda-Frist 4.2), mit Admin-Log.
    Review R12 M1 [A-auto, Z39]: erst eine volle Zugzeit nach der Frage (Pausen zählen nicht, qoda_force_at)."""

    def __init__(self, cog: "DraftCog", draft_id: int, user_id: int):
        super().__init__(timeout=900)
        self.cog, self.draft_id, self.user_id = cog, draft_id, user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Treat open answers as pass", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await self.cog.qoda_force_pass(interaction, self.draft_id)

    @discord.ui.button(label="Wait for the answers", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="👍", view=None)


class QodaModal(discord.ui.Modal, title="Change Qoda"):
    """Notventil statt der früheren Optionen qoda_a/qoda_b/no_qoda: beide Felder leer = keine Qoda-Phase."""

    def __init__(self, view: StartView):
        super().__init__(timeout=900)
        self.view = view
        self.a = discord.ui.TextInput(label="Alliance A (tag)", required=False, max_length=8,
                                      default=view.plan["a"] or "")
        self.b = discord.ui.TextInput(label="Alliance B (tag)", required=False, max_length=8,
                                      default=view.plan["b"] or "")
        self.add_item(self.a)
        self.add_item(self.b)

    async def on_submit(self, interaction: discord.Interaction):
        tags = [tag for _rank, tag, _count in self.view.plan["slots"]]
        by_fold = {tag.casefold(): tag for tag in tags}     # Review R14 N2: Schreibweise egal, gespeichertes Kürzel
        a, b = (by_fold.get(x.value.strip("[] ").casefold(), x.value.strip("[] ").upper()) or None
                for x in (self.a, self.b))
        if b and not a:                                     # Review R10 M3: ein einzelner Halter steht immer in A
            a, b = b, None
        top = self.view.plan.get("qoda_top")            # Review R9 N2: wie die Qoda-Karte nur die Top N (3.1.1)
        bad = [x for x in (a, b) if x and x not in tags]
        far = [x for x in (a, b) if x and top and x in tags and x not in tags[:top]]
        if bad or far or (a and a == b):
            await interaction.response.send_message(
                t("draft_qoda_bad", tag=bad[0]) if bad else
                t("rank_qoda_not_top", tag=far[0], top=top) if far else t("draft_qoda_same"), ephemeral=True)
            return
        self.view.plan.update(a=a, b=b, qoda_hand=True, qoda_by=interaction.user.id)
        await interaction.response.edit_message(content=self.view.cog.preview_messages(self.view.plan)[-1],
                                                view=self.view)     # Y14: die Knöpfe hängen an der letzten Nachricht


class PlanView(SafeView):
    """Vorschau für /draft start (2.3): Season-Start, Ranking- und Draft-Termin; erst „Plan“ legt alles an.
    Der Season-Name ist änderbar, solange es für die Season noch keinen Ranking-Datensatz gibt (W5)."""

    def __init__(self, cog: "DraftCog", user_id: int, plan: dict):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.plan = cog, user_id, plan
        self.go.label = t("rank_btn_keep" if plan.get("moved") else "rank_btn_plan")
        self.name.label = t("rank_btn_name")
        self.new.label = t("rank_btn_new")
        if plan.get("ranking_id"):
            self.remove_item(self.name)
        if not plan.get("moved"):
            self.remove_item(self.new)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Plan", emoji="🗓️", style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        if self.plan.get("moved"):
            await self.cog.plan_moved(interaction, self.plan, new=False)
        else:
            await self.cog.schedule_season(interaction, self.plan)

    @discord.ui.button(label="New ranking", emoji="📊", style=discord.ButtonStyle.primary)
    async def new(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.plan_moved(interaction, self.plan, new=True)

    @discord.ui.button(label="Season name", emoji="✏️", style=discord.ButtonStyle.secondary)
    async def name(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SeasonNameModal(self))


class SeasonNameModal(discord.ui.Modal, title="Season name"):
    def __init__(self, view: PlanView):
        super().__init__(timeout=900)
        self.view = view
        self.season = discord.ui.TextInput(label="Season", max_length=20, default=str(view.plan["season"])[:20])   # Review R9 N7
        self.add_item(self.season)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.season.value.strip()
        if not name:
            await interaction.response.defer()
            return
        if await db.season_ranking(interaction.guild_id, name) is not None:
            await interaction.response.send_message(t("rank_name_taken", season=name), ephemeral=True)
            return
        self.view.plan["season"] = name
        await interaction.response.edit_message(content=self.view.cog.plan_text(self.view.plan), view=self.view)


class SheetFallbackView(SafeView):
    """Sheet-Ranking nur nach ausdrücklicher Bestätigung übernehmen (2.3): Rückfall bei stfc.pro-Ausfall, oder - wenn
    allow_new - neben „New ranking now“ (R8/F1: Ranking des alten Bots vom Ranking-Tag)."""

    def __init__(self, cog: "DraftCog", user_id: int, ranking_id: int, ranking: List[tuple],
                 plan: Optional[dict] = None, allow_new: bool = False):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.ranking_id, self.ranking, self.plan = cog, user_id, ranking_id, ranking, plan
        self.go.label = t("rank_btn_sheet")
        self.new.label = t("rank_btn_new_now")
        if allow_new:
            self.go.style = discord.ButtonStyle.success
        else:
            self.remove_item(self.new)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Use sheet ranking", emoji="📄", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.freeze_from_sheet(interaction, self.ranking_id, self.ranking, self.plan)

    @discord.ui.button(label="New ranking now", emoji="📊", style=discord.ButtonStyle.secondary)
    async def new(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.new_ranking_now(interaction, self.ranking_id, self.plan)


class CorrectView(SafeView):
    """Vorschau für /draft correct - erst nach "Apply correction" wird die Korrektur übernommen."""

    def __init__(self, cog: "DraftCog", user_id: int, draft_id: int, new: Dict[str, List[str]]):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.draft_id, self.new = cog, user_id, draft_id, new

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Apply correction", emoji="✏️", style=discord.ButtonStyle.primary)
    async def apply(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.apply_correction(interaction, self.draft_id, self.new)


RESTART_VOTE_DEFAULT_DURATION = 86400   # 24 h vorausgefüllt (im Modal änderbar)


class RestartVoteModal(discord.ui.Modal):
    """Vorausgefülltes Formular für 'Ask the Senate' (max. 5 Discord-Komponenten: Options entfallen, weil Yes/No fest)."""

    def __init__(self, cog: "DraftCog", draft_id: int, new: Dict[str, List[str]], isolates: List[str],
                 qoda_drops: Dict[str, str], season: str = "", diff: List[str] = ()):
        from bot401.cogs.votes import DURATIONS, duration_text
        super().__init__(title=t("draft_restart_modal_title")[:45], timeout=1800)
        self.cog, self.draft_id, self.new, self.isolates = cog, draft_id, new, list(isolates)
        reason_key = "draft_restart_reason_all" if "all" in qoda_drops.values() else "draft_restart_reason_qoda"
        default_title = t("draft_restart_default_title", season=season or "?")[:100]
        default_text = t("draft_restart_default_text", season=season or "?",
                         changes="\n".join(f"- {c}" for c in diff) or "–")[:3000]
        self.vote_title = discord.ui.TextInput(max_length=100, default=default_title)
        self.vote_text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=3000, default=default_text)
        self.reason = discord.ui.TextInput(max_length=200, default=t(reason_key)[:200])
        self.duration = discord.ui.Select(options=[
            discord.SelectOption(label=duration_text(d), value=str(d), default=d == RESTART_VOTE_DEFAULT_DURATION)
            for d in DURATIONS])
        self.mode_quorum = discord.ui.Select(options=[
            discord.SelectOption(label=t("draft_restart_opt_secret_q")[:100], value="secret:1", default=True),
            discord.SelectOption(label=t("draft_restart_opt_secret_noq")[:100], value="secret:0"),
            discord.SelectOption(label=t("draft_restart_opt_open_q")[:100], value="open:1"),
            discord.SelectOption(label=t("draft_restart_opt_open_noq")[:100], value="open:0"),
        ])
        self.add_item(discord.ui.Label(text=t("vote_f_title")[:45], component=self.vote_title))
        self.add_item(discord.ui.Label(text=t("vote_f_text")[:45], component=self.vote_text))
        self.add_item(discord.ui.Label(text=t("draft_restart_f_reason")[:45],
                                       description=t("draft_restart_f_reason_desc")[:100], component=self.reason))
        self.add_item(discord.ui.Label(text=t("vote_f_duration")[:45],
                                       description=t("vote_f_duration_desc")[:100], component=self.duration))
        self.add_item(discord.ui.Label(text=t("draft_restart_f_mode")[:45],
                                       description=t("draft_restart_f_mode_desc")[:100], component=self.mode_quorum))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        duration = int(self.duration.values[0]) if self.duration.values else RESTART_VOTE_DEFAULT_DURATION
        raw_mode = self.mode_quorum.values[0] if self.mode_quorum.values else "secret:1"
        mode, q_flag = raw_mode.split(":", 1) if ":" in raw_mode else ("secret", "1")
        await self.cog.ask_senate_restart(
            interaction, self.draft_id, self.new, self.isolates,
            " ".join(self.vote_title.value.split()), self.vote_text.value.strip(),
            " ".join(self.reason.value.split()), duration, q_flag == "1", mode=mode,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Senats-Neustart-Formular fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class SkipQodaConfirm(SafeView):
    """4.2 W13/X1: Rückfrage, bevor ein Qoda-Halter übersprungen wird (ganze Allianz + Anspruch)."""

    def __init__(self, cog: "DraftCog", user_id: int, draft_id: int, rank: int):
        super().__init__(timeout=300)
        self.cog, self.user_id, self.draft_id, self.rank = cog, user_id, draft_id, rank
        self.go.label = t("draft_skip_qoda_btn")[:80]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(view=None)
        await self.cog.do_skip(interaction, self.rank)


class AmendView(SafeView):
    """Vorschau für /draft amend - bei Qoda-Abgabe zwei Wege: 'Post anyway' oder 'Ask the Senate'."""

    def __init__(self, cog: "DraftCog", user_id: int, draft_id: int, new: Dict[str, List[str]],
                 isolates: List[str] = (), qoda_drops: Optional[Dict[str, str]] = None,
                 season: str = "", diff: List[str] = ()):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.draft_id, self.new = cog, user_id, draft_id, new
        self.isolates = list(isolates)
        self.qoda_drops = dict(qoda_drops or {})
        self.season, self.diff = season, list(diff)
        if self.isolates or self.qoda_drops:
            self.go.label, self.go.style = "Post anyway", discord.ButtonStyle.danger
        if not self.qoda_drops:
            self.remove_item(self.ask_senate)
        else:
            self.ask_senate.label = t("draft_amend_ask_senate")[:80]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Post for agreement", emoji="✏️", style=discord.ButtonStyle.primary)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.post_amend(interaction, self.draft_id, self.new, self.isolates)

    @discord.ui.button(label="Ask the Senate", emoji="🏛️", style=discord.ButtonStyle.primary)
    async def ask_senate(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.send_modal(
            RestartVoteModal(self.cog, self.draft_id, self.new, self.isolates, self.qoda_drops,
                             season=self.season, diff=self.diff))


def amend_check(m: tt.TerritoryMap, entries: Dict[str, List[str]], slots: List[dict],
                season: str, values: Optional[dict] = None) -> Tuple[Dict[str, List[str]], List[str], List[str]]:
    """Wie correction(), aber während der Wahl: nur bestätigte Wahlen dürfen sich ändern; wer noch nicht gewählt
    hat, bekommt über eine Änderung keine Gebiete. Qoda-Abgaben (teilweise oder ganz) sind keine harte Sperre,
    sondern lösen Warnungen / Zwei-Wege-Vorschau aus. -> (neue Gebiete der geänderten Allianzen, Fehler, Hinweise)"""
    new, errors, hints = correction(m, entries, slots, season, allow_qoda_drop=True, values=values)
    for slot in slots:
        if slot["status"] != "done" and set(new.get(slot["tag"], [])) != set(picks_of(slot)):
            errors.append(t("draft_amend_not_picked", tag=slot["tag"]))
    changed = {s["tag"]: new.get(s["tag"], []) for s in slots if set(new.get(s["tag"], [])) != set(picks_of(s))}
    return changed, errors, hints


def prune_ranking_by_id(entries: List[Tuple[str, Optional[int]]], live_by_id: Dict[int, str],
                        live_tags: Iterable[str], bands: Optional[List[List[int]]] = None
                        ) -> Tuple[List[Tuple[int, str, int]], List[str], List[Tuple[str, str]], List[dict]]:
    """ID-basierte Ranking-Prüfung (2b): vergleicht primär über stfc.pro-Allianz-ID (Umbenennungen bleiben erhalten!),
    nur ohne bekannte ID als Fallback über Tag. Aufgelöste Allianzen fallen weg, übrige rücken auf (count_for_rank),
    Rang 18 bleibt frei. -> (slots, dropped_tags, renamed_pairs, initial_ranking_entries)."""
    live_tag_set = set(live_tags)
    kept: List[Tuple[str, Optional[int]]] = []
    dropped: List[str] = []
    renamed: List[Tuple[str, str]] = []
    for tag, stfc_id in entries:
        if stfc_id is not None:
            cur_tag = live_by_id.get(stfc_id)
            if cur_tag is not None:
                if cur_tag != tag:
                    renamed.append((tag, cur_tag))
                kept.append((cur_tag, stfc_id))
            else:
                dropped.append(tag)
        elif tag in live_tag_set:
            kept.append((tag, None))
        else:
            dropped.append(tag)
    slots: List[Tuple[int, str, int]] = []
    initial: List[dict] = []
    for rank, (tag, stfc_id) in enumerate(kept, start=1):
        count = rv.count_for(bands, rank) if bands else tt.count_for_rank(rank)
        if count:
            slots.append((rank, tag, count))
            initial.append({"rank": rank, "tag": tag, "stfc_id": stfc_id})
    return slots, dropped, renamed, initial


undo_window_start = db.undo_window_start           # 4.2 W1 (in db, damit unpause neu rechnen kann)


def next_card_cutoff(after: float) -> float:
    """Nächste 18:00-UTC-Grenze nach `after` (Karte „Start unchecked / Wait“, Z25)."""
    nxt = dt.datetime.fromtimestamp(after, dt.timezone.utc).replace(
        hour=UNCHECKED_CUTOFF_HOUR, minute=0, second=0, microsecond=0)
    if nxt.timestamp() <= after:
        nxt += dt.timedelta(days=1)
    return nxt.timestamp()


def apply_start_merges(entries: List[dict], merges: List[dict]) -> Tuple[List[dict], List[Tuple[str, str]]]:
    """Fusionen vor dem Start auf die Ranking-Einträge anwenden (Review R12 M2: Start und Überwachung rechnen gleich).
    X + Y: Y's Platz entfällt, X bekommt den höheren der beiden Plätze. X + Y -> Z (nur mit MERGE_NEW_AT_START): Z
    bekommt den höchsten Platz der Quellen und merkt sie in `from_ids`, die anderen Plätze entfallen."""
    out, merged = list(entries), []
    for ev in merges:
        if ev["kind"] == "into_new" and not MERGE_NEW_AT_START and ev.get("choice") != "z":   # F12: Admin-Wahl
            log.info("Fusion %s -> [%s] vor dem Start nur gemeldet (Schalter aus)",
                     ", ".join(f"[{s[1]}]" for s in ev["sources"]), ev["target_tag"])
            continue
        if ev["kind"] == "into_new":
            srcs = [e for e in out if e["tag"] in {s[1] for s in ev["sources"]}]
            if len(srcs) < 2 or any(e.get("stfc_id") == ev["target_id"] for e in out):
                continue
            top = min(srcs, key=out.index)
            out[out.index(top)] = {"rank": top["rank"], "tag": ev["target_tag"], "stfc_id": ev["target_id"],
                                   "name": ev["target_tag"], "power": top.get("power", 0), "players": None,
                                   "from_ids": [e.get("stfc_id") for e in srcs]}
            out = [e for e in out if e not in srcs]
            merged += [(e["tag"], ev["target_tag"]) for e in srcs]
            continue
        if ev["kind"] != "into_draft":
            continue
        src = next((e for e in out if e["tag"] == ev["src_tag"]), None)
        dst = next((e for e in out if e["rank"] == ev["dst_rank"]), None)
        if src is None or dst is None:
            continue
        i, j = out.index(src), out.index(dst)
        dst = dict(dst, absorbed_ids=list(dst.get("absorbed_ids") or ()) + [src.get("stfc_id")])   # für V3
        if i < j:                                       # X übernimmt den höheren Platz von Y
            out[i] = dst
            del out[j]
        else:
            del out[i]
            out[out.index(next(e for e in out if e["rank"] == dst["rank"]))] = dst
        merged.append((src["tag"], dst["tag"]))
    return out, merged


def _json_of(text, default):
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def plan_start_merges(ranking: dict, entries: List[dict], merges: List[dict]
                      ) -> Tuple[List[dict], List[Tuple[str, str]], List[dict], dict]:
    """Fusionen vor dem Start mit den Admin-Entscheidungen des Datensatzes (Start, Überwachung und Neustart rechnen
    gleich): U9 [N] „Keep [Y] in the ranking“ - die Fusion X + Y gilt nicht; F12 [N] X + Y -> neue Allianz Z - „z“
    (Z bekommt den höchsten Platz der Quellen) oder „drop“ (die Quellen fallen weg). -> (Einträge danach, Paare
    (alt, neu), X + Y -> Z ohne Entscheidung, {"kept": [(Y, X)], "dropped": [Kürzel], "applied": [Ereignisse]})."""
    keep = {x for x in _json_of(ranking.get("merge_keep"), []) if isinstance(x, int)}
    choice = _json_of(ranking.get("merge_new_choice"), {})
    apply, kept, open_new, drop = [], [], [], set()
    for ev in merges:
        if ev["kind"] == "into_draft" and ev.get("src_id") in keep:
            kept.append((ev["src_tag"], ev["dst_tag"]))
        elif ev["kind"] == "into_new" and not MERGE_NEW_AT_START:
            c = choice.get(str(ev["target_id"]))
            if c == "drop":
                drop |= {src[1] for src in ev["sources"]}
            elif c == "z":
                apply.append(dict(ev, choice="z"))
            else:
                open_new.append(ev)
        else:
            apply.append(ev)
    out, merged = apply_start_merges([e for e in entries if e["tag"] not in drop], apply)
    return out, merged, open_new, {"kept": kept, "dropped": sorted(drop),
                                    "applied": [ev for ev in apply if ev["kind"] == "into_draft"]}


def tag_conflicts(entries: List[dict], found: Dict[str, "stfc.AllianceInfo"],
                  applied: Optional[Dict[int, str]] = None) -> List[dict]:
    """Y7b [N]: Kürzel des Rankings, das auf stfc.pro jetzt eine ANDERE Allianz trägt - unsere hat sich umbenannt, die
    Umbenennung ist noch nicht übernommen (Schalter 2 aus). Pings, Rechte und Wahlen hängen am Kürzel, also könnte die
    falsche Allianz handeln. applied: stfc-ID -> im Bot geltendes Kürzel (bot_tags; None = Schalter an, es gilt das
    stfc.pro-Kürzel). -> [{"tag", "stfc_id", "now_tag", "other_id"}]."""
    by_id = {a.alliance_id: a for a in found.values() if isinstance(getattr(a, "alliance_id", None), int)}
    out = []
    for e in entries:
        sid = e.get("stfc_id")
        if not isinstance(sid, int):
            continue
        mine = by_id.get(sid)
        tag = applied.get(sid, e["tag"]) if applied is not None else (mine.tag if mine else e["tag"])
        oid = getattr(found.get(tag), "alliance_id", None)
        if not isinstance(oid, int) or oid == sid:
            continue
        out.append({"tag": tag, "stfc_id": sid, "now_tag": mine.tag if mine else None, "other_id": oid})
    return out


def merge_card_deadline(now: float) -> float:
    """F12 [N]: Frist der Karte „Z gets the higher place / Drop both“ - 18:00 UTC des Tages, mindestens 6 h (wie das
    Warten auf stfc.pro beim Start, WAIT_MIN_WINDOW)."""
    day = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    return max(day.replace(hour=UNCHECKED_CUTOFF_HOUR, minute=0, second=0, microsecond=0).timestamp(),
               now + WAIT_MIN_WINDOW)


def holder_tags(entries: List[dict], tag_by_id: Dict[int, str], ranking: dict) -> Dict[int, str]:
    """stfc-ID -> Tag für die Qoda-Rollen nach Fusionen vor dem Start (4.3): Z übernimmt die Rollen seiner Quellen
    (`from_ids`); fusionieren die beiden Halter miteinander, trägt die bleibende Allianz beide IDs [N, V3] - dann
    bleibt sie A und B wird die nächste berechtigte (start_qoda_pair, both_in_one). Review R13 M3."""
    out = dict(tag_by_id)
    holders = {x for x in (ranking.get("qoda_a_id"), ranking.get("qoda_b_id")) if x is not None}
    for e in entries:
        own = e.get("stfc_id")
        if own not in out:
            continue
        for old_id in e.get("from_ids") or ():
            out.setdefault(old_id, out[own])
        if own in holders:
            for old_id in e.get("absorbed_ids") or ():
                if old_id in holders and old_id not in out:
                    out[old_id] = out[own]
    return out


def start_qoda_pair(ranking: dict, kept: List[str], tag_by_id: Dict[int, str], qoda_top: int,
                    history: list) -> Tuple[Optional[str], Optional[str]]:
    """Qoda A/B beim Start (2.3, 4.2) aus Hand-Wahl bzw. Vorschlag - von start_plan_from und der Überwachung
    (check_frozen) gemeinsam genutzt (Review R12 M2). kept: Tags in Startreihenfolge, tag_by_id: stfc-ID -> Tag."""
    a, b = tag_by_id.get(ranking.get("qoda_a_id")), tag_by_id.get(ranking.get("qoda_b_id"))
    top = kept[:qoda_top]
    remaining = list(dict.fromkeys(x for x in (a, b) if x in top))   # Review R11 M1: beide Halter -> Z nur einmal
    both_in_one = a is not None and a == b
    # Hand-Wahl (Review R9 H1): so viele Halter wie von Hand gesetzt - 0 = keine Qoda-Phase, 1 = ein Halter;
    # ohne Hand-Wahl zwei aus dem Vorschlag
    want = sum(1 for x in (ranking.get("qoda_a_id"), ranking.get("qoda_b_id")) if x is not None) \
        if ranking.get("qoda_hand") else 2
    pair = remaining[:want]                             # vollständige Hand-Wahl: A/B wie eingegeben
    if len(remaining) < want:
        pa, pb = sheets.qoda_proposal(history, kept, qoda_top)
        remaining += [x for x in (pa, pb) if x and x not in remaining]
        # aufgefüllt: A/B nach Rang (5.2.1); gingen beide Halter in Z auf, bleibt Z A und die nächste berechtigte
        # wird B (4.3: Z übernimmt die Rolle von A, B gilt als weggefallen nach 4.2)
        pair = remaining[:want] if both_in_one else sorted(remaining[:want], key=kept.index)
    pair = pair + [None, None]
    return pair[0], pair[1]


def detect_merges(snapshots: Dict[int, dict], live_by_id: Dict[int, stfc.AllianceInfo],
                  live_rosters: Dict[int, Set[int]], threshold: float = MERGE_THRESHOLD,
                  only_ranks: Optional[Set[int]] = None) -> List[dict]:
    """Reine Fusions-Erkennung (60-%-Schwelle):
    - Fall B -> A: fehlende oder auf <= MERGE_SHRINK_MAX Spieler geschrumpfte Draft-Allianz B mit >= threshold
      ihrer Start-Mitglieder in einer anderen Draft-Allianz A.
    - Fall A + B -> C: >= 2 solcher Draft-Allianzen mit jeweils >= threshold ihrer Start-Mitglieder in einer
      neuen (nicht im Draft stehenden) Allianz C."""
    draft_ids = {s["stfc_id"]: r for r, s in snapshots.items() if s.get("stfc_id") is not None}
    shrunk = []
    for rank, s in sorted(snapshots.items()):
        if only_ranks is not None and rank not in only_ranks:
            continue
        sid, members = s.get("stfc_id"), set(s.get("members") or ())
        if sid is None or not members:
            continue
        info = live_by_id.get(sid)
        if info is None or int(getattr(info, "players", 0) or 0) <= MERGE_SHRINK_MAX:
            shrunk.append((rank, s, members))
    events: List[dict] = []
    new_hits: Dict[int, List[Tuple[int, str, float]]] = {}
    for src_rank, src, src_members in shrunk:
        best_draft = None
        for dst_rank, dst in sorted(snapshots.items()):
            if dst_rank == src_rank:
                continue
            dst_id = dst.get("stfc_id")
            dst_members = live_rosters.get(dst_id) if dst_id is not None else None
            if not dst_members:
                continue
            ratio = len(src_members & dst_members) / len(src_members)
            if ratio >= threshold and (best_draft is None or ratio > best_draft[2]):
                best_draft = (dst_rank, dst, ratio)
        if best_draft is not None:
            dst_rank, dst, ratio = best_draft
            dst_info = live_by_id.get(dst["stfc_id"])
            events.append({
                "kind": "into_draft", "src_rank": src_rank, "src_tag": src["tag"],
                "dst_rank": dst_rank, "dst_tag": dst_info.tag if dst_info else dst["tag"], "ratio": ratio,
                "src_id": src.get("stfc_id"), "src_listed": src.get("stfc_id") in live_by_id,     # U9
            })
            continue
        for cand_id, cand_members in live_rosters.items():
            if cand_id in draft_ids or not cand_members:
                continue
            ratio = len(src_members & cand_members) / len(src_members)
            if ratio >= threshold:
                new_hits.setdefault(cand_id, []).append((src_rank, src["tag"], ratio))
    for cand_id, sources in sorted(new_hits.items()):
        if len(sources) >= 2 and cand_id in live_by_id:
            events.append({
                "kind": "into_new", "target_id": cand_id, "target_tag": live_by_id[cand_id].tag,
                "sources": sources,
            })
    return events


def qoda_dropped(m: Optional[tt.TerritoryMap], slots: List[dict], new: Dict[str, List[str]],
                 draft: Optional[dict] = None) -> Dict[str, str]:
    """Prüft für geänderte Qoda-Allianzen, ob sie alle Gebiete ('all') oder mindestens ein Qoda-Pflichtgebiet
    ('qoda': Qoda, Framtid/Duportas, Nujord) abgeben. -> {tag: 'all' | 'qoda'}"""
    if m is None:
        return {}
    by_tag = {s["tag"]: s for s in slots}
    second = {tid for tid, ter in m.territories.items() if ter.name in tt.QODA_A_SECOND}
    nujord = {tid for tid, ter in m.territories.items() if ter.name == tt.QODA_B_FIXED}
    qoda_a_set = {tt.QODA_ID} | second
    qoda_b_set = nujord | second
    active_holders = set(holders(draft)) if draft else set()
    out: Dict[str, str] = {}
    for tag, tids in new.items():
        slot = by_tag.get(tag)
        if slot is None:
            continue
        role = slot.get("qoda")
        if role not in ("A", "B", "solo") and tag not in active_holders:
            continue
        old, cur = set(picks_of(slot)), set(tids)
        if old and not cur:
            out[tag] = "all"
            continue
        watched = qoda_a_set if role == "A" else qoda_b_set if role == "B" else {tt.QODA_ID} if role == "solo" \
            else (qoda_a_set | qoda_b_set)
        if (old - cur) & watched:
            out[tag] = "qoda"
    return out


def amend_isolates(m: tt.TerritoryMap, slots: List[dict], new: Dict[str, List[str]]) -> List[str]:
    """Freie T1, die erst durch diese Änderung keinen freien Nachbarn mehr haben - wie lonely_t1 bei einer Wahl:
    spätere Allianzen bekommen dort nur noch 1 Gebiet. Nur, solange noch jemand wählt."""
    if not any(s["status"] in ("active", "waiting") for s in slots):
        return []
    amended = [dict(s, picks=json.dumps(new[s["tag"]])) if s["tag"] in new else s for s in slots]

    def lonely(free: Set[str]) -> Set[str]:
        return {x for x in free if m.territories[x].tier == 1 and not (m.territories[x].neighbors & free)}

    return sorted(lonely(m.selectable - taken_by(amended)) - lonely(m.selectable - taken_by(slots)))


@app_commands.guild_only()
@app_commands.default_permissions(manage_roles=True)
class DraftCog(RankingMixin, HelpMixin, AllianceMixin, commands.GroupCog, group_name="draft", group_description="Territory selection (admins)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.map: Optional[tt.TerritoryMap] = tt.load_cache()
        self.lock = asyncio.Lock()
        self.start_lock = asyncio.Lock()              # /draft start: Prüfen und Anlegen ohne zweiten Start dazwischen
        self.search = asyncio.Semaphore(2)            # Vorschläge rechnen höchstens zwei gleichzeitig
        self._fill_before: dict = {}                  # can_fill vor dem aktuellen Zug (To-do 34)
        self._bg: set = set()                          # 2.7: laufende Neuberechnungen (Hintergrund)
        self._bg_checks: dict = {}                     # 2.6 T5: Hintergrundprüfung je Prüfkarte
        self.launching: set = set()                   # Drafts, deren Start gerade in diesem Prozess läuft
        self._stalled: Dict[int, tuple] = {}          # Review R15 H1/M1: Draft -> (Zustand, zuerst gesehen)
        self._turn_opened: Dict[Tuple[int, int], float] = {}   # R15 H1: (Draft, Rang) -> in diesem Prozess geöffnet
        self._restart_tasks: set = set()              # Hintergrund-Tasks für Senats-Neustarts (2d)
        self._restart_vote_ids: set = set()           # Dedup laufender Neustart-Tasks je vote_id (2d)
        self._health_at: Dict[int, float] = {}        # letzter Auflösungs-/Fusions-Check je Guild (b2)
        self._retired: Set[int] = set()               # Übergang vom alten Ranking-Ablauf erledigt (W6)
        self._offering: Dict[int, float] = {}         # Ranking-ID -> Ende eines offenen Sheet-Angebots (R9 M2)
        self.rule_hours: Optional[int] = None          # Regel 4.3 (2.2), aus RulesCog
        self._rules_at: Dict[int, float] = {}         # letzter Abgleich der Regelwerte je Guild
        super().__init__()

    async def cog_load(self):
        self.bot.add_dynamic_items(SubmitButton, SuggestButton, QodaButton, AmendButton, MergeChoiceButton,
                                   RankQodaButton, RankCacheButton, UncheckedButton,
                                   LateStartButton, MergeNewButton, RankKeepButton, TagConflictButton,
                                   QodaLostButton, QodaUndoButton, HelpButton, HelpCardButton, CheckCardButton,
                                   RankProposalButton, NoContactButton, StartMissingButton,
                                   ShrinkButton, HeldGoneButton)
        stfc.SERVER_HOOK = self.save_server_page          # X12: Serverseite mit Abrufzeit speichern
        self.deadlines.start()
        if self.map is None:
            self.map = tt.load_cache()
            if self.map is not None:
                asyncio.create_task(self._layouts(self.map))

    async def cog_unload(self):
        self.deadlines.cancel()
        if stfc.SERVER_HOOK == self.save_server_page:
            stfc.SERVER_HOOK = None
        for task in list(self._restart_tasks):
            task.cancel()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return False
        return True

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    def hours(self) -> int:
        """Stunden je Zug aus Regel 4.3 (für die Season gültiger Wert, 2.2/2.4) - das Sheet-Feld entfällt."""
        return self.rule_hours or rv.DEFAULTS["hours"]

    async def draft_values(self, draft: Optional[dict]) -> dict:
        """Regelwerte, die für diesen Draft gelten: die beim Ranking eingefrorenen (2.3, ggf. per Apply now
        aktualisiert); fehlt ein Wert (Draft ohne Ranking-Datensatz), der für die Season gültige Wert der Regeln,
        sonst der Standard. Bänder 2.3 bestimmen die Gebietszahl, min_tier die Stufe aus Regel 4.2 (Paket 2.5)."""
        values: dict = {}
        if draft and draft.get("frozen_values"):          # Review R11 M3: ab dem Start fest im Draft
            try:
                values = dict(json.loads(draft["frozen_values"]))
            except (TypeError, ValueError):
                values = {}
        elif draft and draft.get("ranking_id"):
            ranking = await db.get_ranking(draft["ranking_id"])
            try:
                values = dict(json.loads(ranking["rule_values"] or "{}")) if ranking else {}
            except (TypeError, ValueError):
                values = {}
        rc = self.bot.get_cog("RulesCog") if self.bot is not None else None
        season_start = None                               # Review R12 N6 (Sonnet): Lücken aus der Season des Drafts
        if draft and draft.get("ranking_id") and any(values.get(n) in (None, [], "") for n in ("bands", "min_tier", "hours")):
            ranking = await db.get_ranking(draft["ranking_id"])
            season_start = ranking and ranking.get("season_start")
        for name in ("bands", "min_tier", "hours"):
            if values.get(name) in (None, [], ""):
                value = None
                if rc is not None and draft:
                    try:
                        value = (await rc.season_values(draft["guild_id"], season_start))[0][name] if season_start \
                            else await rc.value(draft["guild_id"], name)
                    except Exception:  # noqa: BLE001 - Standard
                        log.exception("Regelwert %s nicht gelesen", name)
                values[name] = value if value not in (None, [], "") else rv.DEFAULTS[name]
        return values

    async def refresh_rule_values(self, guild: discord.Guild):
        rc = self.bot.get_cog("RulesCog")
        if rc is None:
            return
        try:
            self.rule_hours = int(await rc.value(guild.id, "hours"))
        except Exception:                                   # noqa: BLE001 - alter Wert bleibt
            log.exception("Regelwerte nicht gelesen")

    @commands.Cog.listener()
    async def on_rule_values_changed(self, guild: discord.Guild, ruleset: str):
        if ruleset == "territory":
            await self.refresh_rule_values(guild)
            try:
                await self.sync_frozen_values(guild)
            except Exception:  # noqa: BLE001 - beim nächsten Wechsel erneut
                log.exception("Eingefrorene Regelwerte nicht nachgezogen")

    async def sync_frozen_values(self, guild: discord.Guild):
        """[N, R7.2] / Review R9 M5: eine nach dem Ranking gültig gewordene Änderung (Abstimmung, „Apply now“) zieht
        die eingefrorenen Werte offener Datensätze nach, solange kein Draft der Season begonnen hat. Rangliste und
        Qoda bleiben; Admin-Log mit den Änderungen."""
        for r in await db.open_rankings(guild.id):
            if r["status"] != "frozen" or await db.draft_started_for(guild.id, r["season_start"], STARTED):
                continue
            changes = await self.value_changes(guild.id, r, r["season_start"])
            if not changes:
                continue
            values, sources, _notes = await self.season_values(guild.id, r["season_start"])
            if not await db.update_ranking(r["id"], only_if={"status": "frozen"}, rule_values=json.dumps(values),
                                           value_sources=json.dumps(sources)):
                continue
            if any(n == "bands" for n, _o, _v in changes):
                await self._show_ranking_in_sheet(json.loads(r["entries"] or "[]"), values["bands"])
            await self._admin(guild, t("rank_log_values_synced", season=r["season"], lines="\n".join(
                f"- {rv.KEY_OF[n]} {t(f'rules_value_{n}')}: {rv.fmt(n, old)} → {rv.fmt(n, new)}"
                for n, old, new in changes)))

    async def turn_hours(self, draft: Optional[dict]) -> int:
        """Stunden je Zug für diesen Draft: eingefrorener Wert aus Regel 4.3 (ab dem Start fest, Review R9 H2)."""
        try:
            return int((await self.draft_values(draft))["hours"]) if draft else self.hours()
        except (TypeError, ValueError, KeyError):
            return self.hours()

    async def check_remind(self, guild: discord.Guild, draft_id: int) -> Optional[float]:
        """remind_at(); liegt die Erinnerung nicht vor dem Zugende, einmal je Draft eine Admin-Meldung (2.2)."""
        hours = await self.turn_hours(await db.get_draft(draft_id))
        at = self.remind_at(hours)
        if at is None:
            config = await db.get_config(guild.id)
            if config.get("draft_remind_warned") != str(draft_id):
                await db.set_config(guild.id, {"draft_remind_warned": str(draft_id)})
                await self._admin(guild, t("draft_log_remind_too_late", remind=self.remind_hours(), hours=hours))
        return at

    # ---------- Daten ----------
    async def load_map(self, refresh: bool = False) -> Optional[tt.TerritoryMap]:
        if refresh or self.map is None:
            try:
                async with aiohttp.ClientSession() as session:
                    data = await tt.fetch(session)
                    fresh = tt.from_data(data)
                    try:
                        await tt.fetch_icons(session, fresh)
                    except Exception as exc:  # noqa: BLE001 - ohne Symbole zeichnet das Bild Ersatzpunkte
                        log.warning("Rohstoff-Symbole nicht ladbar: %s", exc)
                await asyncio.to_thread(tt.save_cache, data)
                await self._layouts(fresh)
                self.map = fresh
            except Exception as exc:  # noqa: BLE001 - dann der letzte Stand
                log.warning("territory.lol nicht erreichbar: %s", exc)
                self.map = self.map or tt.load_cache()
        return self.map

    async def _layouts(self, m: tt.TerritoryMap):
        """Namenspositionen: gespeichert oder einmal neu berechnet (einige Sekunden, im Hintergrund-Thread)."""
        try:
            if await asyncio.to_thread(tt.ensure_layouts, m):
                log.info("Namenspositionen der Karte neu berechnet")
        except Exception as exc:  # noqa: BLE001 - ohne Positionen stehen die Namen in der Mitte
            log.warning("Namenspositionen nicht berechenbar: %s", exc)

    def owners(self, slots: List[dict]) -> Dict[str, Tuple[str, int]]:
        return {tid: (s["tag"], pos(s) - 1) for s in slots if s["status"] == "done" for tid in picks_of(s)}

    def link(self, draft: dict, slots: List[dict], extra: Optional[Tuple[str, int, List[str]]] = None) -> str:
        entries = [(s["tag"], pos(s) - 1, picks_of(s) if s["status"] == "done" else []) for s in slots]
        if extra:
            entries = [(tag, color, extra[2] if tag == extra[0] else tids) for tag, color, tids in entries]
        return self.map.encode_link(entries, stfc.HOME_SERVER, draft["start_date"])

    async def image(self, slots: List[dict], highlight=(), title="", extra=None, resources="free") -> discord.File:
        """Kartenbild; Rohstoffe während der Wahl nur auf freien Gebieten, zum Start/Abschluss überall."""
        owners = self.owners(slots)
        if extra:
            owners.update({tid: (extra[0], extra[1]) for tid in extra[2]})
        png = await asyncio.to_thread(self.map.render, owners, highlight, title, resources)
        return discord.File(io.BytesIO(png), filename="map.png")

    async def post(self, guild: discord.Guild, build, image: Optional[discord.File] = None,
                   view: Optional[discord.ui.View] = None, ping=()) -> Optional[discord.Message]:
        """Öffentliche Nachricht im Draft-Kanal (englisch, mit Buttons und Pings) und ein kurzer Hinweis mit Link in
        den Diskussionskanälen. build(lang) -> (Text, Embed oder None)."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "territory")
        if channel is None:
            return None
        content, embed = build("en")
        extra = {"view": view} if view is not None else {}
        if isinstance(image, list):                       # mehrere Bilder (Karte + stfc.pro-Screenshot)
            extra["files"] = image
        elif image is not None:
            extra["file"] = image
        extra |= {"embeds": embed} if isinstance(embed, list) else {"embed": embed}
        msg = await channel.send(content or None, **extra,
                                 allowed_mentions=discord.AllowedMentions(
                                     everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
        await self.notify_discussion(guild, build, msg.jump_url, config)
        return msg

    async def notify_discussion(self, guild: discord.Guild, build, link: str, config: Optional[dict] = None):
        """Hinweis in jedem Diskussionskanal in dessen Sprache: Titel (bzw. Text) + erste Zeile + Link, ohne Pings.
        Ein Fehler dort hält die Wahl nicht auf."""
        config = config if config is not None else await db.get_config(guild.id)
        seen = set()
        for key, lang in DISCUSSION:
            target = _channel(guild, config, key)
            if target is None or target.id in seen:
                continue
            seen.add(target.id)
            try:
                content, embed = build(lang)
                if isinstance(embed, list):
                    embed = embed[0] if embed else None
                if embed is not None:
                    first = (embed.description or "").strip().splitlines()[:1]
                    parts = ([f"**{embed.title}**"] if embed.title else []) + first
                    warn_names = {tl(lang, "draft_short_title"), tl(lang, "draft_isolates_title"),
                                  tl(lang, "draft_correct_warnings")}
                    for f in embed.fields:
                        if f.name in warn_names and f.value:
                            parts.append(f"{f.name}: {f.value}")
                    text = "\n".join(parts)
                else:
                    text = content or ""
                await target.send(tl(lang, "draft_notice", text=_fit(text.strip(), 1700), link=link),
                                  allowed_mentions=NONE_MENTIONS)
            except Exception:  # noqa: BLE001 - der Hinweis ist Beiwerk
                log.exception("Hinweis im Diskussionskanal %s nicht gepostet", key)

    async def say(self, guild: discord.Guild, key: str, notify=(), **kw) -> Optional[discord.Message]:
        """Text aus T im Draft-Kanal, Hinweis in den Diskussionskanälen; notify = gepingte Nutzer-IDs (nur Draft-Kanal)."""
        return await self.post(guild, lambda lang: (tl(lang, key, **kw), None), ping=notify)

    # ---------- wer darf ----------
    async def contact_groups(self, guild: discord.Guild, tag: str) -> Tuple[List[int], List[int], List[int]]:
        """(Territory-Person(en) der Allianz laut Rollenvergabe, Admiral, Vize laut Sheet) - nur aktive Rechte und
        Personen, die noch auf dem Server sind."""
        alliance = (self.sheet.alliances if self.sheet else {}).get(tag)
        if alliance is None:                    # nicht (mehr) im Sheet: alte Vergaben zählen nicht
            stored = await self.merged_contacts(guild.id, tag)            # 4.3 V2: neue Allianz Z, noch nicht verifiziert
            if stored:
                keep = lambda ids: [u for u in dict.fromkeys(ids) if guild.get_member(u)]   # noqa: E731
                return keep(stored.get("territory", [])), keep(stored.get("admiral", [])), keep(stored.get("vice", []))
            return [], [], []
        present = lambda ids: [u for u in dict.fromkeys(ids) if guild.get_member(u)]       # noqa: E731
        territory = [g["user_id"] for g in await db.active_grants(guild.id, tag=tag, role="territory")]
        leads = []
        for uid in (alliance.admiral_id, alliance.deputy_id):
            ok = uid and access.leads(alliance, uid, await db.get_member(guild.id, uid))
            leads.append([uid] if ok else [])
        return present(territory), present(leads[0]), present(leads[1])

    async def merged_contacts(self, guild_id: int, tag: str) -> Optional[dict]:
        """4.3 V2 [A, Runde 6]: bei der Fusion gespeicherte Ansprechpartner (Territory, Admiral, Vize von X und Y) am
        Platz der neuen Allianz - gelten, bis Z verifiziert ist (im Sheet steht) oder der Draft endet."""
        draft = await db.current_draft(guild_id)
        if draft is None or draft["status"] not in ("qoda", "running", "paused"):
            return None
        slot = next((s for s in await db.draft_slots(draft["id"]) if s["tag"] == tag and s.get("contacts")), None)
        return (_json_of(slot["contacts"], {}) or None) if slot else None

    async def contacts(self, guild: discord.Guild, tag: str) -> List[int]:
        """Alle, die für die Allianz handeln dürfen und bei der Erinnerung gepingt werden: Territory, Admiral, Vize."""
        territory, admiral, vice = await self.contact_groups(guild, tag)
        return list(dict.fromkeys(territory + admiral + vice))

    async def first_ping(self, guild: discord.Guild, tag: str) -> List[int]:
        """Zugbeginn (Admins 2026-12-12): nur die Territory-Person; ohne sie nur der Admiral (fehlt auch der, der
        Vize - damit überhaupt jemand Bescheid bekommt). Admiral und Vize kommen erst mit der Erinnerung dazu."""
        territory, admiral, vice = await self.contact_groups(guild, tag)
        return territory or admiral or vice

    async def may_act(self, member: discord.Member, tag: str) -> bool:
        if member.id in await self.contacts(member.guild, tag):
            return True
        return test_server() and is_admin(member, await db.get_config(member.guild.id))

    # ---------- Ranking-Datensatz: /draft ranking, Planung, Termine (2.3) ----------
    @app_commands.command(name="ranking", description="Freeze the ranking of a season from stfc.pro again, now")
    @app_commands.describe(season_start="Season start date - needed when no season is planned, e.g. 2027-01-21",
                           season="Season name (default: the planned season, else last season + 1)",
                           force="Emergency exit: freeze again after the first start - only for a restart "
                                 "(double confirmation, admins are pinged)")
    async def ranking(self, interaction: discord.Interaction, season_start: str = "", season: str = "",
                      force: bool = False):
        """Neu einfrieren (geloggt): ersetzt den Datensatz der Season; ab dem ersten tatsächlichen Start gesperrt -
        außer über den Notausgang force (doppelte Rückfrage, gilt erst für einen Neustart)."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        row, error = await self._season_target(guild, season_start, season, interaction.user.id)
        if row is None:
            await interaction.followup.send(error, ephemeral=True)
            return
        if await db.draft_started_for(guild.id, row["season_start"], STARTED):
            if force and row["status"] == "frozen":
                await interaction.followup.send(t("rank_force_confirm1", season=row["season"]),
                                                view=ForceRankingView(self, interaction.user.id, row["id"]),
                                                ephemeral=True)
                return
            await interaction.followup.send(t("rank_locked", season=row["season"]), ephemeral=True)
            return
        if row["status"] == "planned" and row.get("ranking_at") and row["ranking_at"] > time.time():
            # Review R9 M7: vor dem Termin nur mit Rückfrage - das geplante Ranking (Regel 2.2.2) entfällt dann
            await interaction.followup.send(t("rank_early_confirm", season=row["season"],
                                              days=max(1, int((row["ranking_at"] - time.time()) // 86400)),
                                              when=f"<t:{int(row['ranking_at'])}:F>"),
                                            view=EarlyRankingView(self, interaction.user.id, row["id"]),
                                            ephemeral=True)
            return
        await self.freeze_now(interaction, row)

    async def freeze_now(self, interaction: discord.Interaction, row: dict, early: bool = False):
        guild = interaction.guild
        if await db.draft_started_for(guild.id, row["season_start"], STARTED):
            await interaction.followup.send(t("rank_locked", season=row["season"]), ephemeral=True)
            return
        if early:
            await self._admin(guild, t("rank_log_early", season=row["season"], user=interaction.user.mention,
                                       when=f"<t:{int(row['ranking_at'])}:F>"))
        frozen = await self.freeze_season(guild, row, "manual", by=interaction.user.id)
        if frozen is None:
            started = await db.draft_started_for(guild.id, row["season_start"], STARTED)   # Review R11 L5
            await interaction.followup.send(t("rank_locked", season=row["season"]) if started else t("draft_stfc_down"),
                                            ephemeral=True)
            return
        entries, _r, values = self.frozen(frozen)
        await interaction.followup.send(fit_lines([t("rank_done", season=frozen["season"], n=len(entries))] + [
            f"{e['rank']}. [{e['tag']}] - {rv.count_for(values['bands'], e['rank']) or '–'}" for e in entries]),
            ephemeral=True)

    async def force_refreeze(self, interaction: discord.Interaction, ranking_id: int):
        """Notausgang [N]: nachweislich falsches Ranking nach dem ersten Start neu einfrieren. Der laufende Draft bleibt
        wie er ist; der neue Stand gilt erst für einen Neustart (Senat/Admin) bzw. cancel + start. Lautes Admin-Log."""
        guild = interaction.guild
        row = await db.get_ranking(ranking_id)
        if row is None or row["status"] != "frozen":
            await interaction.followup.send(t("card_closed"), ephemeral=True)
            return
        frozen = await self.freeze_season(guild, row, "forced", by=interaction.user.id, force=True)
        if frozen is None:
            await interaction.followup.send(t("draft_stfc_down"), ephemeral=True)
            return
        await self._admin(guild, t("rank_log_forced", user=interaction.user.mention, season=row["season"]), ping=True)
        entries, _r, values = self.frozen(frozen)
        await interaction.followup.send(fit_lines([t("rank_forced_done", season=frozen["season"], n=len(entries))] + [
            f"{e['rank']}. [{e['tag']}] - {rv.count_for(values['bands'], e['rank']) or '–'}" for e in entries]),
            ephemeral=True)

    async def known_seasons(self, guild_id: int) -> List[str]:
        names = await db.draft_seasons(guild_id)
        names += [r["season"] for r in await db.open_rankings(guild_id)]
        names += [season for season, *_ in await self.qoda_history()]
        return names

    async def _season_target(self, guild: discord.Guild, season_start: str, season: str,
                             by: int) -> Tuple[Optional[dict], str]:
        """/draft ranking: Datensatz der angegebenen bzw. geplanten Season (wird bei Bedarf angelegt)."""
        if not season_start.strip():
            open_rows = await db.open_rankings(guild.id)
            if season.strip():
                open_rows = [r for r in open_rows if r["season"] == season.strip()]
            if not open_rows:
                return None, t("rank_need_start")
            return open_rows[-1], ""
        try:
            dates = rk.plan_dates(parse_day(season_start), self.lead_days())
        except ValueError as exc:
            return None, t("rank_lead_days" if str(exc) == "lead_days" else "draft_bad_date")
        name = season.strip() or await self.season_name_for(guild.id, dates["season_at"])   # Review R9 M3
        row = await db.season_ranking(guild.id, name)
        if row is None:
            row = await db.get_ranking(await db.create_ranking(guild.id, name, dates["season_at"], None, None, by))
        elif rk.when_of(row["season_start"])[:8] != rk.when_of(dates["season_at"])[:8]:
            if row["status"] == "frozen":                 # verschobener Season-Start: über /draft start (W5)
                return None, t("rank_other_start", season=name, start=f"<t:{int(row['season_start'])}:D>")
            await db.update_ranking(row["id"], only_if={"status": "planned"}, season_start=dates["season_at"])
            row = await db.get_ranking(row["id"])
        return row, ""

    async def season_name_for(self, guild_id: int, season_at: float) -> str:
        """Season-Name zu einem Season-Start: ein offener Datensatz, dessen Season-Start weniger als 6 Wochen entfernt
        liegt, ist dieselbe Season (verschoben, W5 - Review R11 M1 [A-auto, Z35]; Seasons liegen ~12 Wochen
        auseinander); sonst die nächste Season nach Drafts, Datensätzen und Sheet."""
        near = sorted((abs(r["season_start"] - season_at), r["id"], r["season"])
                      for r in await db.open_rankings(guild_id) if abs(r["season_start"] - season_at) < SAME_SEASON_WINDOW)
        return (near[0][2] if near else "") or rk.next_season_name(await self.known_seasons(guild_id)) or "?"

    # ---------- /draft start ----------
    @app_commands.command(name="start", description="Plan the territory selection from the season start")
    @app_commands.describe(season_start="Season start date, e.g. 2027-01-21 (20:00 UTC)",
                           season="Season name (default: last season + 1)")
    async def start(self, interaction: discord.Interaction, season_start: str, season: str = ""):
        """2.3: nur der Season-Start. Ranking = −14 Tage (13:00 UTC), Draftstart = −draft_lead_days (12:00 UTC). Liegt
        etwas davon schon zurück, wird es sofort nachgezogen: erst das Ranking (ein vorhandener Datensatz der Season
        wird nie ersetzt), dann der Start - mit Vorschau, gestartet wird erst nach dem Klick."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, gid = interaction.guild, interaction.guild_id
        if busy := await db.current_draft(gid):
            await interaction.followup.send(self.busy_text(busy), ephemeral=True)
            return
        try:
            dates = rk.plan_dates(parse_day(season_start), self.lead_days())
        except ValueError as exc:
            await interaction.followup.send(t("rank_lead_days" if str(exc) == "lead_days" else "draft_bad_date"),
                                            ephemeral=True)
            return
        now = time.time()
        if dates["season_at"] <= now:
            await self.offer_late_start(interaction, dates["season_at"], season)
            return
        name = season.strip() or await self.season_name_for(gid, dates["season_at"])
        plan = dict(dates, season=name, when=rk.when_of(dates["season_at"]), ranking_id=None,
                    ran_before=await db.draft_started_for(gid, dates["season_at"], STARTED))     # Review R9 N5
        existing = await db.season_ranking(gid, name)
        if existing is not None and existing["status"] == "planned" and \
                rk.when_of(existing["season_start"])[:8] != rk.when_of(dates["season_at"])[:8]:
            # Review R9 N5: noch nicht eingefroren - Datensatz bekommt den neuen Season-Start und die neuen Termine
            # F2: neuer Termin = neuer Verzug (Ping, Cache-Karte und automatischer Rückfall zählen neu)
            await db.update_ranking(existing["id"], only_if={"status": "planned"}, season_start=dates["season_at"],
                                    ranking_at=dates["ranking_at"], draft_at=dates["draft_at"],
                                    draft_planned_at=dates["draft_at"], delayed_since=None, delay_pinged_at=None,
                                    cache_waited_at=None)
            existing = await db.get_ranking(existing["id"])
        if existing is not None:
            plan["ranking_id"] = existing["id"]
        if existing is not None and existing["status"] == "frozen" and existing["season_start"] != dates["season_at"]:
            plan["moved"] = True                       # W5: Season-Start nach dem Ranking verschoben
            plan["value_changes"] = await self.value_changes(gid, existing, dates["season_at"])
            await interaction.followup.send(self.plan_text(plan, existing), view=PlanView(self, interaction.user.id, plan),
                                            ephemeral=True)
            return
        if dates["ranking_at"] > now and (existing is None or existing["status"] != "frozen"):
            await interaction.followup.send(self.plan_text(plan, existing), view=PlanView(self, interaction.user.id, plan),
                                            ephemeral=True)
            return
        row = existing
        if row is None or row["status"] != "frozen":
            if row is None:
                async with self.start_lock:                # Review R9 N2: zwei späte Starts - nur ein Datensatz
                    row = await db.season_ranking(gid, name)
                    if row is None:
                        row = await db.get_ranking(await db.create_ranking(
                            gid, name, dates["season_at"], dates["ranking_at"], dates["draft_at"], interaction.user.id))
            sheet_rows, _err = await self.sheet_ranking()
            if sheet_rows:                         # R8/F1: Ranking des alten Bots im Sheet zuerst anbieten
                await self.offer_sheet_fallback(interaction, row, plan, allow_new=True)
                return
            frozen = await self.freeze_season(guild, row, "late", by=interaction.user.id)
            if frozen is None:
                await self.offer_sheet_fallback(interaction, row, plan)
                return
            row = frozen
        await self.after_freeze(interaction, plan, row)

    async def offer_late_start(self, interaction: discord.Interaction, season_at: float, season: str):
        """F10 [N]: Season-Start vorbei (später Start gescheitert, abgebrochen oder Datensatz schon „used“) - mit dem
        eingefrorenen Datensatz dieser Season und doppelter Rückfrage; ohne Datensatz bleibt es beim Fehler."""
        gid = interaction.guild_id
        name = season.strip()
        if not name:                                       # Season zum Datum: eingefrorene Datensätze am selben Tag
            day = rk.when_of(season_at)[:8]
            rows = [r for r in await db.rankings_of(gid) if r["status"] in ("frozen", "used")
                    and rk.when_of(r["season_start"])[:8] == day]
            name = rows[-1]["season"] if rows else ""
        row = await db.frozen_season_ranking(gid, name) if name else None
        if row is None or rk.when_of(row["season_start"])[:8] != rk.when_of(season_at)[:8]:
            await interaction.followup.send(t("rank_season_past"), ephemeral=True)
            return
        if await db.draft_done_for(gid, row["season_start"]):    # Review R16 M4 (Opus) [A]: kein zweiter Draft
            await interaction.followup.send(t("rank_late_done", season=row["season"]), ephemeral=True)
            return
        await interaction.followup.send(
            t("rank_late_confirm1", season=row["season"], start=f"<t:{int(row['season_start'])}:F>",
              taken=f"<t:{int(row['taken_at'])}:F>" if row.get("taken_at") else "?"),
            view=LateStartConfirmView(self, interaction.user.id, row["id"]), ephemeral=True)

    async def plan_late_start(self, interaction: discord.Interaction, ranking_id: int):
        """F10 [N]: nach der doppelten Rückfrage - Draft „scheduled“ mit dem Datensatz anlegen; launch hält ihn nach
        dem Season-Start an der Karte „Start now (late)“ an (Z45), erst deren Klick startet."""
        guild, user = interaction.guild, interaction.user
        async with self.start_lock:
            if busy := await db.current_draft(guild.id):
                await interaction.followup.send(self.busy_text(busy), ephemeral=True)
                return
            row = await db.get_ranking(ranking_id)
            if row is None or row["status"] not in ("frozen", "used"):
                await interaction.followup.send(t("card_closed"), ephemeral=True)
                return
            if await db.draft_done_for(guild.id, row["season_start"]):    # Review R16 M4: auch nach der Rückfrage
                await interaction.followup.send(t("rank_late_done", season=row["season"]), ephemeral=True)
                return
            did = await db.create_draft(guild.id, row["season"], rk.when_of(row["season_start"]), [], None, None,
                                        begin_at=time.time(), ranking_id=row["id"])
        await self._admin(guild, t("rank_log_late_planned", user=user.mention, season=row["season"],
                                   start=f"<t:{int(row['season_start'])}:F>",
                                   taken=f"<t:{int(row['taken_at'])}:F>" if row.get("taken_at") else "?"))
        await interaction.followup.send(t("rank_late_planned"), ephemeral=True)
        await self.launch(guild, await db.get_draft(did))

    async def after_freeze(self, interaction: discord.Interaction, plan: dict, row: dict):
        """Nach dem (nachgezogenen) Einfrieren: Plan-Vorschau, oder Start-Vorschau, wenn der Draftstart zurückliegt."""
        plan = dict(plan, ranking_id=row["id"])
        if plan["draft_at"] > time.time():
            await interaction.followup.send(self.plan_text(plan, row), view=PlanView(self, interaction.user.id, plan),
                                            ephemeral=True)
            return
        await self.start_preview(interaction, plan, row)

    async def start_preview(self, interaction: discord.Interaction, plan: dict, row: dict):
        """Draftstart liegt schon zurück: Start-Vorschau aus dem eingefrorenen Ranking, gestartet wird nach dem Klick."""
        if await self.load_map(refresh=True) is None:
            await interaction.followup.send(t("draft_no_map"), ephemeral=True)
            return
        merged = dict(plan, **(await self.start_plan_from(interaction.guild, row)), begin_at=None, early=False,
                      rule_day=plan["draft_at"], ranking_id=row["id"],
                      card_state=[row["qoda_hand"], row["qoda_a_id"], row["qoda_b_id"]],
                      ranking_state=self.ranking_state(row),
                      hours=self.frozen(row)[2].get("hours") or self.hours())   # Review R12 N3: eingefrorene Stunden
        if merged.get("merge_new"):                         # F12 [N]: erst entscheiden (Karte), dann erneut starten
            await self.offer_merge_new_cards(interaction.guild, row, merged["merge_new"])
            await interaction.followup.send(t("rank_merge_new_decide_first", sources=", ".join(
                f"[{x[1]}]" for ev in merged["merge_new"] for x in ev["sources"]),
                target=", ".join(f"[{ev['target_tag']}]" for ev in merged["merge_new"])), ephemeral=True)
            return
        messages = self.preview_messages(merged)            # Y14 [N]: lange Vorschau in mehreren Nachrichten
        for text in messages[:-1]:
            await interaction.followup.send(text, ephemeral=True)
        view = StartView(self, interaction.user.id, merged)
        for ev in [ev for ev in merged.get("merge_applied") or () if ev.get("src_listed")
                   and isinstance(ev.get("src_id"), int)][:5]:          # U9 [N]: Y trotz Fusion im Ranking lassen
            view.add_item(RankKeepButton(row["id"], ev["src_id"], ev["src_tag"]))
        from bot401.cogs.rename import ApplyRenameButton     # Review R16 M3: Y7b/X19 direkt aus der Vorschau
        for c in [c for c in merged.get("conflicts") or () if c.get("now_tag")][:4]:
            view.add_item(ApplyRenameButton(c["stfc_id"], t("btn_apply_rename_to", old=c["tag"], new=c["now_tag"])))
        await interaction.followup.send(messages[-1], view=view, ephemeral=True)

    async def offer_merge_new_cards(self, guild: discord.Guild, ranking: dict, events: List[dict]):
        """F12: Karte(n) „Z gets the higher place / Drop both“ für einen Start von Hand (Vorschau) - einmal je Fusion;
        die Wahl gilt für den Datensatz, danach zeigt `/draft start` die Vorschau damit."""
        draft = await db.scheduled_draft_for(ranking["id"])
        open_refs = {(c["ref"], _json_of(c["data"], {}).get("ranking_id"))
                     for c in await db.open_cards(guild.id, None, "merge_new")}
        until = merge_card_deadline(time.time())
        for ev in events:
            if (str(ev["target_id"]), ranking["id"]) in open_refs:
                continue
            cid = await db.open_card(guild.id, draft["id"] if draft else None, "merge_new", ref=str(ev["target_id"]),
                                     data={"season": ranking["season"], "ranking_id": ranking["id"],
                                           "target_id": ev["target_id"], "target": ev["target_tag"],
                                           "sources": [x[1] for x in ev["sources"]], "until": until})
            card = await db.get_card(cid)
            if card is not None:
                await self.post_registered_card(guild, card)

    @staticmethod
    def ranking_state(row: Optional[dict]) -> Optional[list]:
        """Stand des Ranking-Datensatzes für die Start-Vorschau (Review R12 N2): neu eingefroren oder per Apply now
        geänderte Werte -> die Vorschau ist veraltet."""
        if not row:
            return None
        return [row.get("status"), row.get("taken_at"), row.get("entries"), row.get("rule_values"), row.get("excluded"),
                row.get("merge_keep"), row.get("merge_new_choice")]                     # U9/F12

    def plan_text(self, plan: dict, row: Optional[dict] = None) -> str:
        frozen = row is not None and row.get("status") == "frozen"
        ranking = t("rank_plan_frozen", when=f"<t:{int(row['taken_at'])}:F>") if frozen else \
            t("rank_plan_ranking", when=f"<t:{int(plan['ranking_at'])}:F>")
        text = t("rank_plan", season=plan["season"], start=f"<t:{int(plan['season_at'])}:F>", ranking=ranking,
                 draft=f"<t:{int(plan['draft_at'])}:F>", days=self.lead_days())
        if plan.get("ran_before"):
            text = t("rank_plan_ran_before") + "\n" + text
        if plan.get("moved") and row is not None:
            text += "\n" + t("rank_plan_moved", old=f"<t:{int(row['season_start'])}:F>")
            if plan.get("value_changes"):
                text += "\n" + t("rank_plan_values", lines="\n".join(
                    f"- {rv.KEY_OF[n]} {t(f'rules_value_{n}')}: {rv.fmt(n, old)} → {rv.fmt(n, new)}"
                    for n, old, new in plan["value_changes"]))
        return text

    async def value_changes(self, guild_id: int, row: dict, season_start: float) -> List[Tuple[str, object, object]]:
        """Eingefrorene Werte gegen die für den neuen Season-Start gültigen (2.4, R8/F3)."""
        _e, _r, frozen = self.frozen(row)
        values, _src, _notes = await self.season_values(guild_id, season_start)
        return [(n, frozen[n], values[n]) for n in rv.KEY_OF if frozen.get(n) != values[n]]

    async def plan_moved(self, interaction: discord.Interaction, plan: dict, new: bool):
        """W5: Season-Start nach dem Ranking verschoben - „Keep ranking“ (Datensatz bleibt, neuer Season-Start) oder
        „New ranking“ (zum neuen Termin neu einfrieren; liegt er schon zurück, sofort). Gesperrt ab dem ersten Start."""
        guild = interaction.guild
        row = await db.get_ranking(plan["ranking_id"])
        if row is None or row["status"] not in db.RANKING_OPEN:
            await interaction.followup.send(t("rank_gone"), ephemeral=True)
            return
        if await db.draft_started_for(guild.id, row["season_start"], STARTED):
            await interaction.followup.send(t("rank_locked", season=row["season"]), ephemeral=True)
            return
        fields = {"season_start": plan["season_at"], "draft_at": plan["draft_at"], "draft_planned_at": plan["draft_at"]}
        changes = []
        if not new and row["status"] == "frozen":        # R8/F3: Werte für den neuen Season-Start neu bestimmen
            values, sources, _notes = await self.season_values(guild.id, plan["season_at"])
            changes = await self.value_changes(guild.id, row, plan["season_at"])
            if changes:
                fields.update(rule_values=json.dumps(values), value_sources=json.dumps(sources))
        if new:
            fields.update(ranking_at=plan["ranking_at"], delayed_since=None, delay_pinged_at=None)
            if plan["ranking_at"] > time.time():
                fields["status"] = "planned"                       # Minutentakt friert zum neuen Termin ein
        await db.update_ranking(row["id"], **fields)
        await self._admin(guild, t("rank_log_moved", season=row["season"], user=interaction.user.mention,
                                   old=f"<t:{int(row['season_start'])}:F>", start=f"<t:{int(plan['season_at'])}:F>",
                                   what=t("rank_moved_new" if new else "rank_moved_keep")) +
                          "".join(f"\n- {rv.KEY_OF[n]} {t(f'rules_value_{n}')}: {rv.fmt(n, o)} → {rv.fmt(n, v)}"
                                  for n, o, v in changes))
        row = await db.get_ranking(row["id"])
        if new and row["status"] == "planned":
            await self.close_qoda_card(guild, row, "rank_card_replaced")
        elif new:
            row = await self.freeze_season(guild, row, "manual", by=interaction.user.id)
            if row is None:
                await interaction.followup.send(t("draft_stfc_down"), ephemeral=True)
                return
        plan = dict(plan, moved=False)
        if plan["draft_at"] <= time.time():
            await self.start_preview(interaction, plan, row)
        else:
            await self.schedule_season(interaction, plan)

    async def schedule_season(self, interaction: discord.Interaction, plan: dict):
        """„Plan“: Datensatz (geplant oder schon eingefroren) + geplanter Draft ohne Plätze (scheduled, 2.3)."""
        guild, user = interaction.guild, interaction.user
        async with self.start_lock:
            if busy := await db.current_draft(guild.id):
                await interaction.followup.send(self.busy_text(busy), ephemeral=True)
                return
            rid = plan.get("ranking_id")
            row = await db.get_ranking(rid) if rid else await db.season_ranking(guild.id, plan["season"])
            if row is None:
                rid = await db.create_ranking(guild.id, plan["season"], plan["season_at"], plan["ranking_at"],
                                              plan["draft_at"], user.id)
            else:
                rid = row["id"]
                fields = {"draft_at": plan["draft_at"], "draft_planned_at": plan["draft_at"]}
                if row["status"] == "planned":
                    fields.update(season_start=plan["season_at"], ranking_at=plan["ranking_at"])
                await db.update_ranking(rid, **fields)
            await db.create_draft(guild.id, plan["season"], plan["when"], [], None, None,
                                  begin_at=plan["draft_at"], ranking_id=rid)
        row = await db.get_ranking(rid)
        await self._admin(guild, t("rank_log_planned", season=plan["season"], user=user.mention,
                                   start=f"<t:{int(plan['season_at'])}:F>", draft=f"<t:{int(plan['draft_at'])}:F>",
                                   ranking=f"<t:{int(row['taken_at'])}:F>" if row["status"] == "frozen"
                                   else f"<t:{int(row['ranking_at'])}:F>"))
        await interaction.followup.send(t("rank_planned", draft=f"<t:{int(plan['draft_at'])}:F>"), ephemeral=True)

    async def start_plan_from(self, guild: discord.Guild, ranking: dict, exclude_season: Optional[str] = None,
                              found: Optional[dict] = None, strict: bool = False) -> dict:
        """Plätze und Qoda A/B aus dem eingefrorenen Ranking (beim tatsächlichen Start, 2.3): über die stfc.pro-ID
        auflösen, Fehlende überspringen, Reserve rückt nach; Qoda nach Hand-Wahl bzw. Vorschlag. Fehlt ein Halter, wird
        die nächste berechtigte die zweite Qoda-Allianz, A/B nach Rang (4.2, vor dem Start).
        found: gespeicherter stfc.pro-Stand statt eines Abrufs (Z42, Neustart bei Ausfall) - nur für den Abgleich über
        die IDs; die Fusionsprüfung braucht frische Mitgliederlisten und entfällt dann wie bei einem Ausfall."""
        entries, _rosters, values = self.frozen(ranking)
        entries, excluded = without_excluded(entries, excluded_of(ranking))     # W7: je Season ausgeschlossen
        entries, merged, merge_new, merge_info = await self.merge_before_start(ranking, entries)
        if found is None:                                  # Review R16 M3: dieselbe Seite auch für den Kürzel-Konflikt
            found = await self.live_alliances()
        report: dict = {}
        slots, dropped, renamed, initial = await self.check_ranking_live(
            [(e["tag"], e.get("stfc_id")) for e in entries], bands=values["bands"], found=found, strict=strict,
            report=report, keep=_json_of(ranking.get("start_keep"), []))
        conflicts = tag_conflicts(entries, found, await self.bot_tags()) if found else []    # Y7b
        kept = [tag for _r, tag, _c in slots]
        tag_by_id = holder_tags(entries, {i["stfc_id"]: i["tag"] for i in initial if i.get("stfc_id") is not None},
                                ranking)               # Z bzw. bleibende Allianz übernimmt Qoda-Rollen (4.3, V3)
        history = [row for row in await self.qoda_history()       # Neustart: eigene Season-Zeile nicht zählen
                   if exclude_season is None or str(row[0]).strip() != str(exclude_season).strip()]
        a, b = start_qoda_pair(ranking, kept, tag_by_id, values["qoda_top"], history)
        hand = [tag_by_id.get(x) for x in (ranking.get("qoda_a_id"), ranking.get("qoda_b_id")) if x is not None]
        replaced = bool(ranking.get("qoda_hand")) and sorted(x for x in (a, b) if x) != sorted({x for x in hand if x})
        return {"slots": slots, "dropped": dropped, "renamed": renamed, "initial_ranking": initial, "a": a, "b": b,
                "merged": merged, "qoda_top": values["qoda_top"], "hand_replaced": replaced, "merge_new": merge_new,
                "merge_kept": merge_info["kept"], "merge_dropped": merge_info["dropped"],
                "merge_applied": merge_info["applied"], "conflicts": conflicts, "partial": report.get("partial"),
                "excluded": excluded}

    async def merge_before_start(self, ranking: dict, entries: List[dict]
                                 ) -> Tuple[List[dict], List[Tuple[str, str]], List[dict], dict]:
        """Fusion zwischen Ranking und Start (4.3, R8/F2 [A-auto]): mit denselben Kriterien wie im Draft (Y fehlt oder
        ≤ 5 Mitglieder, ≥ 60 % seiner Mitglieder laut Datensatz bei X) - Wirkung siehe apply_start_merges, mit den
        Admin-Entscheidungen U9/F12 (plan_start_merges). Drittes Feld: X + Y -> Z ohne Entscheidung."""
        result = await self.check_frozen(ranking)
        if result is None:
            return entries, [], [], {"kept": [], "dropped": [], "applied": []}
        # Review R15 N2 (Opus): X + Y -> Z nicht nur im Konsolen-Log
        return plan_start_merges(ranking, entries, result["merges"])

    async def sheet_ranking(self) -> Tuple[Optional[List[tuple]], str]:
        """Ranking im Blatt Territory Draft, sofern es eins ist (kein Draft-Stand: Wahlen/Status) -> (Liste, Fehler)."""
        client = getattr(self.sheet, "client", None) if self.sheet else None
        if client is None:
            return None, t("draft_stfc_down")
        try:
            rows = await client.values(sheets.TERRITORY)
            ranking, errors = sheets.parse_ranking(rows)
        except ValueError:
            return None, t("draft_sheet_header")
        except Exception:                                   # noqa: BLE001 - Sheet nicht erreichbar
            log.warning("Sheet-Ranking nicht lesbar", exc_info=True)
            return None, t("draft_stfc_down")
        if any(any(c.strip() for c in (r + ["", "", "", "", ""])[3:5]) for r in rows[1:]):
            return None, t("rank_sheet_is_draft")
        if errors or not ranking:
            return None, _fit_errors("draft_sheet_errors", errors)
        return ranking, ""

    async def offer_sheet_fallback(self, interaction: discord.Interaction, row: dict, plan: dict,
                                   allow_new: bool = False):
        """Sheet-Ranking als Datensatz (2.3) - nur mit Vorschau und ausdrücklicher Bestätigung. allow_new: stfc.pro ist
        erreichbar, „New ranking now“ steht zur Wahl (R8/F1: das Ranking des alten Bots vom Ranking-Tag zuerst);
        sonst Rückfall, weil stfc.pro nicht erreichbar ist. Ein Sheet mit Draft-Stand wird abgelehnt."""
        ranking, error = await self.sheet_ranking()
        if ranking is None:
            await interaction.followup.send(error, ephemeral=True)
            return
        head = t("rank_sheet_choice" if allow_new else "rank_sheet_offer", season=row["season"])
        offering = getattr(self, "_offering", None)
        if offering is not None:                      # Review R9 M2: Minutentakt friert währenddessen nicht ein
            offering[row["id"]] = time.time() + 900
        await interaction.followup.send(fit_lines([head] + [f"{r}. [{tag}]" for r, tag in ranking]),
                                        view=SheetFallbackView(self, interaction.user.id, row["id"], ranking, plan,
                                                               allow_new), ephemeral=True)

    async def new_ranking_now(self, interaction: discord.Interaction, ranking_id: int, plan: dict):
        row = await db.get_ranking(ranking_id)
        if row is None or row["status"] not in db.RANKING_OPEN:
            await interaction.followup.send(t("rank_gone"), ephemeral=True)
            return
        frozen = await self.freeze_season(interaction.guild, row, "late", by=interaction.user.id)
        if frozen is None:
            await interaction.followup.send(t("draft_stfc_down"), ephemeral=True)
            return
        await self.after_freeze(interaction, plan, frozen)

    async def freeze_from_sheet(self, interaction: discord.Interaction, ranking_id: int, ranking: List[tuple],
                                plan: Optional[dict] = None):
        row = await db.get_ranking(ranking_id)
        if row is None or row["status"] not in db.RANKING_OPEN:
            await interaction.followup.send(t("rank_gone"), ephemeral=True)
            return
        applied = await self.bot_tags()
        id_map = await db.alliance_id_map(applied=applied is not None)
        entries = [{"rank": r, "tag": tag, "stfc_id": id_map.get(tag), "name": tag, "power": 0, "players": None}
                   for r, tag in ranking]
        values, sources, _notes = await self.season_values(interaction.guild_id, row["season_start"])
        a, b = sheets.qoda_proposal(await self.qoda_history(), [e["tag"] for e in entries], values["qoda_top"])
        ids = {e["tag"]: e["stfc_id"] for e in entries}
        await db.freeze_ranking(ranking_id, None, taken_at=time.time(), source="sheet", entries=json.dumps(entries),
                                rosters="{}", missing_rosters=json.dumps([e["tag"] for e in entries]),
                                rule_values=json.dumps(values), value_sources=json.dumps(sources),
                                qoda_a_id=ids.get(a), qoda_b_id=ids.get(b), qoda_hand=0)
        await self._admin(interaction.guild, t("rank_log_sheet", season=row["season"], n=len(entries),
                                               user=interaction.user.mention), ping=True)
        fresh = await db.get_ranking(ranking_id)
        await self.post_qoda_card(interaction.guild, fresh)
        if plan is None:
            await interaction.followup.send(t("rank_sheet_taken"), ephemeral=True)
            return
        await self.after_freeze(interaction, plan, fresh)

    async def due_rankings(self, guild: discord.Guild, now: Optional[float] = None):
        """Minutentakt: fällige Rankings einfrieren. stfc.pro nicht erreichbar (W4): stündlich erneut, Ranking und
        Draftstart verschieben sich um den Verzug; nach 12 h Admin-Ping, danach alle 12 h erneut."""
        now = now or time.time()
        for r in await db.open_rankings(guild.id):
            if r["status"] != "planned" or not r["ranking_at"] or r["ranking_at"] > now:
                continue
            if getattr(self, "_offering", {}).get(r["id"], 0) > now:   # Admin entscheidet gerade (Sheet-Angebot)
                continue
            if await self.freeze_season(guild, r, "auto") is not None:
                continue
            fresh = await db.get_ranking(r["id"])
            if fresh is None or fresh["status"] != "planned":         # inzwischen von Hand eingefroren
                continue
            since = r["delayed_since"] or r["ranking_at"]
            if await self.cache_fallback(guild, dict(fresh, delayed_since=since), now):   # F2 [N]
                continue
            new_at = now + RANKING_DELAY_RETRY
            auto_at = self.cache_auto_at(dict(fresh, delayed_since=since))
            if auto_at is not None and now < auto_at < new_at:      # F2: der Rückfall kommt pünktlich
                new_at = auto_at
            shift = new_at - r["ranking_at"]
            fields = {"ranking_at": new_at, "delayed_since": since}
            if r["draft_at"]:
                fields["draft_at"] = r["draft_at"] + shift
            ping = now - since >= RANKING_DELAY_PING and (not r["delay_pinged_at"] or
                                                         now - r["delay_pinged_at"] >= RANKING_DELAY_PING)
            if ping:
                fields["delay_pinged_at"] = now
            # Review R16 N8 (Opus): nur solange noch geplant - ein Admin kann gerade von Hand eingefroren haben
            if not await db.update_ranking(r["id"], only_if={"status": "planned"}, **fields):
                continue
            draft = await db.scheduled_draft_for(r["id"])
            if draft is not None and draft.get("begin_at"):
                await db.update_draft(draft["id"], only_if={"status": "scheduled"}, begin_at=draft["begin_at"] + shift)
            # X12: Karte nach 24 h Verzug; nach „Keep waiting“ frühestens 24 h nach dem Klick erneut (F2)
            if now - since >= CACHE_OFFER_AFTER and not r.get("cache_offer_id") and \
                    now - max(r.get("cache_offered_at") or 0, r.get("cache_waited_at") or 0) >= CACHE_OFFER_AFTER:
                await self.offer_cache(guild, dict(r, delayed_since=since), now)
            if ping:
                key = "rank_log_delayed_empty" if self.__dict__.get("_freeze_empty", {}).get(r["id"]) \
                    else "rank_log_delayed"
                await self._admin(guild, t(key, season=r["season"], hours=int((now - since) // 3600),
                                           when=f"<t:{int(new_at)}:t>"), ping=True)

    async def retire_old_plans(self, guild: discord.Guild):
        """Übergang (W6): ein nach altem Format geplanter Draft (scheduled ohne Ranking-Datensatz) wird abgebrochen;
        ein alter Ranking-Termin (config ranking_at) entfällt. Je einmal Admin-Log mit Hinweis, neu zu planen."""
        config = await db.get_config(guild.id)
        if config.get("ranking_flow") == "2":             # Review R9 M6: Übergang nur einmal, nicht je Prozessstart
            return
        draft = await db.current_draft(guild.id)
        if draft is not None and draft["status"] == "scheduled" and not draft.get("ranking_id"):
            if await db.update_draft(draft["id"], only_if={"status": "scheduled"}, status="cancelled",
                                     finished_at=time.time()):
                await self._admin(guild, t("rank_log_old_plan", season=draft["season"]), ping=True)
        config = await db.get_config(guild.id)
        if config.get("ranking_at"):
            await db.set_config(guild.id, {"ranking_at": None, "ranking_by": None})
            try:
                at = float(config["ranking_at"])
            except ValueError:
                at = 0.0
            if at > time.time():                       # R8/F3: Termin übernehmen - Season-Start = Termin + 14 Tage
                day = dt.datetime.fromtimestamp(at, dt.timezone.utc).date() + dt.timedelta(days=rk.RANKING_DAYS)
                season_at = rk.at_hour(day, rk.SEASON_HOUR).timestamp()
                name = rk.next_season_name(await self.known_seasons(guild.id)) or "?"
                by = int(config["ranking_by"]) if str(config.get("ranking_by") or "").isdigit() else None
                await db.create_ranking(guild.id, name, season_at, at, None, by)
                await self._admin(guild, t("rank_log_old_ranking_kept", when=f"<t:{int(at)}:F>", season=name,
                                           start=f"<t:{int(season_at)}:F>", date=day.isoformat()), ping=True)
            else:
                await self._admin(guild, t("rank_log_old_ranking_at", when=f"<t:{int(at)}:F>"))
        await db.set_config(guild.id, {"ranking_flow": "2"})

    @staticmethod
    async def bot_tags() -> Optional[Dict[int, str]]:
        """Solange Umbenennungen nur gemeldet werden (Schalter 2 aus): stfc.pro-ID -> Kürzel, das der Bot überall
        noch verwendet (Sheet, Forum, Rollen). None = Schalter an, das stfc.pro-Kürzel gilt (Review R7)."""
        from bot401.cogs import rename as rename_mod
        return None if rename_mod.AUTO_ALLIANCE_ACTIONS else await db.applied_tags()

    async def check_ranking_live(self, entries: List[Tuple[str, Optional[int]]], bands: Optional[List[List[int]]] = None,
                                 found: Optional[dict] = None, strict: bool = False, report: Optional[dict] = None,
                                 keep: Iterable[str] = ()
                                 ) -> Tuple[List[Tuple[int, str, int]], List[str], List[Tuple[str, str]], List[dict]]:
        """Prüft eine Rangliste vor dem (Neu-)Start gegen stfc.pro primär über stfc.pro-Allianz-ID (2b):
        umbenannte Allianzen bleiben erhalten, aufgelöste fallen weg, übrige rücken auf (count_for_rank),
        Rang 18 bleibt frei. Bei stfc.pro-Ausfall oder < 50 % Treffern bleibt die Rangliste unverändert.
        strict (P3 [N]): ohne zweite Beobachtung (ungeprüfter Start, gespeicherter Stand) erst ab 90 % Treffern
        streichen; darunter bleibt die Rangliste unverändert und report["partial"] = (gesehen, gesamt, [nicht
        gefunden])."""
        applied = await self.bot_tags()
        id_map = await db.alliance_id_map(applied=applied is not None)
        count = (lambda r: rv.count_for(bands, r)) if bands else tt.count_for_rank
        resolved = [(tag, sid if sid is not None else id_map.get(tag)) for tag, sid in entries]
        base_slots = [(r, tag, count(r)) for r, (tag, _sid) in enumerate(resolved, start=1)
                      if count(r)]
        base_init = [{"rank": r, "tag": tag, "stfc_id": sid}
                     for r, (tag, sid) in enumerate(resolved, start=1) if count(r)]
        rename_cog = self.bot.get_cog("RenameCog")
        if not resolved:
            return base_slots, [], [], base_init
        if found is None:                                  # Z42: sonst gespeicherter Stand (Neustart bei Ausfall)
            if rename_cog is None or getattr(rename_cog, "pro", None) is None:
                return base_slots, [], [], base_init
            try:
                found = await rename_cog.pro.alliances(stale_ok=False)
            except Exception:  # noqa: BLE001 - bei stfc.pro-Ausfall Rangliste unverändert lassen
                return base_slots, [], [], base_init
        if not found:
            return base_slots, [], [], base_init
        live_by_id = {a.alliance_id: (applied or {}).get(a.alliance_id, a.tag) for a in found.values()
                      if isinstance(getattr(a, "alliance_id", None), int)}
        live_tag_to_id = {tag: aid for aid, tag in live_by_id.items()}
        id_items = [(a.alliance_id, a.tag, a.name if isinstance(getattr(a, "name", None), str) else a.tag)
                    for a in found.values() if isinstance(getattr(a, "alliance_id", None), int)]
        if id_items:
            await db.upsert_alliance_identities(id_items)
        live_tags = set(live_by_id.values()) | {k for k, a in found.items()
                                                 if not isinstance(getattr(a, "alliance_id", None), int)}
        keep = set(keep)
        for tag, sid in resolved:                        # R18-9 [N]: von den Admins bzw. der eigenen Seite gehalten
            if tag in keep:
                if sid is not None and sid not in live_by_id:
                    live_by_id[sid] = tag
                    live_tag_to_id.setdefault(tag, sid)
                live_tags.add(tag)
        seen = [(sid is not None and sid in live_by_id) or (sid is None and tag in live_tags) for tag, sid in resolved]
        seen_count = sum(seen)
        if seen_count * 2 < len(resolved):
            return base_slots, [], [], base_init
        if strict and seen_count < len(resolved) * STRICT_SEEN:
            if report is not None:
                report["partial"] = (seen_count, len(resolved), [tag for (tag, _sid), ok in zip(resolved, seen) if not ok])
            return base_slots, [], [], base_init
        slots, dropped, renamed, initial = prune_ranking_by_id(resolved, live_by_id, live_tags, bands)
        if not slots:
            return base_slots, [], [], base_init
        for item in initial:
            if item["stfc_id"] is None:
                item["stfc_id"] = live_tag_to_id.get(item["tag"])
        return slots, dropped, renamed, initial

    async def capture_snapshot(self, guild: discord.Guild, draft_id: int, only_missing: bool = False) -> int:
        """Speichert beim Draft-Start je initial_rank die stfc.pro-Allianz-ID und Spieler-IDs der Mitglieder
        in der Bot-DB (nicht im Sheet). Fällt stfc.pro aus, liefert die Funktion 0 und blockiert nicht."""
        rename_cog = self.bot.get_cog("RenameCog")
        if rename_cog is None or getattr(rename_cog, "pro", None) is None:
            return 0
        try:
            alliances = await rename_cog.pro.alliances(stale_ok=False)
        except Exception:  # noqa: BLE001
            return 0
        if not alliances:
            return 0
        by_id = {a.alliance_id: a for a in alliances.values() if isinstance(getattr(a, "alliance_id", None), int)}
        id_items = [(a.alliance_id, a.tag, a.name if isinstance(getattr(a, "name", None), str) else a.tag)
                    for a in by_id.values()]
        if id_items:
            await db.upsert_alliance_identities(id_items)
        draft = await db.get_draft(draft_id)
        init_list = json.loads(draft["initial_ranking"]) if draft and draft.get("initial_ranking") else [
            {"rank": s["rank"], "tag": s["tag"], "stfc_id": None} for s in await db.draft_slots(draft_id)
        ]
        entries: List[Tuple[int, str, Optional[int], Optional[int], List[int]]] = []
        fetched_any = False
        have = await db.draft_snapshot(draft_id) if only_missing else {}
        # R18-10 (a) [N]: Mitgliederlisten des Ranking-Datensatzes (Stand Ranking-Tag) - beim Nachholen die Basis (die
        # Live-Liste kann die Wechsler schon verloren haben), beim Start der Ersatz, wenn stfc.pro keine Liste liefert
        ranking = await db.get_ranking(draft["ranking_id"]) if draft and draft.get("ranking_id") else None
        rosters = {}
        if ranking is not None:
            rosters = {str(k): [int(x) for x in v] for k, v in (_json_of(ranking.get("rosters"), {}) or {}).items()
                       if isinstance(v, list) and v}
        for item in init_list:
            init_rank, tag, sid = int(item["rank"]), item["tag"], item.get("stfc_id")
            if only_missing and init_rank in have and db.snapshot_complete(have[init_rank]):
                continue
            if sid is None and have.get(init_rank, {}).get("stfc_id") is not None:
                sid = have[init_rank]["stfc_id"]
            info = by_id.get(sid) if sid is not None else alliances.get(tag)
            if info is not None and isinstance(getattr(info, "alliance_id", None), int):
                sid = info.alliance_id
            base = rosters.get(str(sid)) if sid is not None else None
            if only_missing and base:
                entries.append((init_rank, tag, sid, None, sorted(base)))
                continue
            if info is None or not isinstance(getattr(info, "alliance_id", None), int):
                entries.append((init_rank, tag, sid, None, sorted(base or [])))
                continue
            if fetched_any and SNAPSHOT_PAUSE > 0:
                await asyncio.sleep(SNAPSHOT_PAUSE)
            fetched_any = True
            try:
                players = await rename_cog.pro.players(info.alliance_id, max_age=3600, stale_ok=False)
            except Exception:  # noqa: BLE001
                players = None
            member_ids = sorted(players.keys()) if players else sorted(base or [])
            admiral = next((p.player_id for p in (players or {}).values() if p.rank.casefold() == "admiral"), None)
            entries.append((init_rank, tag, info.alliance_id, admiral, member_ids))
        if not entries:
            return sum(1 for e in have.values() if db.snapshot_complete(e))
        complete = await db.save_draft_snapshot(draft_id, entries)
        kept = set(_json_of(ranking.get("start_keep"), [])) if ranking is not None else set()
        origin = await db.restart_origin(draft_id)          # Nachprüfung 18: Neustart mit übernommenen Plätzen
        if origin is not None:
            kept |= {x["tag"] for x in (await db.draft_snapshot(origin["id"])).values() if x.get("held")}
        for init_rank, tag, _sid, _adm, _members in entries:      # R18-12: beim Start gehalten
            if tag in kept:
                await db.update_slot_identity(draft_id, init_rank, held=1)
        return complete

    async def _qoda_lost_locked(self, draft: dict, slots: List[dict], slot: dict) -> Optional[dict]:
        """Unter self.lock, vor dem Wegfall (4.1): 4.2 [N, R18.1] - ein Qoda-Halter fällt weg (Auflösung/Fusion).
        Der Weggefallene zählt wie „pass“ (Antwort „lost“, Historie „passed (lost)“). In der Qoda-Phase antwortet der
        andere weiter. Beide behalten und beide gewählt: A weg -> B bekommt Qoda und gibt Nujord ab (danach Prüfung
        T1/zusammenhängend, T8); B weg -> für A ändert sich nichts. A gewählt, B noch nicht: B wird alleiniger Halter
        (solo, Zugkarte neu, T7). -> Angaben für _after_qoda_lost oder None (kein Halter mit offenem Anspruch)."""
        side = "a" if slot["tag"] == draft.get("qoda_a") else "b" if slot["tag"] == draft.get("qoda_b") else None
        qoda_phase = draft["status"] == "qoda" or (draft["status"] == "paused" and draft.get("paused_from") == "qoda")
        # Pass durch Fristablauf („timeout“) ist in der Qoda-Phase noch rücknehmbar (W1) - fällt die Allianz weg, darf
        # die Karte „Undo timeout pass“ sie nicht neu fragen: dann ebenfalls „lost“ (Review R17)
        open_choices = ("pending", "keep", "timeout") if qoda_phase else ("pending", "keep")
        if side is None or draft[f"{side}_choice"] not in open_choices:
            return None
        other = "b" if side == "a" else "a"
        mine, theirs = draft[f"{side}_choice"], draft[f"{other}_choice"]
        other_slot = next((s for s in slots if draft.get(f"qoda_{other}") and s["tag"] == draft[f"qoda_{other}"]), None)
        out = {"tag": slot["tag"], "side": side.upper(), "started": False, "check": None, "repost": None,
               "other": other_slot["tag"] if other_slot else None, "was": mine, "ended_in_pause": False}
        await db.update_draft(draft["id"], **{f"{side}_choice": "lost"})
        if qoda_phase:
            fresh = await db.get_draft(draft["id"])
            choices = (fresh["a_choice"], fresh["b_choice"])
            if "pending" in choices:
                return out
            other_undo = [c for c in await db.open_cards(draft["guild_id"], draft["id"], "qoda_undo")
                          if c.get("ref") == other]
            if "timeout" in choices and other_undo:     # W1: der andere hat per Frist gepasst - Fenster läuft weiter
                if (fresh.get("qoda_start_at") or 0) <= time.time():
                    await db.update_draft(draft["id"], qoda_start_at=undo_window_start(time.time()))
                return out
            if fresh["status"] == "qoda":
                if await db.update_draft(draft["id"], only_if={"status": "qoda"}, status="running", qoda_start_at=None):
                    out["started"] = True
            elif await db.update_draft(draft["id"], only_if={"status": "paused", "paused_from": "qoda"},
                                       paused_from="running", qoda_start_at=None):
                out["ended_in_pause"] = True        # Rahmen [A, Runde 6]: Qoda-Phase endet in der Pause (Review R17)
            return out
        if other_slot is None or not (mine == "keep" and theirs == "keep"):
            return out
        if slot["status"] == "done" and other_slot["status"] == "done" and side == "a":
            nujord = self.map.tid(tt.QODA_B_FIXED) if self.map is not None else None
            picks = [x for x in picks_of(other_slot) if x != nujord] + [tt.QODA_ID]
            await db.update_slot(draft["id"], other_slot["rank"], picks=json.dumps(list(dict.fromkeys(picks))),
                                 qoda="solo")
            if self.map is not None:
                chosen = set(picks)
                if not self.map.connected(chosen) or not any(self.map.territories[x].tier == 1 for x in chosen
                                                            if x in self.map.territories):
                    out["check"] = other_slot["rank"]           # T8: Admin-Karte „B picks again“
        elif slot["status"] == "done" and other_slot["status"] in ("waiting", "active"):
            if other_slot["status"] == "active":                # T7: B wird alleiniger Halter, Karte neu
                await db.update_slot(draft["id"], other_slot["rank"], qoda="solo")
                out["repost"] = other_slot["rank"]
        return out

    async def _after_qoda_lost(self, guild: discord.Guild, draft: dict, info: dict, why: str):
        """Außerhalb von self.lock: Meldungen, Qoda-Karte im Kanal, Zugkarte B, Admin-Karte mit Ping (R17/R18.2)."""
        did = draft["id"]
        await self.say(guild, f"draft_qlost_{info['side'].lower()}", tag=info["tag"], other=info["other"] or "–")
        if info.get("was") == "timeout":                # seine Karte „Undo timeout pass“ ist überholt
            for card in await db.open_cards(guild.id, did, "qoda_undo"):
                if card["ref"] == info["side"].lower() and await db.close_card(card["id"], "lost"):
                    await self._strip_card(guild, card)
        if info["started"]:
            await self.begin_after_qoda(guild, did)     # Review R17: auch Karten, Erinnerungen und Flush
        elif info.get("ended_in_pause"):
            await self._end_qoda_phase(guild, did)      # erster Zug kommt mit /draft resume
        if info["repost"] is not None:
            slots = await db.draft_slots(did)
            fresh = next((s for s in slots if s["rank"] == info["repost"]), None)
            if fresh is not None and fresh["status"] == "active":
                await self._close_turn_message(guild, fresh)
                await self.post_turn(guild, await db.get_draft(did), fresh, slots,
                                     note=("draft_turn_now_solo", {"tag": info["tag"]}))
        await self.refresh_qoda_history(guild, await db.get_draft(did))
        cid = await db.open_card(guild.id, did, "qoda_lost", ref=info["tag"], data={
            "tag": info["tag"], "side": info["side"], "why": why, "other": info["other"], "check": info["check"],
            "season": draft["season"]})
        card = await db.get_card(cid)
        if card is not None:
            await self.post_registered_card(guild, card)

    async def _post_qoda_lost_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = card["data"] if isinstance(card["data"], dict) else _json_of(card["data"], {})
        view = discord.ui.View(timeout=None)
        if data.get("check") is not None:
            view.add_item(QodaLostButton("repick", card["id"], data.get("other") or "B"))
        for act in ("senate24", "senate48", "restart", "note"):
            view.add_item(QodaLostButton(act, card["id"]))
        text = t("draft_qlost_card", tag=data.get("tag", "?"), side=data.get("side", "?"),
                 why=t(f"draft_qlost_why_{data.get('why', 'dissolved')}"), season=data.get("season", "?"))
        if data.get("check") is not None:
            text += "\n\n" + t("draft_qlost_card_check", other=data.get("other") or "B")
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_qlost_card_t"), logs.ORANGE, [], description=text),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def qoda_lost_click(self, interaction: discord.Interaction, card_id: int, act: str):
        """Knöpfe der Karte „Qoda alliance lost“. Die Regeln sind schon angewendet; jede Wahl schließt die Karte."""
        guild = interaction.guild
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("qoda", "running", "paused"))
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        data = _json_of(card["data"], {})
        draft = await db.get_draft(card["draft_id"])
        if act in ("senate24", "senate48"):
            running = await self.active_restart_vote(guild, draft)
            if running is not None:
                await interaction.response.send_message(t("draft_restart_already", link=running[1]), ephemeral=True)
                return
        if not await db.close_card(card_id, act):
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        user = interaction.user.mention
        if act == "note":
            await self._admin(guild, t("draft_log_qlost_note", user=user, tag=data.get("tag")))
        elif act == "repick":
            await self.qoda_repick(guild, draft, data, user)
        elif act == "restart":
            await self._admin(guild, t("draft_log_qlost_restart", user=user, tag=data.get("tag")), ping=True)
            await self.restart_by_admin(guild, draft)
        else:
            hours = 24 if act == "senate24" else 48
            votes_cog = self.bot.get_cog("VotesCog")
            title = t("draft_qlost_vote_title", season=draft["season"])[:100]
            text = t("draft_qlost_vote_text", tag=data.get("tag"), side=data.get("side"),
                     why=t(f"draft_qlost_why_{data.get('why', 'dissolved')}"))
            vid, link, err = (None, "", t("draft_restart_no_votes_cog")) if votes_cog is None else \
                await votes_cog.start_draft_restart_vote(guild, interaction.user, draft["id"], title, text, hours, True)
            if vid is None:
                await self._admin(guild, t("draft_log_qlost_vote_failed", user=user, reason=err or t("error")), ping=True)
                return
            async with self.lock:
                await db.update_draft(draft["id"], restart_vote_id=vid, restart_handled=0)
            await self._admin(guild, t("draft_log_restart_vote_started", user=user, id=f"VOTE-{vid:04d}", link=link,
                                       reason=t("draft_qlost_card_t")))

    async def qoda_repick(self, guild: discord.Guild, draft: dict, data: dict, user: str):
        """T8 „B picks again“ [A, Runde 6]: B's Satz wird sofort frei, B ist als Nächstes am Zug (alleiniger Halter)."""
        async with self.lock:
            draft = await db.get_draft(draft["id"])
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["rank"] == data.get("check")), None)
            if slot is None or slot["status"] != "done":
                return
            active = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            await db.update_slot(draft["id"], slot["rank"], status="waiting", picks="[]", picked_at=None,
                                 picked_by=None, qoda=None)
            if active is not None:                              # wer gerade dran ist, wartet (Frist neu beim Zug)
                await db.update_slot(draft["id"], active["rank"], status="waiting", deadline=None, remind_at=None)
        if active is not None:
            await self._close_turn_message(guild, active)
        await self._admin(guild, t("draft_log_qlost_repick", user=user, tag=slot["tag"]))
        await self.say(guild, "draft_qlost_repick", tag=slot["tag"])
        await self.write_sheet(draft["id"])
        await self.next_turn(guild, draft["id"])

    async def restart_by_admin(self, guild: discord.Guild, draft: dict) -> bool:
        """„Restart Draft“ auf der 4.2-Karte: Neustart wie nach einer angenommenen Senats-Abstimmung (gleiche Regeln:
        nicht nach dem Season-Start, Ranking-Datensatz bleibt)."""
        async with self.lock:
            fresh = await db.get_draft(draft["id"])
            if fresh is None or fresh["status"] not in ("qoda", "running", "paused"):
                return False
            await db.update_draft(draft["id"], restart_vote_id=None, restart_handled=0)
        return await self.handle_restart_vote(guild, self._admin_restart_vote(draft["id"]), admin=True)

    @staticmethod
    def _admin_restart_vote(draft_id: int) -> dict:
        """Neustart durch Admins (4.2-Karte) - wie eine angenommene Abstimmung ohne Abstimmungs-ID."""
        from bot401 import votes as vt
        return {"id": None, "draft_restart_id": draft_id, "status": "done", "result": json.dumps({"tag": vt.TAG_PASSED})}

    async def _on_dissolved_detected(self, guild: discord.Guild, draft: dict, init_rank: int):
        """Phase 2 (b3): löst eine erkannte aufgelöste Allianz im laufenden Draft automatisch auf."""
        await self.apply_dissolution(guild, draft["id"], init_rank)

    async def apply_dissolution(self, guild: discord.Guild, draft_id: int, init_rank: int) -> bool:
        """Paket 4 (4.1): aufgelöste Allianz im Draft (qoda/running). Ihr Platz entfällt, alle darunter rücken eine
        Position auf; eine neue Gebietszahl bekommen nur Allianzen, die noch nicht gewählt haben. Hatte sie gewählt,
        werden ihre Gebiete frei; war sie am Zug, geht es weiter. Ändert sich die Zahl der Allianz am Zug, kommt ihre
        Zugkarte neu (Frist bleibt). Nur Änderungen (amend) mit dieser Allianz werden geschlossen. Qoda-Halter: 4.2."""
        if not AUTO_HEALTH_ACTIONS:
            return False
        async with self.lock:
            draft = await db.get_draft(draft_id)
            if draft is None or draft["status"] not in ("qoda", "running"):
                return False
            snap = (await db.draft_snapshot(draft_id)).get(init_rank)
            if snap is None:
                return False
            slots = await db.draft_slots(draft_id)
            slot = next((s for s in slots if s["tag"] == snap["tag"]), None)
            if slot is None or slot["status"] not in ("waiting", "active", "done"):
                return False
            qinfo = await self._qoda_lost_locked(draft, slots, slot)
            lost = await self._drop_slot_locked(draft, slots, slot, init_rank, "dissolved")
        await self._after_drop(guild, draft, lost, "dissolved")
        if qinfo is not None:
            await self._after_qoda_lost(guild, draft, qinfo, "dissolved")
        return True

    async def _drop_slot_locked(self, draft: dict, slots: List[dict], slot: dict, init_rank: Optional[int],
                                status: str) -> dict:
        """Unter self.lock: Platz entfällt (4.1) - sichern (restore), Status setzen, Aufrücken mit neuen Zahlen für
        die, die noch nicht gewählt haben; Amends mit der Allianz schließen. -> Angaben für _after_drop."""
        draft_id = draft["id"]
        prev_status, freed = slot["status"], (picks_of(slot) if slot["status"] == "done" else [])
        if init_rank is not None:
            ahead = ahead_set(slots, slot, pos(slot), ghost_aheads(slots, await db.draft_snapshot(draft_id)))
            await db.update_slot_identity(draft_id, init_rank, prev_status=prev_status, prev_picks=slot["picks"] or "[]",
                                          prev_position=pos(slot), prev_ahead=json.dumps(ahead),
                                          action_applied_at=time.time())
        await db.update_slot(draft_id, slot["rank"], status=status, picks="[]", deadline=None, remind_at=None)
        bands = (await self.draft_values(draft))["bands"]
        top = max((pos(s) for s in slots), default=0)
        changed = await db.shift_up(draft_id, slot["rank"], {p: band_count(bands, p) for p in range(1, top + 1)})
        amends = await self._cancel_pending_amends(draft_id, tags={slot["tag"]})
        fresh = await db.draft_slots(draft_id)
        active = next((s for s in fresh if s["status"] == "active"), None)
        return {"slot": slot, "prev": prev_status, "freed": freed, "amends": amends,
                "repost": active if active is not None and active["rank"] in changed else None,
                "counts": [s for s in fresh if s["rank"] in changed and s["status"] in ("waiting", "active")]}

    async def _after_drop(self, guild: discord.Guild, draft: dict, lost: dict, why: str, into: str = ""):
        """Außerhalb von self.lock: Meldungen, Karten, Sheet und nächster Zug nach einem Wegfall (4.1).
        into: bei einer Fusion die bleibende Allianz."""
        slot, draft_id = lost["slot"], draft["id"]
        await self._finish_cancelled_amends(guild, draft_id, lost["amends"], f"draft_amend_reason_{why}")
        if lost["prev"] == "active":
            await self._close_turn_message(guild, slot)
        fresh_slots = await db.draft_slots(draft_id)
        counts = ", ".join(f"[{s['tag']}] {s['count']}" for s in lost["counts"])
        more = (lambda lang: "\n" + tl(lang, "draft_dropped_counts", counts=counts)) if counts else (lambda lang: "")
        if lost["freed"] and self.map is not None:
            names = self.map.names(lost["freed"])
            await self.post(guild, lambda lang: (tl(lang, f"draft_{why}_freed", tag=slot["tag"], rank=pos(slot),
                                                    names=names, into=into) + more(lang), None),
                            image=await self.image(fresh_slots, title=f"Season {draft['season']}"))
        else:
            await self.post(guild, lambda lang: (tl(lang, f"draft_{why}_skipped", tag=slot["tag"], rank=pos(slot),
                                                    into=into) + more(lang), None))
        if lost["repost"] is not None:                      # [A]: Zahl am Zug geändert - Karte neu, Frist bleibt
            await self._close_turn_message(guild, lost["repost"])
            fresh = next((s for s in fresh_slots if s["rank"] == lost["repost"]["rank"]), None)
            if fresh is not None and fresh["status"] == "active":
                await self.post_turn(guild, await db.get_draft(draft_id), fresh, fresh_slots,
                                     note=("draft_turn_count_changed", {"count": fresh["count"]}))
        await self.write_sheet(draft_id)
        await self._admin(guild, t(f"draft_log_{why}_drop", tag=slot["tag"], rank=pos(slot), prev=lost["prev"], into=into)
                          + (f"\n{t('draft_dropped_counts', counts=counts)}" if counts else ""))
        # Review R17 M5 (Z55): Hilfe-/Prüfkarten der weggefallenen Allianz sind überholt (ihr Pausengrund entfällt)
        own_cards = [c for kind in HELP_CARD_KINDS for c in await db.open_cards(guild.id, draft_id, kind)
                     if c["ref"] == str(slot["rank"])]
        if lost["prev"] == "active" or own_cards:
            await self.outdate_turn_cards(guild, draft_id, why)
        if lost["prev"] == "active":
            await self.next_turn(guild, draft_id)

    @app_commands.command(name="restore", description="Undo an automatic dissolution (false alarm) if no territories conflict")
    @app_commands.describe(tag="Alliance tag to restore")
    async def restore(self, interaction: discord.Interaction, tag: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(await self.restore_slot(interaction.guild, tag, interaction.user),
                                        ephemeral=True)

    async def restore_slot(self, guild: discord.Guild, tag: str, user: discord.abc.User) -> str:
        """Weggefallenen Platz (aufgelöst, fusioniert, ausgeschlossen) zurückholen -> Antworttext. Nur solange kein
        Aufgerückter gewählt hat und keine Gebiete kollidieren (4.1); ein Ausschluss (W7) verschwindet aus der Liste."""
        want = tag.strip().strip("[]").upper()
        need_turn = False
        restored_status = ""
        restored_rank = 0
        restored_tag = ""
        was_excluded = False
        turn_back = None
        claim_back: Optional[Tuple[str, Optional[float]]] = None
        claim_stays_lost = False
        async with self.lock:
            draft = await db.current_draft(guild.id)
            if draft is None or draft["status"] not in ("qoda", "running", "paused"):
                return t("draft_restore_not_running")
            slots = await db.draft_slots(draft["id"])
            slot = next((s for s in slots if s["tag"].upper() == want
                         and s["status"] in ("dissolved", "merged", "excluded")), None)
            if slot is None:
                return t("draft_restore_not_found", tag=want)
            was_excluded = slot["status"] == "excluded"
            snaps = await db.draft_snapshot(draft["id"])
            snap_entry = next(((r, s) for r, s in snaps.items() if s["tag"].upper() == want), None)
            prev_status = (snap_entry[1].get("prev_status") if snap_entry else None) or "waiting"
            prev_picks = json.loads((snap_entry[1].get("prev_picks") if snap_entry else None) or "[]")
            prev_pos = (snap_entry[1].get("prev_position") if snap_entry else None) or pos(slot)
            try:
                ahead = json.loads(snap_entry[1]["prev_ahead"]) if snap_entry and snap_entry[1].get("prev_ahead") else None
            except (TypeError, ValueError):
                ahead = None
            prev_pos = restore_position(slots, slot, ahead, prev_pos)       # Review R17 M3
            applied = (snap_entry[1].get("action_applied_at") if snap_entry else None) or 0
            # Paket 4.1 [N]: rückgängig nur, solange kein Aufgerückter gewählt hat - sonst Admin-Entscheidung
            moved_picked = [s["tag"] for s in slots if s["rank"] != slot["rank"] and pos(s) >= prev_pos
                            and s["status"] == "done" and (s.get("picked_at") or 0) > applied]
            if moved_picked:
                return t("draft_restore_moved_picked", tag=slot["tag"], tags=", ".join(f"[{x}]" for x in moved_picked))
            if prev_status == "done" and prev_picks:
                conflicts = sorted(set(prev_picks) & taken_by(slots))
                if conflicts:
                    names = self.map.names(conflicts) if self.map is not None else ", ".join(conflicts)
                    return t("draft_restore_conflict", tag=slot["tag"], names=names)
                restored_status = "done"
            else:
                restored_status = "waiting"
                need_turn = draft["status"] == "running" and not any(s["status"] == "active" for s in slots)
            bands = (await self.draft_values(draft))["bands"]
            top = max((pos(s) for s in slots), default=0) + 1
            changed = await db.shift_down(draft["id"], slot["rank"], prev_pos, restored_status,
                                          json.dumps(prev_picks) if restored_status == "done" else "[]",
                                          {p: band_count(bands, p) for p in range(1, top + 1)})
            active = next((s for s in slots if s["status"] == "active"), None)
            repost = active if active is not None and active["rank"] in changed else None   # Review R17 M4
            if restored_status == "waiting":
                await db.update_slot(draft["id"], slot["rank"], count=band_count(bands, prev_pos))
                if active is not None and pos(active) >= prev_pos:
                    # R17-2 [N]: die Zurückgeholte steht wieder vorn und bekommt den Zug sofort; die Aktive wartet
                    # wieder und wählt danach mit ihrer Restzeit
                    now = time.time()
                    left = draft.get("paused_left") if draft["status"] == "paused" and draft.get("paused_left") \
                        else (active.get("deadline") or now) - now
                    await db.update_slot(draft["id"], active["rank"], status="waiting", deadline=None, remind_at=None,
                                         submitted_at=None, submitted_json=None,
                                         resume_left=max(db.MIN_RESUME_LEFT, float(left)))   # R18-13: mind. 1 h
                    turn_back, repost = active, None
                    need_turn = draft["status"] == "running"
            side = "a" if slot["tag"] == draft.get("qoda_a") else "b" if slot["tag"] == draft.get("qoda_b") else None
            if side and draft.get(f"{side}_choice") == "lost":
                qoda_phase = draft["status"] == "qoda" or (draft["status"] == "paused"
                                                            and draft.get("paused_from") == "qoda")
                if qoda_phase:              # R17-4 [N]: Anspruch zurück, solange die Qoda-Phase läuft - neu fragen
                    hours = float((await self.draft_values(draft)).get("hours") or self.hours())
                    if draft["status"] == "qoda":
                        deadline = time.time() + hours * HOUR
                        await db.update_draft(draft["id"], **{f"{side}_choice": "pending"}, qoda_force_at=deadline)
                    else:
                        deadline = None
                        await db.update_draft(draft["id"], **{f"{side}_choice": "pending"}, paused_force=hours * HOUR)
                    claim_back = (side, deadline)
                else:
                    claim_stays_lost = True
            if snap_entry is not None:
                await db.update_slot_identity(draft["id"], snap_entry[0], prev_status=None, prev_picks=None,
                                              missing_since=None, missing_obs=0, dissolve_alerted_at=None,
                                              merge_alerted_tag=None, merge_event_json=None, action_applied_at=None,
                                              present_since=None, present_obs=0, restore_hint_at=None,
                                              prev_ahead=None)
            restored_rank, restored_tag = prev_pos, slot["tag"]
        if was_excluded and draft.get("ranking_id"):          # W7: Ausschluss zurückgenommen
            await self._unset_excluded(await db.get_ranking(draft["ranking_id"]), restored_tag)
        await self.write_sheet(draft["id"])
        await self._admin(guild, t("draft_log_restored", user=user.mention, tag=restored_tag,
                                   rank=restored_rank, status=restored_status))
        if turn_back is not None:
            await self._close_turn_message(guild, turn_back)
            await self.outdate_turn_cards(guild, draft["id"], "restore")
            await self.say(guild, "draft_restore_turn_back", tag=restored_tag, rank=restored_rank,
                           other=turn_back["tag"])
        if claim_back is not None:
            side, deadline = claim_back
            if deadline is not None:
                await self.schedule_qoda_reminders(guild, draft["id"], time.time(), deadline)
            await self.say(guild, "draft_qoda_restored", tag=restored_tag,
                           when=f"<t:{int(deadline)}:F>" if deadline else "–",
                           notify=await self.first_ping(guild, restored_tag))
            await self._admin(guild, t("draft_log_restore_qoda_back", tag=restored_tag, side=side.upper()))
            await self.refresh_qoda_history(guild, await db.get_draft(draft["id"]))
        elif claim_stays_lost:
            await self._admin(guild, t("draft_log_restore_qoda_lost", tag=restored_tag))
        if repost is not None:                              # wie beim Wegfall: Zahl am Zug geändert - Karte neu
            fresh_slots = await db.draft_slots(draft["id"])
            fresh = next((s for s in fresh_slots if s["rank"] == repost["rank"]), None)
            if fresh is not None and fresh["status"] == "active":
                await self._close_turn_message(guild, repost)
                await self.post_turn(guild, await db.get_draft(draft["id"]), fresh, fresh_slots,
                                     note=("draft_turn_count_changed", {"count": fresh["count"]}))
        if need_turn:
            await self.next_turn(guild, draft["id"])
        return t("draft_restore_done", tag=restored_tag, rank=restored_rank, status=restored_status)

    async def _on_merge_detected(self, guild: discord.Guild, draft: dict, event: dict):
        """Phase 2 (b4): handelt bei erkannter Fusion im laufenden Draft (B -> A sowie A + B -> C)."""
        if event["kind"] == "into_draft":
            await self.apply_merge(guild, draft["id"], keep_init_rank=event["dst_rank"],
                                   drop_init_rank=event["src_rank"])
        elif event["kind"] == "into_new":
            sources = sorted(event["sources"], key=lambda x: x[0])   # kleinster Rang = ranghöchste Allianz (A)
            if len(sources) < 2:
                return
            keep_rank = sources[0][0]
            for idx, (drop_rank, _drop_tag, _ratio) in enumerate(sources[1:]):
                await self.apply_merge(
                    guild, draft["id"], keep_init_rank=keep_rank, drop_init_rank=drop_rank,
                    new_tag=event["target_tag"] if idx == 0 else None,
                    new_stfc_id=event["target_id"] if idx == 0 else None,
                )

    async def _cancel_pending_merges(self, draft_id: int) -> List[dict]:
        """Unter self.lock: alle offenen Fusions-Auswahlkarten dieses Drafts schließen."""
        closed = []
        for ch in await db.pending_merge_choices(draft_id):
            if await db.update_merge_choice(ch["id"], only_if={"status": "pending"},
                                            status="cancelled", decided_at=time.time()):
                fresh = await db.get_merge_choice(ch["id"])
                if fresh is not None:
                    closed.append(fresh)
        return closed

    # ---------- Kartenregister (Stufe 2) ----------
    # kind -> Name der Methode, die eine Karte (neu) postet: (guild, card) -> msg
    CARD_POSTERS: Dict[str, str] = {"start_unchecked": "_post_unchecked_card", "start_late": "_post_late_card",
                                    "merge_new": "_post_merge_new_card", "tag_conflict": "_post_tag_conflict_card",
                                    "start_missing": "_post_start_missing_card", "shrink": "_post_shrink_card",
                                    "held_gone": "_post_held_gone_card",
                                    "qoda_lost": "_post_qoda_lost_card", "qoda_undo": "_post_qoda_undo_card",
                                    "qoda_nocontact": "_post_qoda_undo_card", "help": "_post_help_card",
                                    "unknown_check": "_post_check_card", "turn_nocontact": "_post_nocontact_card",
                                    "roe_rename": "_post_rename_card", "roe_revoke": "_post_rename_card"}

    async def _post_rename_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        """Paket 5: RoE-Karten (c1/c3) gehören zu RenameCog - das Register postet sie nur nach."""
        cog = self.bot.get_cog("RenameCog")
        return await cog.render_card(guild, card) if cog is not None else None

    async def close_all_cards(self, guild: discord.Guild, draft_id: int, reason: str):
        """cancel/restart/finish: alle offenen Register-Karten des Drafts schließen und ihre Knöpfe entfernen; die
        Erinnerungen des Drafts (Erinnerungshelfer 5.4) enden mit."""
        for rem in await db.cancel_reminders(draft_id=draft_id):   # Review R11 L7: Erinnerungen löschen wie 6.2
            for channel_id, message_id in rem.get("messages") or []:
                channel = guild.get_channel(channel_id)
                if channel is not None:
                    try:
                        await channel.get_partial_message(message_id).delete()
                    except discord.HTTPException:
                        pass
        for card in await db.close_draft_cards(draft_id, reason):
            await self._strip_card(guild, card)
        await self._strip_qoda_question(guild, await db.get_draft(draft_id))

    async def _strip_card(self, guild: discord.Guild, card: dict):
        channel = guild.get_channel(card["channel_id"]) if card.get("channel_id") else None
        if channel is None or not card.get("message_id"):
            return
        try:
            await channel.get_partial_message(card["message_id"]).edit(view=None)
        except discord.HTTPException:
            pass

    async def move_admin_cards(self, guild: discord.Guild, old_id: Optional[int], new_id: int) -> int:
        """Paket 7 / Z31: Admin-Kanal gewechselt - offene Register-Karten neu posten (ihr Poster nimmt den neuen
        Kanal), Qoda- und Cache-Karte als Kopie mit denselben Knöpfen in den neuen Kanal. Neue Karte erst speichern
        (only_if: nicht gerade angeklickt), alte in die Aufräumliste. -> Zahl umgezogener Karten."""
        if not old_id:
            return 0
        moved = 0
        for card in await db.open_cards(guild.id):
            if card.get("channel_id") != old_id or not card.get("message_id"):
                continue
            if await self.post_registered_card(guild, card):
                fresh = await db.get_card(card["id"])
                if fresh and fresh.get("channel_id") != old_id:
                    await db.add_cleanup(guild.id, old_id, card["message_id"], "admin_card")
                    moved += 1
        old, new = guild.get_channel(old_id), guild.get_channel(new_id)
        if old is None or new is None:
            return moved
        for row in await db.open_rankings(guild.id):
            for field, buttons in (("card_message_id", lambda r: [RankQodaButton(r["id"])]),
                                   ("cache_offer_id", lambda r: [RankCacheButton("use", r["id"], ""),
                                                                 RankCacheButton("wait", r["id"])])):
                mid = row.get(field)
                if not mid:
                    continue
                try:
                    msg = await old.fetch_message(mid)
                except discord.HTTPException as exc:
                    log.info("Admin-Karte %s nicht lesbar: %s", mid, exc)
                    continue
                view = discord.ui.View(timeout=None)
                for item in buttons(row):
                    view.add_item(item)
                if msg.components:                          # Beschriftungen wie auf der alten Karte (Zeitstempel)
                    labels = [c.label for comp in msg.components for c in getattr(comp, "children", [])]
                    for item, label in zip(view.children, labels):
                        if label:
                            getattr(item, "item", item).label = label
                try:
                    copy = await new.send(content=msg.content or None, embeds=msg.embeds, view=view)
                except discord.HTTPException as exc:
                    log.warning("Admin-Karte %s nicht umgezogen: %s", mid, exc)
                    continue
                if await db.update_ranking(row["id"], only_if={field: mid}, **{field: copy.id}):
                    await db.add_cleanup(guild.id, old_id, mid, "admin_card")
                    moved += 1
                else:                                       # inzwischen beantwortet - die Kopie bleibt ohne Knöpfe
                    try:
                        await copy.delete()
                    except discord.HTTPException:
                        pass
        return moved

    async def post_registered_card(self, guild: discord.Guild, card: dict) -> bool:
        """Karte aus dem Register posten (nach dem Anlegen oder durch recover, wenn message_id fehlt)."""
        poster = getattr(self, self.CARD_POSTERS.get(card["kind"], ""), None)
        if poster is None:
            log.warning("Kartenregister: keine Darstellung für %s (#%s)", card["kind"], card["id"])
            return False
        message = await poster(guild, card)
        if message is None:
            return False
        if not await db.update_card(card["id"], channel_id=message.channel.id, message_id=message.id):
            # Review R13 N1 (Opus): währenddessen geschlossen (z. B. /draft cancel) - keine Knöpfe stehen lassen
            await db.update_card(card["id"], only_open=False, channel_id=message.channel.id, message_id=message.id)
            try:
                await message.edit(view=None)
            except discord.HTTPException:
                pass
            return False
        return True

    async def card_still_valid(self, card_id: int, draft_id: Optional[int], revision: Optional[int] = None,
                               statuses: Tuple[str, ...] = ("qoda", "running", "paused")) -> Optional[str]:
        """Jede Karten-Aktion: Karte offen, Draft im passenden Status und (falls angegeben) Brett-Revision gleich?
        Rückgabe None = gültig, sonst ein Textschlüssel für die ephemere Antwort."""
        card = await db.get_card(card_id)
        if card is None or card["status"] != "open":
            return "card_closed"
        if draft_id is not None:
            draft = await db.get_draft(draft_id)
            if draft is None or draft["status"] not in statuses:
                return "card_closed"
            if revision is not None and draft["revision"] != revision:
                return "card_state_changed"
        return None

    async def _close_merge_cards(self, guild: discord.Guild, choices: List[dict]):
        if not choices:
            return
        channel = _channel(guild, await db.get_config(guild.id), "territory")
        if channel is None:
            return
        for ch in choices:
            if ch.get("message_id"):
                try:
                    await channel.get_partial_message(ch["message_id"]).edit(view=None)
                except discord.HTTPException:
                    pass

    async def _post_merge_choice_card(self, guild: discord.Guild, draft: dict, choice: dict):
        """Postet die 24-h-Auswahlkarte im Draft-Kanal (Ping an Admiral + Territory von A) und speichert message_id."""
        slots = await db.draft_slots(draft["id"])
        keep_slot = next((s for s in slots if s["rank"] == choice["keep_rank"]), None)
        drop_slot = next((s for s in slots if s["rank"] == choice["drop_rank"]), None)
        if keep_slot is None or drop_slot is None:
            return
        keep_names = self.map.names(picks_of(keep_slot)) if self.map else ", ".join(picks_of(keep_slot))
        drop_names = self.map.names(picks_of(drop_slot)) if self.map else ", ".join(picks_of(drop_slot))
        territory, admiral, _vice = await self.contact_groups(guild, choice["keep_tag"])
        ping = list(dict.fromkeys(admiral + territory))
        view = discord.ui.View(timeout=None)
        view.add_item(MergeChoiceButton("a", choice["id"], choice["keep_tag"]))
        if choice.get("qoda") or not self._merge_b_blocked(draft, slots, choice):   # 4.3 [A]; R17-1b: beide
            view.add_item(MergeChoiceButton("b", choice["id"], choice["drop_tag"]))
        when = f"<t:{int(choice['deadline'])}:F>"
        rel = f"<t:{int(choice['deadline'])}:R>"
        text_key = "draft_merge_choice_qoda_text" if choice.get("qoda") else "draft_merge_choice_text"

        def build(lang):
            embed = discord.Embed(
                title=tl(lang, "draft_merge_choice_title", drop=choice["drop_tag"], keep=choice["keep_tag"]),
                description=tl(lang, text_key, keep=choice["keep_tag"], drop=choice["drop_tag"],
                               when=when, rel=rel, keep_names=keep_names or "–", drop_names=drop_names or "–")[:4000],
                color=discord.Color.orange(),
            )
            return " ".join(f"<@{u}>" for u in ping) or f"[{choice['keep_tag']}]", embed

        msg = await self.post(guild, build, view=view, ping=ping)
        if msg is not None:
            await db.update_merge_choice(choice["id"], message_id=msg.id)

    async def apply_merge(self, guild: discord.Guild, draft_id: int, keep_init_rank: int, drop_init_rank: int,
                          new_tag: Optional[str] = None, new_stfc_id: Optional[int] = None) -> str:
        """Paket 4.3: Y (drop) geht in X (keep) auf, bzw. X + Y -> neue Allianz Z (Z übernimmt X's Zeile). Die
        bleibende Allianz bekommt immer den höheren der beiden Plätze; der andere entfällt, die darunter rücken auf
        (Dazwischenliegende rutschen nie ab). Beide gewählt -> 24-h-Karte „eigener oder Y's Satz“ (Standard eigener);
        nur Y gewählt -> Y's Gebiete frei; nur X gewählt -> X behält Wahl und Zahl; keiner -> X wählt später auf dem
        höheren Platz mit dessen Zahl. Qoda: Y Halter -> 4.2; beide Halter -> bleibende Allianz wird A, B zählt als
        weggefallen (keine 24-h-Karte). -> 'merged' | 'choice' | 'skipped'."""
        if not AUTO_HEALTH_ACTIONS:
            return "skipped"
        contacts_x = contacts_y = None
        async with self.lock:
            draft = await db.get_draft(draft_id)
            if draft is None or draft["status"] not in ("qoda", "running"):
                return "skipped"
            snaps = await db.draft_snapshot(draft_id)
            keep_snap, drop_snap = snaps.get(keep_init_rank), snaps.get(drop_init_rank)
            if keep_snap is None or drop_snap is None:
                return "skipped"
            slots = await db.draft_slots(draft_id)
            keep_slot = next((s for s in slots if s["tag"] == keep_snap["tag"]), None)
            drop_slot = next((s for s in slots if s["tag"] == drop_snap["tag"]), None)
            if keep_slot is None or drop_slot is None or drop_slot["status"] not in ("waiting", "active", "done") \
                    or keep_slot["status"] not in ("waiting", "active", "done"):
                return "skipped"
            if new_tag and new_tag != keep_slot["tag"] and new_tag not in (self.sheet.alliances if self.sheet else {}):
                contacts_x = await self.contact_groups(guild, keep_slot["tag"])      # V2: vor dem Umbenennen
                contacts_y = await self.contact_groups(guild, drop_slot["tag"])
            holders_now = {draft.get("qoda_a"), draft.get("qoda_b")} - {None}
            both_holders = {keep_slot["tag"], drop_slot["tag"]} <= holders_now and len(holders_now) == 2
            qinfo = None
            reask = qoda_card = False
            if both_holders and draft["status"] == "qoda":
                # R17-1a [N]: Qoda-Neuwahl - die Bleibende bleibt A und wird neu gefragt, die nächste berechtigte
                # wird B (nach dem Lock bestimmt), beide mit neuer Frist
                await db.update_draft(draft_id, qoda_a=keep_slot["tag"], qoda_b=None, a_choice="pending",
                                      b_choice="pending", qoda_start_at=None)
                draft = await db.get_draft(draft_id)
                reask = True
            elif both_holders and keep_slot["status"] == "done" and drop_slot["status"] == "done" \
                    and drop_slot["tag"] == draft.get("qoda_a"):
                # R17-1b [N]: A geht in B auf, beide haben gewählt - Pause, Karte „eigener Satz oder A's Satz“
                await db.pause_draft(draft_id, "qoda_merge")
                qoda_card = True
            elif both_holders:                                  # V3: bleibende Allianz bekommt die Rolle von A
                a_choice = draft["a_choice"]
                if keep_slot["tag"] == draft["qoda_b"]:
                    await db.update_draft(draft_id, qoda_a=keep_slot["tag"], qoda_b=drop_slot["tag"],
                                          a_choice=draft["a_choice"], b_choice=draft["b_choice"])
                draft = await db.get_draft(draft_id)
                qinfo = await self._qoda_lost_locked(draft, slots, dict(drop_slot))
                if keep_slot["qoda"] in ("A", "B") and a_choice == "keep":
                    await db.update_slot(draft_id, keep_slot["rank"], qoda="solo" if keep_slot["status"] != "done"
                                         else keep_slot["qoda"])
            elif drop_slot["tag"] in holders_now:               # Y war Qoda-Halter -> 4.2
                qinfo = await self._qoda_lost_locked(draft, slots, drop_slot)
            # Plätze: X auf den höheren Platz; Y's Zeile bekommt X's alten Platz und entfällt dann (4.1-Aufrücken)
            hi, lo = min(pos(keep_slot), pos(drop_slot)), max(pos(keep_slot), pos(drop_slot))
            if pos(drop_slot) < pos(keep_slot):
                await db.update_slot(draft_id, keep_slot["rank"], position=hi)
                await db.update_slot(draft_id, drop_slot["rank"], position=lo)
            bands = (await self.draft_values(draft))["bands"]
            if keep_slot["status"] != "done":                  # noch nicht gewählt: Zahl des höheren Platzes
                await db.update_slot(draft_id, keep_slot["rank"], count=band_count(bands, hi))
            keep_tag = keep_slot["tag"]
            if new_tag and new_tag != keep_tag:
                await db.update_slot(draft_id, keep_slot["rank"], tag=new_tag)
                upd = {"tag": new_tag, **({"stfc_id": new_stfc_id} if new_stfc_id is not None else {})}
                await db.update_slot_identity(draft_id, keep_init_rank, **upd)
                draft = await db.get_draft(draft_id)
                for side in ("a", "b"):                         # Z übernimmt X's Qoda-Rolle
                    if draft.get(f"qoda_{side}") == keep_tag:
                        await db.update_draft(draft_id, **{f"qoda_{side}": new_tag})
                if contacts_x is not None:
                    merged = {k: list(dict.fromkeys(a + b)) for k, a, b in zip(
                        ("territory", "admiral", "vice"), contacts_x, contacts_y)}
                    await db.update_slot(draft_id, keep_slot["rank"], contacts=json.dumps(merged))
                keep_tag = new_tag
            choice_id = None
            fresh_drop = next(s for s in await db.draft_slots(draft_id) if s["rank"] == drop_slot["rank"])
            if keep_slot["status"] == "done" and drop_slot["status"] == "done" and (not both_holders or qoda_card):
                hours = float((await self.draft_values(draft)).get("hours") or self.hours())
                choice_id = await db.create_merge_choice(
                    draft_id, keep_slot["rank"], drop_slot["rank"], keep_tag, drop_slot["tag"],
                    time.time() + (hours * HOUR if qoda_card else MERGE_CHOICE_AFTER))   # R17-1b: eine Zugzeit
                if choice_id is None:
                    if qoda_card:
                        await db.unpause_draft(draft_id, ["qoda_merge"])
                    return "skipped"
                if qoda_card:
                    await db.update_merge_choice(choice_id, qoda=1)
                cur_slots = await db.draft_slots(draft_id)
                ahead = ahead_set(cur_slots, fresh_drop, lo, ghost_aheads(cur_slots, await db.draft_snapshot(draft_id)))
                await db.update_slot_identity(draft_id, drop_init_rank, prev_status="done",
                                              prev_picks=drop_slot["picks"] or "[]", prev_position=lo,
                                              prev_ahead=json.dumps(ahead), action_applied_at=time.time())
                # Y's Platz entfällt sofort (Aufrücken); Y bleibt „done“, damit seine Gebiete bis zur Wahl belegt sind
                await db.shift_up(draft_id, drop_slot["rank"],
                                  {p: band_count(bands, p) for p in range(1, max(pos(s) for s in slots) + 1)})
                lost = None
            else:
                lost = await self._drop_slot_locked(draft, await db.draft_slots(draft_id), fresh_drop,
                                                    drop_init_rank, "merged")
        if contacts_x is not None:
            await self._admin(guild, t("draft_log_merge_unverified", new=keep_tag, x=keep_slot["tag"],
                                       y=drop_slot["tag"]), ping=True)
        if choice_id is not None:
            choice = await db.get_merge_choice(choice_id)
            if choice is not None:
                await self._post_merge_choice_card(guild, draft, choice)
            if qoda_card:
                await self.say(guild, "draft_merge_qoda_paused", drop=drop_slot["tag"], keep=keep_tag)
            await self._admin(guild, t("draft_log_merged_applied", drop=drop_slot["tag"], drop_rank=lo,
                                       keep=keep_tag, keep_rank=hi,
                                       outcome="Qoda choice card posted, draft paused" if qoda_card
                                       else "24h choice card posted"))
            await self.write_sheet(draft_id)
            return "choice"
        await self._after_drop(guild, draft, lost, "merged", into=keep_tag)
        if qinfo is not None:
            await self._after_qoda_lost(guild, draft, qinfo, "merged")
        if reask:
            await self.reask_qoda_after_merge(guild, draft_id, drop_slot["tag"])
        return "merged"

    async def reask_qoda_after_merge(self, guild: discord.Guild, draft_id: int, gone: str):
        """R17-1a [N]: Die beiden Qoda-Halter sind in der Qoda-Phase fusioniert. Die Bleibende ist A (Antwort offen),
        die nächste berechtigte Allianz (Rotation 3, wie beim Start) wird B; beide werden neu gefragt."""
        draft = await db.get_draft(draft_id)
        if draft is None or draft["status"] != "qoda":
            return
        slots = await db.draft_slots(draft_id)
        live = [s["tag"] for s in slots if s["status"] not in GONE]
        new_b = None
        try:
            history = await self.qoda_history()
            top = int((await self.draft_values(draft)).get("qoda_top") or 6)
            pa, pb = sheets.qoda_proposal(history, [x for x in live if x != draft["qoda_a"]], top)
            new_b = next((x for x in (pa, pb) if x and x != draft["qoda_a"]), None)
        except Exception:  # noqa: BLE001 - ohne Historie keine Rotation: Admins entscheiden
            log.exception("Nächste berechtigte Qoda-Allianz nicht bestimmbar")
        await db.update_draft(draft_id, qoda_b=new_b, b_choice="pending" if new_b else "pass")
        for card in await db.open_cards(guild.id, draft_id):
            if card["kind"] in ("qoda_undo", "qoda_nocontact") and await db.close_card(card["id"], "merged"):
                await self._strip_card(guild, card)
        await self._strip_qoda_question(guild, draft)
        draft = await db.get_draft(draft_id)
        await self.say(guild, "draft_qoda_reasked", tag=gone, a=draft["qoda_a"], b=draft["qoda_b"] or "–")
        await self._admin(guild, t("draft_log_qoda_reasked", tag=gone, a=draft["qoda_a"], b=draft["qoda_b"] or "–"),
                          ping=new_b is None)
        await self.ask_qoda(guild, await db.get_config(guild.id), draft)
        await self.refresh_qoda_history(guild, await db.get_draft(draft_id))

    async def merge_choice_click(self, interaction: discord.Interaction, choice_id: int, pick: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        choice = await db.get_merge_choice(choice_id)
        if choice is None or choice["status"] != "pending":
            await interaction.followup.send(t("draft_merge_choice_closed"), ephemeral=True)
            return
        draft = await db.get_draft(choice["draft_id"])
        if draft is not None and draft["status"] == "paused" and not _qoda_merge_pause(draft, choice):
            await interaction.followup.send(t("draft_merge_choice_paused"), ephemeral=True)   # 4.3 [A]
            return
        if not await self.may_act(interaction.user, choice["keep_tag"]):
            await interaction.followup.send(t("draft_merge_choice_not_yours", tag=choice["keep_tag"]), ephemeral=True)
            return
        if pick == "b" and draft is not None and not choice.get("qoda") and \
                self._merge_b_blocked(draft, await db.draft_slots(draft["id"]), choice):
            await interaction.followup.send(t("draft_merge_choice_no_qoda", keep=choice["keep_tag"],
                                              drop=choice["drop_tag"]), ephemeral=True)
            return
        kept_names = await self.resolve_merge_choice(interaction.guild, choice_id, pick, actor=interaction.user)
        if kept_names is None:
            await interaction.followup.send(t("draft_merge_choice_closed"), ephemeral=True)
            return
        await interaction.followup.send(
            t("draft_merge_choice_done", keep=choice["keep_tag"], names=kept_names or "–"), ephemeral=True)

    def _merge_b_blocked(self, draft: dict, slots: List[dict], choice: dict) -> bool:
        """4.3 [A]: Ist X Qoda-Halter mit Claim, ist „Y's Satz“ ohne die Qoda-Gebiete gesperrt (8.2)."""
        keep = next((s for s in slots if s["rank"] == choice["keep_rank"]), None)
        drop = next((s for s in slots if s["rank"] == choice["drop_rank"]), None)
        if keep is None or drop is None or keep["tag"] not in holders(draft):
            return False
        return bool(qoda_dropped(self.map, slots, {keep["tag"]: picks_of(drop)}, draft=draft))

    async def resolve_merge_choice(self, guild: discord.Guild, choice_id: int, pick: str,
                                   actor: Optional[discord.abc.User] = None) -> Optional[str]:
        """Löst eine offene 24-h-Fusions-Auswahlkarte atomar auf (pick: 'a' | 'b' | 'timeout').
        2b: Triggert danach automatisch next_turn() -> finish(), falls alle Züge bereits abgeschlossen sind.
        2c: Verhindert stillen Qoda-Verlust von A bei pick == 'b'."""
        closed_amends: List[dict] = []
        choice = None
        draft = None
        kept_picks: List[str] = []
        freed_picks: List[str] = []
        final_status = ""
        qoda_block_slot = None
        maybe_finish = False
        async with self.lock:
            choice = await db.get_merge_choice(choice_id)
            if choice is None or choice["status"] != "pending":
                return None
            draft = await db.get_draft(choice["draft_id"])
            qoda_card = bool(choice.get("qoda"))
            if draft is not None and draft["status"] == "paused" and not _qoda_merge_pause(draft, choice):
                return None                                      # 4.3 [A]: Karte friert ein, nichts verwerfen
            if draft is None or draft["status"] not in ("qoda", "running", "paused"):
                await db.update_merge_choice(choice_id, only_if={"status": "pending"},
                                             status="cancelled", decided_at=time.time())
                return None
            slots = await db.draft_slots(draft["id"])
            keep_slot = next((s for s in slots if s["rank"] == choice["keep_rank"]), None)
            drop_slot = next((s for s in slots if s["rank"] == choice["drop_rank"]), None)
            if keep_slot is None or drop_slot is None:
                await db.update_merge_choice(choice_id, only_if={"status": "pending"},
                                             status="cancelled", decided_at=time.time())
                return None
            # R17-1b [N]: ohne Antwort gilt bei der Qoda-Karte A's Satz mit Qoda (Vorteil der Allianz)
            take_b = (pick == "b" or (qoda_card and pick == "timeout")) and drop_slot["status"] == "done"
            if (not qoda_card and take_b and keep_slot["tag"] in (draft.get("qoda_a"), draft.get("qoda_b"))
                    and qoda_dropped(self.map, slots, {keep_slot["tag"]: picks_of(drop_slot)}, draft=draft)):
                qoda_block_slot = keep_slot
            else:
                final_status = ("timeout_b" if pick == "timeout" else "kept_b") if take_b else \
                    ("timeout_a" if pick == "timeout" else "kept_a")
                if not await db.update_merge_choice(choice_id, only_if={"status": "pending"}, status=final_status,
                                                    decided_by=actor.id if actor else None, decided_at=time.time()):
                    return None
                if take_b:
                    kept_picks = picks_of(drop_slot)
                    freed_picks = picks_of(keep_slot)
                    kept_allowed = drop_slot.get("allowed") or band_count(
                        (await self.draft_values(draft))["bands"], pos(drop_slot))
                    await db.update_slot(draft["id"], keep_slot["rank"], status="done", picks=json.dumps(kept_picks),
                                         count=drop_slot["count"], allowed=kept_allowed)
                else:
                    kept_picks = picks_of(keep_slot)
                    freed_picks = picks_of(drop_slot)
                await db.update_slot(draft["id"], drop_slot["rank"], status="merged", picks="[]",
                                     deadline=None, remind_at=None)
                if qoda_card:                                   # R17-1b: Rollen nach der Wahl
                    if take_b:
                        await db.update_slot(draft["id"], keep_slot["rank"], qoda="A")
                        await db.update_draft(draft["id"], qoda_a=choice["keep_tag"], a_choice="keep",
                                              qoda_b=choice["drop_tag"], b_choice="lost")
                    else:
                        await db.update_draft(draft["id"], a_choice="lost")
                closed_amends = await self._cancel_pending_amends(draft["id"])
                after_slots = await db.draft_slots(draft["id"])
                maybe_finish = (not any(s["status"] in ("active", "waiting") for s in after_slots)
                                and not await db.pending_merge_choices(draft["id"]))
        if qoda_block_slot is not None:                # 4.3 [A]: X mit Claim - Y's Satz ohne Qoda gesperrt (8.2)
            return None

        await self._close_merge_cards(guild, [choice])
        await self._finish_cancelled_amends(guild, draft["id"], closed_amends, "draft_amend_reason_merged")
        kept_names = self.map.names(kept_picks) if self.map else ", ".join(kept_picks)
        freed_names = self.map.names(freed_picks) if self.map else ", ".join(freed_picks)
        key = ("draft_merge_resolved_b" if final_status == "kept_b"
               else "draft_merge_resolved_qoda_timeout" if final_status == "timeout_b"
               else "draft_merge_resolved_timeout" if final_status == "timeout_a" else "draft_merge_resolved_a")
        fresh_slots = await db.draft_slots(draft["id"])
        await self.post(
            guild,
            lambda lang: (tl(lang, key, drop=choice["drop_tag"], keep=choice["keep_tag"],
                             kept=kept_names or "–", freed=freed_names or "–"), None),
            image=await self.image(fresh_slots, title=f"Season {draft['season']}") if self.map else None,
        )
        await self.write_sheet(draft["id"])
        await self._admin(guild, t("draft_log_merged_applied", drop=choice["drop_tag"], drop_rank=choice["drop_rank"],
                                   keep=choice["keep_tag"], keep_rank=choice["keep_rank"], outcome=final_status))
        if qoda_card:
            await self.refresh_qoda_history(guild, await db.get_draft(draft["id"]))
            result = await db.unpause_draft(draft["id"], ["qoda_merge"])
            if result and result.get("resumed"):
                await self.flush_pending_health_actions(guild, draft["id"])
                maybe_finish = True
        if maybe_finish:
            await self.next_turn(guild, draft["id"])
        return kept_names

    async def _fetch_rosters(self, rename_cog, alliance_ids: Iterable[int]) -> Dict[int, Set[int]]:
        """Lädt Spieler-IDs von stfc.pro mit Pause (HEALTH_PAUSE) zwischen den Abrufen (2c)."""
        out: Dict[int, Set[int]] = {}
        fetched = False
        for aid in alliance_ids:
            if fetched and HEALTH_PAUSE > 0:
                await asyncio.sleep(HEALTH_PAUSE)
            fetched = True
            try:
                players = await rename_cog.pro.players(aid, max_age=3600, stale_ok=False)
            except Exception:  # noqa: BLE001
                players = None
            if players:
                out[aid] = set(players.keys())
        return out

    async def check_draft_health(self, guild: discord.Guild, now: Optional[float] = None) -> Dict[str, int]:
        """Überwacht laufende Drafts auf Auflösung (>= 24 h & >= 2 Beobachtungen) und Fusion (>= 60 % Start-Mitglieder,
        inkl. A+B->C). Schont stfc.pro (2c): 0 Spieler-Abrufe für bereits gemeldete Vorfälle, Pause zwischen Abrufen,
        Nicht-Draft-Allianzen nur scannen wenn >= 2 ungematchte Draft-Allianzen betroffen sind."""
        now = time.time() if now is None else float(now)
        counts = {"checked": 0, "dissolved": 0, "merges": 0}
        draft = await db.current_draft(guild.id)
        if draft is None or draft["status"] not in AMEND_STATUS:
            return counts
        snapshots = await db.draft_snapshot(draft["id"])
        total = len(await db.draft_slots(draft["id"]))
        complete = sum(1 for e in snapshots.values() if db.snapshot_complete(e))
        if complete < total:          # Start-Snapshot unvollständig (z. B. stfc.pro-Ausfall beim Start): nachholen
            try:
                now_complete = await self.capture_snapshot(guild, draft["id"], only_missing=True)
            except Exception:  # noqa: BLE001 - nächste Runde wieder
                log.exception("Start-Snapshot für Draft %s nicht nachholbar", draft["id"])
                now_complete = complete
            if now_complete > complete:
                await self._admin(guild, t("draft_log_snapshot_completed", n=now_complete, total=total,
                                           season=draft["season"]))
                snapshots = await db.draft_snapshot(draft["id"])
        known = {r: s for r, s in snapshots.items() if s.get("stfc_id") is not None}
        if not known:
            return counts
        rename_cog = self.bot.get_cog("RenameCog")
        if rename_cog is None or getattr(rename_cog, "pro", None) is None:
            return counts
        try:
            alliances = await rename_cog.pro.alliances(stale_ok=False)
        except Exception:  # noqa: BLE001
            return counts
        if not alliances:
            return counts
        live_by_id = {a.alliance_id: a for a in alliances.values()
                      if isinstance(getattr(a, "alliance_id", None), int)}
        seen = sum(1 for s in known.values() if s["stfc_id"] in live_by_id)
        if seen * 2 < len(known):                     # Plausibilitätscheck (< 50 % sichtbar -> stfc.pro-Glitch)
            return counts

        counts["checked"] = len(known)
        unalerted_shrunk: Set[int] = set()
        back_candidates: Dict[int, str] = {}
        for rank, s in sorted(known.items()):
            sid = s["stfc_id"]
            info = live_by_id.get(sid)
            already_handled = bool(s.get("merge_alerted_tag") or s.get("dissolve_alerted_at") is not None)
            if info is not None and s.get("held_alerted_at") is not None and not already_handled:
                # Nachprüfung 18: wieder in der Serverliste - Karte zu, ein neues Fehlen bekommt eine neue Karte
                await self.close_rank_cards(guild, draft["id"], "held_gone", rank, "back")
                await db.update_slot_identity(draft["id"], rank, held_alerted_at=None)
                s["held_alerted_at"] = None
            if info is None and s.get("held") and s.get("held_alerted_at") is not None:
                continue            # Nachprüfung 18: Karte gezeigt/„Keep“ - keine Abrufe, keine Zählung mehr
            if info is None and s.get("held") and not already_handled and hasattr(rename_cog.pro, "alliance_page"):
                # R18-12 [N]: beim Start gehalten - fehlt sie nur in der Serverliste, zählt die eigene Seite
                try:
                    page, _players = await rename_cog.pro.alliance_page(sid)
                except Exception:  # noqa: BLE001 - wie keine Antwort
                    page = "unreachable"
                if page == "ok":
                    await self.close_rank_cards(guild, draft["id"], "held_gone", rank, "back")
                    if s["missing_since"] is not None or s["missing_obs"]:
                        await db.update_slot_identity(draft["id"], rank, missing_since=None, missing_obs=0)
                        s["missing_since"], s["missing_obs"] = None, 0
                    continue
                # Nachprüfung 18: 404/leer oder dauerhaft keine Antwort zählt als Beobachtung - die Folge ist nur die
                # Admin-Karte, nie eine automatische Auflösung

            if info is not None:
                if s["missing_since"] is not None or s["missing_obs"]:
                    await db.update_slot_identity(draft["id"], rank, missing_since=None, missing_obs=0)
                    s["missing_since"], s["missing_obs"] = None, 0
                players_now = int(getattr(info, "players", 0) or 0)
                if s.get("dissolve_alerted_at") is not None and not s.get("merge_alerted_tag"):
                    back_candidates[rank] = "dissolved"
                elif s.get("merge_alerted_tag") and players_now > MERGE_SHRINK_MAX and \
                        not _json_of(s.get("merge_event_json"), {}).get("by_admin"):   # R18-10: Admin-Entscheidung
                    back_candidates[rank] = "merged"
                elif players_now <= MERGE_SHRINK_MAX and not already_handled:
                    unalerted_shrunk.add(rank)
            if rank not in back_candidates and (s.get("present_obs") or s.get("present_since") is not None):
                await db.update_slot_identity(draft["id"], rank, present_since=None, present_obs=0)
                s["present_since"], s["present_obs"] = None, 0
            if info is None:
                since = s["missing_since"] if s["missing_since"] is not None else now
                obs = int(s["missing_obs"] or 0) + 1
                await db.update_slot_identity(draft["id"], rank, missing_since=since, missing_obs=obs)
                s["missing_since"], s["missing_obs"] = since, obs
                if not already_handled:
                    unalerted_shrunk.add(rank)

        await self._check_back(guild, draft, known, live_by_id, back_candidates, rename_cog, now)

        merged_ranks: Set[int] = set()
        live_rosters: Dict[int, Set[int]] = {}
        if unalerted_shrunk:
            draft_ids = {s["stfc_id"] for s in known.values()}
            # Stufe 1 (2c): zuerst nur lebende andere Draft-Allianzen abfragen (max. ~17 statt ~40)
            draft_targets = [aid for aid in sorted(draft_ids)
                             if aid in live_by_id and int(getattr(live_by_id[aid], "players", 0) or 0) > MERGE_SHRINK_MAX]
            live_rosters.update(await self._fetch_rosters(rename_cog, draft_targets))
            events = detect_merges(known, live_by_id, live_rosters, only_ranks=unalerted_shrunk)
            matched_draft = {ev["src_rank"] for ev in events if ev["kind"] == "into_draft"}
            unmatched = unalerted_shrunk - matched_draft
            # Stufe 2 (2c): Nicht-Draft-Allianzen NUR abfragen, wenn >= 2 ungematchte Allianzen für Fall A+B->C da sind
            if len(unmatched) >= 2:
                extra_targets = [aid for aid, info in sorted(live_by_id.items())
                                 if aid not in draft_ids and int(getattr(info, "players", 0) or 0) > MERGE_SHRINK_MAX]
                live_rosters.update(await self._fetch_rosters(rename_cog, extra_targets))
                events = detect_merges(known, live_by_id, live_rosters, only_ranks=unalerted_shrunk)

            for ev in events:
                if ev["kind"] == "into_draft":
                    r = ev["src_rank"]
                    merged_ranks.add(r)
                    if known[r].get("merge_alerted_tag") == ev["dst_tag"]:
                        continue
                    await db.update_slot_identity(draft["id"], r, merge_alerted_tag=ev["dst_tag"],
                                                  merge_event_json=json.dumps(ev))
                    known[r]["merge_alerted_tag"] = ev["dst_tag"]
                    known[r]["merge_event_json"] = json.dumps(ev)
                    await self._admin(guild, t(
                        "draft_log_detect_merge", pct=round(ev["ratio"] * 100),
                        src=ev["src_tag"], src_rank=r, dst=ev["dst_tag"], dst_rank=ev["dst_rank"]))
                    await self._on_merge_detected(guild, draft, ev)
                    counts["merges"] += 1
                elif ev["kind"] == "into_new":
                    target = ev["target_tag"]
                    unalerted = [src for src in ev["sources"] if known[src[0]].get("merge_alerted_tag") != target]
                    for src_rank, _src_tag, _ratio in ev["sources"]:
                        merged_ranks.add(src_rank)
                    if not unalerted:
                        continue
                    ev_json = json.dumps(ev)
                    for src_rank, _src_tag, _ratio in ev["sources"]:
                        await db.update_slot_identity(draft["id"], src_rank, merge_alerted_tag=target,
                                                      merge_event_json=ev_json)
                        known[src_rank]["merge_alerted_tag"] = target
                        known[src_rank]["merge_event_json"] = ev_json
                    src_txt = ", ".join(f"[{st_tag}] (rank {sr}, {round(rt * 100)}%)"
                                        for sr, st_tag, rt in ev["sources"])
                    await self._admin(guild, t("draft_log_detect_merge_new", target=target, sources=src_txt))
                    await self._on_merge_detected(guild, draft, ev)
                    counts["merges"] += 1

        counts["shrunk"] = await self._check_shrink(guild, draft, known, live_by_id, live_rosters, merged_ranks,
                                                    rename_cog, now)
        for rank, s in sorted(known.items()):
            if rank in merged_ranks or s.get("merge_alerted_tag") or s.get("dissolve_alerted_at") is not None:
                continue
            if s["missing_since"] is not None and s["missing_obs"] >= 2 and now - s["missing_since"] >= DISSOLVE_AFTER \
                    and s.get("held"):
                # R18-12 [N]: gehaltene Allianz auch auf der eigenen Seite weg - nicht automatisch, Admin-Karte
                if s.get("held_alerted_at") is None:
                    await db.update_slot_identity(draft["id"], rank, held_alerted_at=now)
                    s["held_alerted_at"] = now
                    cid = await db.open_card(guild.id, draft["id"], "held_gone", ref=str(rank), data={
                        "season": draft["season"], "rank": rank, "tag": s["tag"],
                        "hours": round((now - s["missing_since"]) / HOUR), "obs": s["missing_obs"]})
                    card = await db.get_card(cid)
                    if card is not None:
                        await self.post_registered_card(guild, card)
                continue
            if s["missing_since"] is not None and s["missing_obs"] >= 2 and now - s["missing_since"] >= DISSOLVE_AFTER:
                await db.update_slot_identity(draft["id"], rank, dissolve_alerted_at=now)
                hours = round((now - s["missing_since"]) / HOUR)
                await self._admin(guild, t("draft_log_detect_dissolved", tag=s["tag"], rank=rank,
                                           hours=hours, obs=s["missing_obs"]))
                await self._on_dissolved_detected(guild, draft, rank)
                counts["dissolved"] += 1
        await self.flush_pending_health_actions(guild, draft["id"])
        return counts

    async def close_rank_cards(self, guild: discord.Guild, draft_id: int, kind: str, rank: int, reason: str):
        """Nachprüfung 18: offene Karten einer Art für einen Start-Rang schließen (Allianz wieder da/erholt)."""
        for card in await db.open_cards(guild.id, draft_id, kind):
            if card.get("ref") == str(rank) and await db.close_card(card["id"], reason):
                await self._strip_card(guild, card)

    async def _held_alive(self, stfc_id: Optional[int]) -> Optional[bool]:
        """Nachprüfung 18: frischer Stand vor „Dissolve“ - True = Serverliste oder eigene Seite zeigt die Allianz,
        False = weg, None = stfc.pro antwortet nicht."""
        rename_cog = self.bot.get_cog("RenameCog")
        pro = getattr(rename_cog, "pro", None)
        if pro is None or stfc_id is None:
            return None
        try:
            alliances = await pro.alliances(stale_ok=False)
        except Exception:  # noqa: BLE001
            alliances = None
        if alliances and any(getattr(a, "alliance_id", None) == stfc_id for a in alliances.values()):
            return True
        try:
            page, _players = await pro.alliance_page(stfc_id)
        except Exception:  # noqa: BLE001
            return None
        return True if page == "ok" else False if page == "gone" else None

    async def _post_held_gone_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = _json_of(card["data"], {}) if not isinstance(card["data"], dict) else card["data"]
        view = discord.ui.View(timeout=None)
        view.add_item(HeldGoneButton("dissolve", card["id"], data.get("tag", "?")))
        view.add_item(HeldGoneButton("keep", card["id"], data.get("tag", "?")))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_held_gone_t", tag=data.get("tag", "?")), logs.ORANGE, [],
                                                   description=t("draft_held_gone_card", tag=data.get("tag", "?"),
                                                                 rank=data.get("rank", "?"),
                                                                 hours=data.get("hours", "?"),
                                                                 obs=data.get("obs", "?"))),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def held_gone_click(self, interaction: discord.Interaction, card_id: int, act: str):
        """R18-12 [N]: „Dissolve [TAG]“ behandelt die beim Start gehaltene Allianz wie eine erkannte Auflösung (4.1;
        in einer Pause nach /draft resume); „Keep [TAG]“ lässt sie im Draft (keine weitere Karte)."""
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=AMEND_STATUS)
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        data = _json_of(card["data"], {})
        snap = (await db.draft_snapshot(card["draft_id"])).get(data.get("rank"))
        stale = snap is None or snap.get("merge_alerted_tag") or snap.get("dissolve_alerted_at") is not None \
            or snap.get("action_applied_at") is not None
        if not stale and act == "dissolve":
            alive = await self._held_alive(snap.get("stfc_id"))
            if alive:                                       # None (keine Antwort): die Admins entscheiden                                       # Nachprüfung 18: inzwischen wieder da
                if await db.close_card(card_id, "back"):
                    await interaction.response.edit_message(view=None)
                    await db.update_slot_identity(card["draft_id"], data["rank"], held_alerted_at=None,
                                                  missing_since=None, missing_obs=0)
                    await interaction.followup.send(t("draft_held_back", tag=data.get("tag", "?")), ephemeral=True)
                else:
                    await interaction.response.send_message(t("card_closed"), ephemeral=True)
                return
        if not await db.close_card(card_id, "stale" if stale else act):
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        if stale:
            await interaction.followup.send(t("draft_shrink_stale", tag=data.get("tag", "?")), ephemeral=True)
            return
        if act == "keep":
            await self._admin(interaction.guild, t("draft_log_held_keep", tag=data["tag"],
                                                   user=interaction.user.mention))
            return
        await db.update_slot_identity(card["draft_id"], data["rank"], dissolve_alerted_at=time.time())
        await self._admin(interaction.guild, t("draft_log_held_dissolve", tag=data["tag"],
                                               user=interaction.user.mention))
        draft = await db.get_draft(card["draft_id"])
        if draft is not None:
            await self._on_dissolved_detected(interaction.guild, draft, data["rank"])

    async def _check_shrink(self, guild: discord.Guild, draft: dict, known: Dict[int, dict], live_by_id: dict,
                            live_rosters: Dict[int, Set[int]], merged_ranks: Set[int], rename_cog, now: float) -> int:
        """R18-10 (b) [N]: eine Draft-Allianz hat mehr als SHRINK_ALERT weniger Spieler als in ihrer Start-Basis, ohne
        dass eine Fusion erkannt wurde (z. B. nur ein Teil ist gewechselt) - einmal je Allianz eine Admin-Karte mit
        Ping: „Merged into [X]“ (beste Treffer unter den Draft-Allianzen) oder „No merge - keep [Y]“. Der Bot ändert
        selbst nichts. -> Zahl der neuen Karten."""
        seen_now, listed = [], 0
        for rank, s in sorted(known.items()):
            info = live_by_id.get(s["stfc_id"])
            base = len(set(s.get("members") or ()))
            if info is None or not base:
                continue                                    # ganz weg: Auflösung nach 24 h (eigener Weg)
            listed += 1
            players_now = int(getattr(info, "players", 0) or 0)
            if players_now < base * (1 - SHRINK_ALERT):
                seen_now.append((rank, s, players_now, base))
            elif s.get("shrink_seen_at") is not None and s.get("shrink_alerted_at") is None:
                await db.update_slot_identity(draft["id"], rank, shrink_seen_at=None)    # wieder normal
                s["shrink_seen_at"] = None
            elif s.get("shrink_alerted_at") is not None:   # Nachprüfung 18: erholt - offene Karte zu
                await self.close_rank_cards(guild, draft["id"], "shrink", rank, "recovered")
        if listed and len(seen_now) > max(1, listed * SHRINK_MASS):
            # Prüfrunde 18: so viele auf einmal sind eher ein Fehler der Serverliste (z. B. Spielerzahl fehlt)
            key = (draft["id"], len(seen_now))
            if self.__dict__.get("_shrink_mass") != key:
                self._shrink_mass = key
                await self._admin(guild, t("draft_log_shrink_mass", n=len(seen_now), total=listed))
            return 0
        found = []
        for rank, s, players_now, base in seen_now:
            if rank in merged_ranks or s.get("merge_alerted_tag") or s.get("dissolve_alerted_at") is not None \
                    or s.get("shrink_alerted_at") is not None or s.get("action_applied_at") is not None:
                continue
            if s.get("shrink_seen_at") is None:             # erste Beobachtung: merken, noch keine Karte
                await db.update_slot_identity(draft["id"], rank, shrink_seen_at=now)
                s["shrink_seen_at"] = now
                continue
            if now - s["shrink_seen_at"] < SHRINK_CONFIRM:
                continue
            found.append((rank, s, players_now, base))
        if not found:
            return 0
        targets = [x["stfc_id"] for x in known.values() if x["stfc_id"] in live_by_id and x["stfc_id"] not in
                   live_rosters and int(getattr(live_by_id[x["stfc_id"]], "players", 0) or 0) > MERGE_SHRINK_MAX]
        if targets:
            live_rosters.update(await self._fetch_rosters(rename_cog, sorted(set(targets))))
        made = 0
        for rank, s, players_now, base in found:
            members = set(s.get("members") or ())
            cands = []
            for dst_rank, dst in sorted(known.items()):
                roster = live_rosters.get(dst["stfc_id"]) if dst_rank != rank else None
                if not roster or dst.get("action_applied_at") is not None:
                    continue
                ratio = len(members & roster) / len(members)
                if ratio >= SHRINK_MIN_RATIO:
                    dst_info = live_by_id.get(dst["stfc_id"])
                    cands.append([dst_rank, dst_info.tag if dst_info else dst["tag"], round(ratio, 3)])
            cands.sort(key=lambda c: (-c[2], c[0]))
            cands = cands[:SHRINK_CANDIDATES]
            if not await db.update_slot_identity(draft["id"], rank, shrink_alerted_at=now):
                continue
            s["shrink_alerted_at"] = now
            cid = await db.open_card(guild.id, draft["id"], "shrink", ref=str(rank), data={
                "season": draft["season"], "rank": rank, "tag": s["tag"], "stfc_id": s["stfc_id"], "base": base,
                "now": players_now, "cands": cands})
            card = await db.get_card(cid)
            if card is not None:
                await self.post_registered_card(guild, card)
            made += 1
        return made

    def _shrink_text(self, data: dict) -> str:
        cands = data.get("cands") or []
        lines = [t("draft_shrink_card", tag=data.get("tag", "?"), rank=data.get("rank", "?"), base=data.get("base", 0),
                   now=data.get("now", 0), pct=round(100 - 100 * (data.get("now") or 0) / max(1, data.get("base") or 1)))]
        if cands:
            lines.append(t("draft_shrink_cands", cands=", ".join(f"[{c[1]}] {round(c[2] * 100)}%" for c in cands)))
        else:
            lines.append(t("draft_shrink_no_cands"))
        return "\n".join(lines)

    async def _post_shrink_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = _json_of(card["data"], {}) if not isinstance(card["data"], dict) else card["data"]
        view = discord.ui.View(timeout=None)
        for i, c in enumerate(data.get("cands") or []):
            view.add_item(ShrinkButton("merge", card["id"], i, c[1]))
        view.add_item(ShrinkButton("keep", card["id"], 0, data.get("tag", "?")))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_shrink_t", tag=data.get("tag", "?")), logs.ORANGE, [],
                                                   description=self._shrink_text(data)),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def shrink_click(self, interaction: discord.Interaction, card_id: int, act: str, index: int):
        """R18-10: „Merged into [X]“ behandelt die Allianz wie eine erkannte Fusion Y -> X (Paket 4.3, in einer Pause
        nach /draft resume); „No merge - keep [Y]“ lässt alles, wie es ist."""
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=AMEND_STATUS)
        data = _json_of(card["data"], {}) if card is not None else {}
        cands = data.get("cands") or []
        if not reason and act == "merge" and not 0 <= index < len(cands):
            reason = "card_state_changed"
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        # Prüfrunde 18: erst den Stand prüfen - schon fusioniert/aufgelöst/weggefallen -> Karte zu, nichts tun
        snaps = await db.draft_snapshot(card["draft_id"])
        src = snaps.get(data["rank"])
        dst = snaps.get(cands[index][0]) if act == "merge" else None
        stale = src is None or src.get("merge_alerted_tag") or src.get("dissolve_alerted_at") is not None \
            or src.get("action_applied_at") is not None or \
            (act == "merge" and (dst is None or dst.get("action_applied_at") is not None))
        if not await db.close_card(card_id, "stale" if stale else act):
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        if stale:
            await interaction.followup.send(t("draft_shrink_stale", tag=data.get("tag", "?")), ephemeral=True)
            return
        draft = await db.get_draft(card["draft_id"])
        if act == "keep":
            await self._admin(interaction.guild, t("draft_log_shrink_keep", tag=data.get("tag", "?"),
                                                   user=interaction.user.mention))
            return
        dst_rank, dst_tag, ratio = cands[index]
        ev = {"kind": "into_draft", "src_rank": data["rank"], "src_tag": data["tag"], "dst_rank": dst_rank,
              "dst_tag": dst_tag, "ratio": ratio, "src_id": data.get("stfc_id"), "src_listed": True, "by_admin": True}
        await db.update_slot_identity(card["draft_id"], data["rank"], merge_alerted_tag=dst_tag,
                                      merge_event_json=json.dumps(ev))
        await self._admin(interaction.guild, t("draft_log_shrink_merge", src=data["tag"], dst=dst_tag,
                                               user=interaction.user.mention))
        if draft is not None:
            await self._on_merge_detected(interaction.guild, draft, ev)

    async def _check_back(self, guild: discord.Guild, draft: dict, known: Dict[int, dict], live_by_id: dict,
                          candidates: Dict[int, str], rename_cog, now: float):
        """v6-Korrektur: Eine als aufgelöst/fusioniert gemeldete Allianz ist „wieder da“ nach >= 2 Beobachtungen mit
        Abstand >= DISSOLVE_AFTER (wie die Auflösung). Fusion: B hat wieder > 5 Mitglieder UND < 60 % von B's
        Start-Mitgliedern sind beim Ziel. Noch nicht ausgeführt -> Alarm zurücksetzen; schon ausgeführt -> einmal
        Admin-Hinweis auf /draft restore."""
        for rank, kind in sorted(candidates.items()):
            s = known[rank]
            if kind == "merged":
                ev = json.loads(s.get("merge_event_json") or "{}")
                dst_id = ev.get("target_id") if ev.get("kind") == "into_new" else \
                    (known.get(ev.get("dst_rank")) or {}).get("stfc_id")
                start = set(s.get("members") or [])
                if dst_id is not None and dst_id in live_by_id and start:
                    roster = (await self._fetch_rosters(rename_cog, [dst_id])).get(dst_id)
                    if roster is None:
                        continue                    # nicht prüfbar -> nächste Runde, Zähler bleibt
                    if len(start & roster) / len(start) >= MERGE_THRESHOLD:
                        if s.get("present_obs") or s.get("present_since") is not None:
                            await db.update_slot_identity(draft["id"], rank, present_since=None, present_obs=0)
                        continue
            since = s["present_since"] if s.get("present_since") is not None else now
            obs = int(s.get("present_obs") or 0) + 1
            await db.update_slot_identity(draft["id"], rank, present_since=since, present_obs=obs)
            s["present_since"], s["present_obs"] = since, obs
            if obs < 2 or now - since < DISSOLVE_AFTER:
                continue
            if s.get("action_applied_at") is None:
                await db.update_slot_identity(draft["id"], rank, dissolve_alerted_at=None, merge_alerted_tag=None,
                                              merge_event_json=None, missing_since=None, missing_obs=0,
                                              present_since=None, present_obs=0)
                for k in ("dissolve_alerted_at", "merge_alerted_tag", "merge_event_json", "missing_since",
                          "present_since"):
                    s[k] = None
                s["missing_obs"] = s["present_obs"] = 0
                await self._admin(guild, t("draft_log_back", tag=s["tag"], rank=rank, obs=obs))
            elif s.get("restore_hint_at") is None:
                await db.update_slot_identity(draft["id"], rank, restore_hint_at=now)
                await self._admin(guild, t("draft_log_back_after_action", tag=s["tag"], rank=rank))

    async def _still_lost(self, entry: dict, known: Optional[Dict[int, dict]] = None) -> Optional[bool]:
        """Frische Prüfung vor einer aufgeschobenen Ausführung: True = weiter weg/geschrumpft, False = wieder da,
        None = stfc.pro nicht erreichbar (dann jetzt nichts ausführen). Fusion mit denselben Kriterien wie
        _check_back: wieder da nur mit > 5 Mitgliedern UND < 60 % der Start-Mitglieder beim Ziel (Review R7)."""
        rename_cog = self.bot.get_cog("RenameCog")
        if rename_cog is None or getattr(rename_cog, "pro", None) is None:
            return None
        try:
            alliances = await rename_cog.pro.alliances(stale_ok=False)
        except Exception:  # noqa: BLE001
            return None
        if not alliances:
            return None
        info = next((a for a in alliances.values() if getattr(a, "alliance_id", None) == entry.get("stfc_id")), None)
        if info is None:
            return True
        if entry.get("merge_alerted_tag") and _json_of(entry.get("merge_event_json"), {}).get("by_admin"):
            return True                                     # R18-10: von den Admins als Fusion bestätigt
        if entry.get("merge_alerted_tag"):
            if int(getattr(info, "players", 0) or 0) <= MERGE_SHRINK_MAX:
                return True
            ev = json.loads(entry.get("merge_event_json") or "{}")
            dst_id = ev.get("target_id") if ev.get("kind") == "into_new" else \
                ((known or {}).get(ev.get("dst_rank")) or {}).get("stfc_id")
            start = set(entry.get("members") or [])
            if dst_id is None or not start:
                return False
            roster = (await self._fetch_rosters(rename_cog, [dst_id])).get(dst_id)
            if roster is None:
                return None
            return len(start & roster) / len(start) >= MERGE_THRESHOLD
        return False

    async def flush_pending_health_actions(self, guild: discord.Guild, draft_id: int):
        """2a: Holt Auflösungen und Fusionen nach, die während 'paused' erkannt, aber erst nach /draft resume
        ('running') ausgeführt werden dürfen. Vor jeder Ausführung wird frisch geprüft (v6-Korrektur)."""
        if not AUTO_HEALTH_ACTIONS:
            return
        draft = await db.get_draft(draft_id)
        if draft is None or draft["status"] != "running":
            return
        seen_events: Set[str] = set()
        known = await db.draft_snapshot(draft_id)
        for init_rank, s in sorted(known.items()):
            if s.get("action_applied_at") is not None:
                continue
            pending = (s.get("merge_alerted_tag") and s.get("merge_event_json")) or \
                (s.get("dissolve_alerted_at") is not None and not s.get("merge_alerted_tag"))
            if pending and await self._still_lost(s, known) is not True:
                continue
            if s.get("merge_alerted_tag") and s.get("merge_event_json"):
                raw = s["merge_event_json"]
                if raw in seen_events:
                    continue
                seen_events.add(raw)
                await self._on_merge_detected(guild, draft, json.loads(raw))
            elif s.get("dissolve_alerted_at") is not None and not s.get("merge_alerted_tag"):
                await self.apply_dissolution(guild, draft_id, init_rank)

    def remind_hours(self) -> int:
        return (self.sheet.settings if self.sheet else {}).get("draft_remind_hours", 8)

    def remind_at(self, hours: Optional[int] = None) -> Optional[float]:
        """Erinnerung nach remind_hours - nur, wenn sie vor dem Ende des Zugs liegt."""
        hours = hours or self.hours()
        return time.time() + self.remind_hours() * HOUR if self.remind_hours() < hours else None

    def lead_days(self) -> int:
        return (self.sheet.settings if self.sheet else {}).get("draft_lead_days", 10)

    def preview_text(self, plan: dict, parts: bool = False):
        lines = "\n".join(f"{r}. [{tag}] - {c}" for r, tag, c in plan["slots"])
        go = t("draft_preview_later", when=f"<t:{int(plan['begin_at'])}:F>") if plan["begin_at"] \
            else t("draft_preview_now")
        early = t("draft_preview_early", days=self.lead_days(), day=f"<t:{int(plan['rule_day'])}:D>") \
            if plan["early"] else ""
        notes = ""                                   # R8: Hinweise vor die Rangliste - fit_lines kürzt am Ende
        if plan.get("dropped"):                     # Y14 [N]: vollständig - lange Vorschau geht auf mehrere Nachrichten
            notes += t("draft_ranking_dropped", tags=", ".join(f"[{x}]" for x in plan["dropped"]))
        if plan.get("excluded"):                    # W7: von Hand ausgeschlossen / Berechtigung entzogen
            notes += t("draft_ranking_excluded", tags=", ".join(f"[{x}]" for x in plan["excluded"]))
        if plan.get("renamed"):
            notes += t("draft_ranking_renamed", pairs=", ".join(f"[{o}]→[{n}]" for o, n in plan["renamed"]))
        if plan.get("merged"):
            notes += t("draft_ranking_merged", pairs=", ".join(f"[{o}]→[{n}]" for o, n in plan["merged"]))
            if any(ev.get("src_listed") for ev in plan.get("merge_applied") or ()):
                notes += t("draft_ranking_merge_keep_hint")                      # U9 [N]: Knopf unten
        if plan.get("merge_kept"):
            notes += t("draft_ranking_merge_kept", pairs=", ".join(f"[{y}] (→ [{x}])" for y, x in plan["merge_kept"]))
        if plan.get("merge_dropped"):
            notes += t("draft_ranking_merge_dropped", tags=", ".join(f"[{x}]" for x in plan["merge_dropped"]))
        if plan.get("conflicts"):                   # Review R16 M3 (Sonnet): Y7b auch beim Start von Hand
            notes += t("draft_ranking_dup", lines="\n".join(
                t("rank_dup_line", tag=c["tag"], sid=c["stfc_id"], now=c.get("now_tag") or "?", other=c["other_id"])
                for c in plan["conflicts"]))
        lines = notes.strip("\n") + "\n\n" + lines if notes else lines
        head = t("draft_preview_head", season=plan["season"], start=f"<t:{int(plan['season_at'])}:F>",
                 map=self.map.season if self.map else "?", hours=plan.get("hours") or self.hours())
        foot = t("draft_preview_foot", a=plan["a"] or "–", b=plan["b"] or "–", go=go, early=early)
        if parts:
            return head + "\n" + lines, foot
        return t("draft_preview", head=head, lines=lines, foot=foot)

    def preview_messages(self, plan: dict) -> List[str]:
        """Y14 [N]: lange Start-Vorschau auf mehrere Nachrichten verteilen statt zu kürzen (ganze Zeilen). Qoda-Zeile
        und Start-Hinweis stehen immer in der letzten Nachricht - dort hängen die Knöpfe."""
        body, foot = self.preview_text(plan, parts=True)
        limit = MAX_MESSAGE - 60                            # Platz für den Hinweis „Teil n von m“
        pieces = []
        for line in body.split("\n"):                     # überlange Zeile (Liste) an „, “ umbrechen, nicht kürzen
            while len(line) > limit:
                cut = line.rfind(", ", 0, limit)
                cut = cut + 1 if cut > 0 else limit
                pieces.append(line[:cut].rstrip())
                line = line[cut:].lstrip()
            pieces.append(line)
        chunks, cur = [], []
        for line in pieces:
            if cur and len("\n".join(cur + [line])) > limit:
                chunks.append("\n".join(cur))
                cur = []
            cur.append(line)
        last = "\n".join(cur)
        if len(last + "\n\n" + foot) <= limit:
            chunks.append(last + "\n\n" + foot)
        else:
            chunks += [last, foot]
        if len(chunks) == 1:
            return chunks
        return [f"{c}\n{t('draft_preview_part', n=i, total=len(chunks))}" for i, c in enumerate(chunks, 1)]

    @staticmethod
    def busy_text(draft: dict) -> str:
        if draft["status"] == "scheduled":
            if not draft.get("begin_at"):              # Review R10 M1: wartet auf die Admin-Karte (3.4, Z17)
                return t("draft_is_waiting", season=draft["season"])
            return t("draft_is_scheduled", season=draft["season"], when=f"<t:{int(draft['begin_at'])}:F>")
        return t("draft_running")

    async def begin(self, interaction: discord.Interaction, plan: dict):
        """Nach "Start": sofort loslegen oder für draft_start vormerken (der Minutentakt startet sie dann)."""
        guild, user = interaction.guild, interaction.user.mention
        async with self.start_lock:
            if busy := await db.current_draft(guild.id):
                await interaction.followup.send(self.busy_text(busy), ephemeral=True)
                return
            if plan.get("ranking_id") and not plan["begin_at"] and (row := await db.get_ranking(plan["ranking_id"])):
                row = await self.close_qoda_card(guild, row, "rank_card_started")   # zuerst schließen, dann lesen
                state = plan.get("ranking_state")
                if row and state is not None and self.ranking_state(row) != list(state):
                    await self.post_qoda_card(guild, row, reason="rank_card_superseded")
                    await interaction.followup.send(t("draft_ranking_changed_preview"), ephemeral=True)
                    return
                seen = plan.get("card_state")
                if row and not plan.get("qoda_hand") and seen is not None and \
                        [row["qoda_hand"], row["qoda_a_id"], row["qoda_b_id"]] != list(seen):
                    # Review R9 M4: ein anderer Admin hat Qoda auf der Karte geändert, während die Vorschau offen war
                    await self.post_qoda_card(guild, row, reason="rank_card_superseded")
                    await interaction.followup.send(t("draft_qoda_changed_on_card"), ephemeral=True)
                    return
            if plan.get("conflicts"):                     # Review R16 M3: Umbenennung aus der Vorschau übernommen
                applied = await self.bot_tags()
                if applied is not None and any(applied.get(c["stfc_id"], c["tag"]) != c["tag"]
                                               for c in plan["conflicts"]):
                    await interaction.followup.send(t("draft_rename_changed_preview"), ephemeral=True)
                    return
            if plan["begin_at"]:
                did = await db.create_draft(guild.id, plan["season"], plan["when"], plan["slots"], plan["a"], plan["b"],
                                            begin_at=plan["begin_at"], initial_ranking=plan.get("initial_ranking"),
                                            ranking_id=plan.get("ranking_id"))
            else:
                cleared = await self.clear_for_start(guild, plan.get("ranking_id"))
                did = await db.create_draft(guild.id, plan["season"], plan["when"], plan["slots"], plan["a"], plan["b"],
                                            launching=True, initial_ranking=plan.get("initial_ranking"),
                                            ranking_id=plan.get("ranking_id"))     # Review R11 M3: gleich verknüpft
                self.launching.add(did)
            if plan.get("ranking_id"):
                if plan.get("qoda_hand"):                  # Hand-Wahl gehört zum Datensatz (über die stfc.pro-ID)
                    ids = {i["tag"]: i.get("stfc_id") for i in plan.get("initial_ranking") or []}
                    await db.update_ranking(plan["ranking_id"], qoda_a_id=ids.get(plan["a"]),
                                            qoda_b_id=ids.get(plan["b"]), qoda_hand=1, qoda_by=plan.get("qoda_by"))
        if plan["begin_at"]:
            when = f"<t:{int(plan['begin_at'])}:F>"
            if plan["early"]:
                await self._admin(guild, t("draft_log_early", season=plan["season"], user=user,
                                           day=f"<t:{int(plan['rule_day'])}:D>"))
            await self._admin(guild, t("draft_log_scheduled", season=plan["season"], user=user, when=when))
            await interaction.followup.send(t("draft_scheduled", when=when), ephemeral=True)
            return
        try:
            if plan.get("ranking_id"):    # Review R16 N3 (Opus): offene Fusionskarten der Vorschau gelten nicht mehr
                await self.close_merge_new_cards(guild, did, "started", ranking_id=plan["ranking_id"])
            if plan["early"]:
                await self._admin(guild, t("draft_log_early", season=plan["season"], user=user,
                                           day=f"<t:{int(plan['rule_day'])}:D>"))
            if plan.get("conflicts"):     # Review R16 M5 (Opus): wie „Start anyway“ auf der Konfliktkarte - laut
                await self._admin(guild, t("rank_log_dup_start", user=user, season=plan["season"]), ping=True)
            await self._admin(guild, t("draft_log_started", season=plan["season"], user=user))
            await self.kickoff(guild, did, cleared)
        except Exception as exc:  # noqa: BLE001
            await self.start_failed(guild, await db.get_draft(did), exc)
            await interaction.followup.send(t("draft_failed"), ephemeral=True)
            return
        finally:
            self.launching.discard(did)
        await interaction.followup.send(t("draft_started"), ephemeral=True)

    @staticmethod
    def partial_text(season: str, partial: tuple) -> str:
        seen, total, missing = partial
        return t("draft_log_partial_page", season=season, seen=seen, total=total,
                 tags=", ".join(f"[{x}]" for x in missing[:40]) + (" …" if len(missing) > 40 else ""))

    async def live_alliances(self) -> Optional[dict]:
        """stfc.pro-Serverseite frisch (bzw. aus dem 15-Min-Zwischenspeicher), None bei Ausfall oder ohne Client."""
        pro = getattr(self.bot.get_cog("RenameCog"), "pro", None) if self.bot is not None else None
        if pro is None:
            return None
        try:
            return await pro.alliances(stale_ok=False) or None
        except Exception:  # noqa: BLE001
            return None

    async def stfc_reachable(self) -> bool:
        """Antwortet stfc.pro gerade (Serverseite, frisch)? Ohne Client (Tests) gilt es als erreichbar."""
        pro = getattr(self.bot.get_cog("RenameCog"), "pro", None) if self.bot is not None else None
        if pro is None:
            return True
        try:
            return bool(await pro.alliances(stale_ok=False))
        except Exception:  # noqa: BLE001
            return False

    async def wait_for_stfc(self, guild: discord.Guild, draft: dict, now: Optional[float] = None) -> bool:
        """3.4/R15: stfc.pro beim geplanten Start nicht erreichbar - alle 30 Min erneut (Status bleibt scheduled), bis
        18:00 UTC am Starttag; danach Admin-Karte „Start unchecked / Wait“. True = Start jetzt nicht ausführen."""
        if await self.stfc_reachable():
            return False
        now = time.time() if now is None else now
        cutoff = draft.get("wait_until")
        if cutoff is None:
            # Review R10 N1/M2 [A-auto, Z25]: Grenze einmal festlegen und auf dem Draft speichern - 18:00 UTC des
            # Starttags, mindestens WAIT_MIN_WINDOW nach dem (ggf. durch Ranking-Verzug verschobenen) Start
            begin = draft["begin_at"] or now
            day = dt.datetime.fromtimestamp(begin, dt.timezone.utc)
            cutoff = max(day.replace(hour=UNCHECKED_CUTOFF_HOUR, minute=0, second=0, microsecond=0).timestamp(),
                         begin + WAIT_MIN_WINDOW)
            retry = now + STFC_RETRY <= cutoff
            fields = {"wait_until": cutoff, "begin_at": now + STFC_RETRY} if retry else {"wait_until": cutoff}
            if not await db.update_draft(draft["id"], only_if={"status": "scheduled"}, **fields):
                return True
            if retry:                                     # einmal je Wartezeit mit Ping; weitere Versuche still
                await self._admin(guild, t("draft_log_stfc_wait", season=draft["season"],
                                           when=f"<t:{int(now + STFC_RETRY)}:t>", cutoff=f"<t:{int(cutoff)}:t>"),
                                  ping=True)
                return True
        elif now + STFC_RETRY <= cutoff:
            await db.update_draft(draft["id"], only_if={"status": "scheduled"}, begin_at=now + STFC_RETRY)
            return True
        card_id = await db.hold_for_card(draft["id"], guild.id, "start_unchecked", data={"season": draft["season"]})
        if card_id is not None:
            card = await db.get_card(card_id)
            if card and not card.get("message_id"):
                await self.post_registered_card(guild, card)
        return True

    async def resume_orphaned_hold(self, guild: discord.Guild, now: Optional[float] = None) -> bool:
        """Review R13 M1 (Sonnet): Draft angehalten, Karte geschlossen, aber kein Start und keine neue Wartezeit (Bot
        dazwischen abgebrochen) - nach 5 Minuten regulär fällig machen (prüft stfc.pro erneut, ggf. neue Karte)."""
        now = time.time() if now is None else now
        draft = await db.orphaned_hold(guild.id, now - ORPHAN_AFTER)
        if draft is None or not await db.update_draft(draft["id"], only_if={"status": "scheduled", "begin_at": None},
                                                       begin_at=now):
            return False
        await self._admin(guild, t("draft_log_orphan_resumed", season=draft["season"]), ping=True)
        return True

    async def stfc_back_while_card_open(self, guild: discord.Guild, now: Optional[float] = None) -> bool:
        """Review R11 N2 [A-auto, Z25]: Karte „Start unchecked / Wait“ offen, Draft angehalten - alle 30 Min prüfen;
        antwortet stfc.pro wieder, Karte schließen (Knöpfe weg) und regulär starten. True = Start angestoßen."""
        now = time.time() if now is None else now
        draft = await db.current_draft(guild.id)
        if draft is None or draft["status"] != "scheduled" or draft.get("begin_at"):
            return False
        cards = await db.open_cards(guild.id, draft["id"], "start_unchecked")
        if not cards:
            return False
        last = self.__dict__.setdefault("_stfc_back_at", {})
        if now - last.get(draft["id"], 0.0) < STFC_RETRY:
            return False
        last[draft["id"]] = now
        if not await self.stfc_reachable():
            return False
        # Review R12 N3 (Sonnet): fällt stfc.pro beim Start gleich wieder aus, neue Karte erst zur nächsten 18:00-Grenze
        closed = await db.release_hold(draft["id"], "start_unchecked", "auto", now,
                                       max(draft.get("wait_until") or 0.0, next_card_cutoff(now)))
        if closed is None:                                 # Review R14 M4: Karte + Startzeit in einer Transaktion
            return False                                   # Review R15 L4: leere Liste = Start gesetzt, keine Karte
        for card in cards:
            if card["id"] in closed:
                await self._strip_card(guild, card)
        await self._admin(guild, t("draft_log_stfc_back", season=draft["season"]))
        return True

    async def _post_unchecked_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        view = discord.ui.View(timeout=None)
        view.add_item(UncheckedButton("start", card["id"]))
        view.add_item(UncheckedButton("wait", card["id"]))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("rank_unchecked_t"), logs.ORANGE, [], description=t(
                                      "rank_unchecked_card", season=card["data"]["season"]
                                      if isinstance(card["data"], dict) else json.loads(card["data"])["season"])),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def _post_late_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        view = discord.ui.View(timeout=None)
        view.add_item(LateStartButton(card["id"]))
        data = card["data"] if isinstance(card["data"], dict) else json.loads(card["data"])
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("rank_late_t"), logs.ORANGE, [], description=t(
                                      "rank_late_card", season=data["season"], start=f"<t:{int(data['start'])}:F>")),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def late_start_held(self, guild: discord.Guild, draft: dict, ranking: Optional[dict]) -> bool:
        """Review R13 M1 [A-auto, Z45]: ab dem Season-Start startet der Bot nie von selbst (Warten auf stfc.pro, Z34,
        Ranking-Verzug). Einmal Admin-Karte „Start now (late)“ (abbrechen: /draft cancel). True = angehalten."""
        if ranking is None or not ranking.get("season_start") or time.time() < ranking["season_start"]:
            return False
        if await db.card_closed_with(draft["id"], "start_late", "start"):
            return False                                    # Admins haben den späten Start schon bestätigt
        card_id = await db.hold_for_card(draft["id"], guild.id, "start_late",
                                         data={"season": draft["season"], "start": ranking["season_start"]})
        card = await db.get_card(card_id) if card_id else None
        if card is not None and not card.get("message_id"):
            await self.post_registered_card(guild, card)
        return True

    async def late_click(self, interaction: discord.Interaction, card_id: int):
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("scheduled",))
        if reason or not await db.close_card(card_id, "start"):
            await interaction.response.send_message(t(reason or "card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        draft = await db.get_draft(card["draft_id"])
        await self._admin(interaction.guild, t("draft_log_late_start", user=interaction.user.mention,
                                               season=draft["season"]))
        await self.launch(interaction.guild, draft)

    async def unchecked_click(self, interaction: discord.Interaction, card_id: int, act: str):
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("scheduled",))
        if reason or not await db.close_card(card_id, act):
            await interaction.response.send_message(t(reason or "card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        draft = await db.get_draft(card["draft_id"])
        if act == "wait":
            # Review R10 F3 [A-auto, Z25]: still weiter alle 30 Min prüfen und von selbst starten, sobald stfc.pro
            # antwortet; eine neue Karte erst bei der nächsten 18:00-UTC-Grenze
            now = time.time()
            at = now + STFC_RETRY
            nxt = next_card_cutoff(at)
            await db.update_draft(draft["id"], only_if={"status": "scheduled"}, begin_at=at, wait_until=nxt)
            await self._admin(interaction.guild, t("draft_log_unchecked_wait", user=interaction.user.mention,
                                                   when=f"<t:{int(at)}:t>", cutoff=f"<t:{int(nxt)}:F>"))
            return
        await self._admin(interaction.guild, t("draft_log_unchecked_start", user=interaction.user.mention,
                                               season=draft["season"]))
        await self.launch(interaction.guild, draft, unchecked=True)

    async def launch(self, guild: discord.Guild, draft: dict, unchecked: bool = False):
        """Geplante Wahl ist fällig: Status "launching" (nur einmal), Kanäle prüfen/leeren, dann wie ein sofortiger
        Start. Bricht der Prozess mittendrin ab, macht recover_after_restart daraus "failed" (laute Admin-Meldung).
        unchecked: Admins haben „Start unchecked“ gewählt (stfc.pro nicht erreichbar, 3.4)."""
        ranking = await db.get_ranking(draft["ranking_id"]) if draft.get("ranking_id") else None
        if ranking is not None and ranking["status"] not in ("frozen", "used") and not await db.draft_slots(draft["id"]):
            if ranking["status"] == "planned":             # Ranking noch nicht eingefroren: 1 h später erneut
                begin_at = time.time() + LAUNCH_WAIT
                if await db.update_draft(draft["id"], only_if={"status": "scheduled"}, begin_at=begin_at):
                    last = self.__dict__.setdefault("_wait_pinged", {})
                    ping = time.time() - last.get(draft["id"], 0.0) >= LAUNCH_WAIT_PING
                    if ping:
                        last[draft["id"]] = time.time()
                    await self._admin(guild, t("rank_log_start_waits", season=draft["season"],
                                               when=f"<t:{int(begin_at)}:t>"), ping=ping)
                return
            ranking = None                                 # ersetzt/abgebrochen: unten scheitert der Start laut
        if ranking is not None:                     # P2 [N]: Vorschlag ohne lesbare Qoda History - Hand-Bestätigung
            ranking = await self.hold_for_unchecked_qoda(guild, draft, ranking)
        if ranking is not None and await self.wait_for_qoda_card(guild, draft, ranking):
            return
        # Review R14 N3 (Opus): ein schon geklicktes „Start unchecked“ gilt auch nach einem Absturz (Z44)
        if not unchecked and draft["status"] == "scheduled" and \
                await db.card_closed_with(draft["id"], "start_unchecked", "start"):
            unchecked = True
        admin_unchecked = unchecked
        # F2 [N]: ohne Admin-Antwort mit dem gespeicherten Stand eingefroren - Start ohne Warten auf stfc.pro und ohne
        # Karte „Start unchecked“ (antwortet stfc.pro doch, gleicht der Start trotzdem ab, F15)
        if not unchecked and ranking is not None and ranking.get("source") == "cache_auto":
            unchecked = True
        # Review R14 M1 (Sonnet): „Start unchecked“ ist schon eine Admin-Entscheidung - keine zweite Karte; der
        # automatische Rückfall (cache_auto) ist keine - nach dem Season-Start auch dort die Karte (Review R16 L1, Z45)
        if not admin_unchecked and not await db.draft_slots(draft["id"]) and \
                await self.late_start_held(guild, draft, ranking):
            return
        if ranking is not None and not unchecked and not await db.draft_slots(draft["id"]) and \
                await self.wait_for_stfc(guild, draft):
            return
        if ranking is not None and not await db.draft_slots(draft["id"]) and \
                await self.tag_conflict_held(guild, draft, ranking):
            return
        async with self.start_lock:
            if not await db.update_draft(draft["id"], only_if={"status": "scheduled"}, status="launching"):
                return
            self.launching.add(draft["id"])
        try:
            try:
                await self.load_map(refresh=True)
                if draft.get("ranking_id") and not await db.draft_slots(draft["id"]):
                    if ranking is None:
                        raise RuntimeError("no frozen ranking for this season")
                    ranking = await self.close_qoda_card(guild, ranking, "rank_card_started")   # zuerst schließen
                    if unchecked and await self.stfc_reachable():
                        # F15 [N]: „Start unchecked“ gleicht trotzdem ab, wenn stfc.pro (wieder) antwortet - Admin-Info
                        await self._admin(guild, t("draft_log_unchecked_reachable", season=draft["season"]))
                    origin = await db.restart_origin(draft["id"])   # W9: eigene Season-Zeile der Qoda History nicht zählen
                    plan = await self.start_plan_from(guild, ranking, strict=unchecked,   # P3: ohne Zweitprüfung
                                                      exclude_season=origin["season"] if origin else None)
                    for _round in range(2):                   # F12 [N]: X + Y -> Z erst nach der Admin-Entscheidung
                        if not plan.get("merge_new"):
                            break
                        if await self.hold_for_merge_new(guild, draft, ranking, plan):
                            return
                        ranking = await db.get_ranking(ranking["id"]) or ranking       # Frist vorbei: Z oben
                        plan = await self.start_plan_from(guild, ranking, strict=unchecked,
                                                          exclude_season=origin["season"] if origin else None)
                    await self.close_merge_new_cards(guild, draft["id"], "started", ranking_id=ranking["id"])
                    if not unchecked:                       # R18-9 [N]: Einzelprüfung über die eigene Seite
                        plan = await self.page_check_missing(guild, draft, ranking, plan,
                                                             origin["season"] if origin else None)
                        if plan is None:
                            return
                        ranking = await db.get_ranking(ranking["id"]) or ranking
                        if await self.recheck_missing(guild, draft, ranking, plan):
                            return
                        if await self.hold_for_missing(guild, draft, ranking, plan):
                            return
                    await self.close_start_missing_cards(guild, draft["id"], "started")
                    if not plan["slots"] or not await db.fill_draft_slots(
                            draft["id"], plan["slots"], plan["a"], plan["b"], plan["initial_ranking"]):
                        raise RuntimeError("ranking could not be applied")
                    for ev in plan.get("merge_new") or ():  # Review R15 N2 (Opus): Fusion in neue Allianz (Z36)
                        await self._admin(guild, t("rank_log_merge_new_start", season=draft["season"],
                                                   sources=", ".join(f"[{x[1]}]" for x in ev["sources"]),
                                                   target=ev["target_tag"]))
                    if plan.get("merge_kept"):              # U9 [N]: von Admins trotz Fusion im Ranking gelassen
                        await self._admin(guild, t("rank_log_merge_kept_start", season=draft["season"], pairs=", ".join(
                            f"[{y}] (→ [{x}])" for y, x in plan["merge_kept"])))
                    if plan.get("merge_dropped"):           # F12 [N]: „Drop both“
                        await self._admin(guild, t("rank_log_merge_dropped_start", season=draft["season"],
                                                   tags=", ".join(f"[{x}]" for x in plan["merge_dropped"])))
                    if plan.get("partial"):                # P3 [N]: Teilseite - niemand gestrichen, laut melden
                        await self._admin(guild, self.partial_text(draft["season"], plan["partial"]), ping=True)
                    if plan.get("hand_replaced"):          # Review R10 M3 (Sonnet): Z12 verspricht den Admin-Log
                        await self._admin(guild, t("rank_log_hand_replaced", season=draft["season"],
                                                   a=plan["a"] or "–", b=plan["b"] or "–"))
                    if plan.get("excluded"):
                        await self._admin(guild, t("rank_log_start_excluded", season=draft["season"],
                                                   tags=", ".join(f"[{x}]" for x in plan["excluded"])))
                    if plan["dropped"] or plan["renamed"] or plan["merged"]:
                        await self._admin(guild, t("rank_log_start_changes", season=draft["season"],
                                                   dropped=", ".join(f"[{x}]" for x in plan["dropped"]) or "–",
                                                   renamed=", ".join(f"[{o}]→[{n}]" for o, n in plan["renamed"])
                                                   or "–",
                                                   merged=", ".join(f"[{o}]→[{n}]" for o, n in plan["merged"])
                                                   or "–"))
                cleared = await self.clear_for_start(guild, draft.get("ranking_id"))
            except Exception as exc:  # noqa: BLE001 - nicht still hängen bleiben und nicht wiederholen
                await self.start_failed(guild, draft, exc)
                return
            await self._admin(guild, t("draft_log_launched", season=draft["season"]))
            try:
                await self.kickoff(guild, draft["id"], cleared)
            except Exception as exc:  # noqa: BLE001
                await self.start_failed(guild, draft, exc)
        finally:
            self.launching.discard(draft["id"])

    async def hold_for_unchecked_qoda(self, guild: discord.Guild, draft: dict, ranking: dict,
                                      now: Optional[float] = None) -> dict:
        """P2 [N]: beim Einfrieren war die Qoda History nicht lesbar (qoda_unchecked) und kein Admin hat Qoda von Hand
        bestätigt. Ist sie jetzt lesbar, gilt ein neuer Vorschlag nach der Rotation (Admin-Log) [A]; sonst wartet der
        Start wie bei X14 auf die Karte „Change Qoda“ mit Frist (rk.card_deadline), ohne Antwort gilt der Vorschlag.
        -> aktueller Ranking-Datensatz (das Warten selbst übernimmt wait_for_qoda_card)."""
        if not ranking.get("qoda_unchecked") or ranking.get("qoda_hand") or draft["status"] != "scheduled" \
                or await db.draft_slots(draft["id"]):
            return ranking
        now = time.time() if now is None else now
        entries, _r, values = self.frozen(ranking)
        tag_of = {e.get("stfc_id"): e["tag"] for e in entries if e.get("stfc_id") is not None}
        id_of = {e["tag"]: e.get("stfc_id") for e in entries}
        history = await self.qoda_history()
        if not self.__dict__.get("_qoda_history_failed", False):
            a, b = sheets.qoda_proposal(history, [e["tag"] for e in entries], values["qoda_top"])
            if await db.update_ranking(ranking["id"], only_if={"qoda_unchecked": 1, "qoda_hand": 0}, qoda_unchecked=0,
                                       qoda_a_id=id_of.get(a), qoda_b_id=id_of.get(b)):
                await self._admin(guild, t("rank_log_qoda_history_back", season=draft["season"], a=a or "–",
                                           b=b or "–"))
                fresh = await db.get_ranking(ranking["id"]) or ranking
                if fresh.get("card_message_id"):
                    await self.post_qoda_card(guild, fresh, reason="rank_card_superseded")
                return await db.get_ranking(ranking["id"]) or fresh
            return await db.get_ranking(ranking["id"]) or ranking
        until = max(rk.card_deadline(now), ranking.get("qoda_wait_until") or 0)
        if not await db.update_ranking(ranking["id"], only_if={"qoda_unchecked": 1, "qoda_hand": 0}, qoda_unchecked=0,
                                       qoda_wait_until=until):
            return await db.get_ranking(ranking["id"]) or ranking
        await self._admin(guild, t("rank_log_qoda_history_wait", season=draft["season"],
                                   a=tag_of.get(ranking.get("qoda_a_id")) or "–",
                                   b=tag_of.get(ranking.get("qoda_b_id")) or "–", until=f"<t:{int(until)}:F>"))
        fresh = await db.get_ranking(ranking["id"]) or ranking       # Ping folgt mit „the start waits …“
        await self.post_qoda_card(guild, fresh, hint=t("rank_card_history_wait", until=f"<t:{int(until)}:F>"))
        return await db.get_ranking(ranking["id"]) or fresh

    async def wait_for_qoda_card(self, guild: discord.Guild, draft: dict, ranking: dict,
                                 now: Optional[float] = None) -> bool:
        """X14 [N]: Neu-Einfrieren hat eine Hand-Qoda-Allianz verloren - der Start wartet auf die Karte „Change Qoda“
        bis zu ihrer Frist (beantwortet: rank_qoda_submit macht den Start gleich fällig). Danach gilt der Vorschlag
        (Admin-Log). True = Start jetzt nicht ausführen."""
        until = ranking.get("qoda_wait_until")
        if not until or draft["status"] != "scheduled" or await db.draft_slots(draft["id"]):
            return False
        now = time.time() if now is None else now
        if now < until:
            if not ranking.get("card_message_id"):
                # Review R16 N5 (Opus): Karte fehlt (Post gescheitert oder geschlossen) - erneut posten, trotzdem warten
                await self.post_qoda_card(guild, ranking, hint=t("rank_card_wait_hint", until=f"<t:{int(until)}:F>"))
            if await db.update_draft(draft["id"], only_if={"status": "scheduled"}, begin_at=until):
                await self._admin(guild, t("rank_log_start_waits_qoda", season=draft["season"],
                                           until=f"<t:{int(until)}:F>"), ping=True)
            return True
        if await db.update_ranking(ranking["id"], only_if={"qoda_wait_until": until}, qoda_wait_until=None):
            entries, _r, _v = self.frozen(ranking)
            tag_of = {e.get("stfc_id"): e["tag"] for e in entries if e.get("stfc_id") is not None}
            fresh = await db.get_ranking(ranking["id"]) or ranking
            await self._admin(guild, t("rank_log_qoda_wait_over" if fresh.get("card_message_id")
                                       else "rank_log_qoda_wait_over_nocard", season=draft["season"],
                                       a=tag_of.get(ranking.get("qoda_a_id")) or "–",
                                       b=tag_of.get(ranking.get("qoda_b_id")) or "–"))
        return False

    async def tag_conflict_held(self, guild: discord.Guild, draft: dict, ranking: dict) -> bool:
        """Y7b [N]: ein Kürzel des Rankings trägt auf stfc.pro jetzt eine andere Allianz - der Start hält an (Karte mit
        Ping: „Apply rename now“ je Allianz, X19, oder „Start anyway“); ohne Entscheidung kein Start. Ohne stfc.pro
        keine Prüfung (dafür gibt es das Warten bzw. „Start unchecked“). True = angehalten."""
        accepted = await self.accepted_conflicts(draft["id"])
        pro = getattr(self.bot.get_cog("RenameCog"), "pro", None) if self.bot is not None else None
        if pro is None:
            return False
        try:
            found = await pro.alliances(stale_ok=False)
        except Exception:                                   # noqa: BLE001
            found = None
        cards = await db.open_cards(guild.id, draft["id"], "tag_conflict")
        conflicts = [c for c in tag_conflicts(self.frozen(ranking)[0], found, await self.bot_tags())
                     if (c["tag"], c["stfc_id"], c["other_id"]) not in accepted] if found else []
        if found and not conflicts:
            for card in cards:                              # inzwischen gelöst (z. B. von Hand übernommen)
                if await db.close_card(card["id"], "resolved"):
                    await self._strip_card(guild, card)
            return False
        if not conflicts:
            return bool(cards)                              # stfc.pro gerade weg: eine offene Karte hält weiter
        card_id = await db.hold_for_card(draft["id"], guild.id, "tag_conflict",
                                         data={"season": draft["season"], "conflicts": conflicts})
        card = await db.get_card(card_id) if card_id else None
        if card is not None and not card.get("message_id"):
            await self.post_registered_card(guild, card)
            await self._admin(guild, t("rank_log_dup_held", season=draft["season"],
                                       tags=", ".join(f"[{c['tag']}]" for c in conflicts)))
        return True

    @staticmethod
    async def accepted_conflicts(draft_id: int) -> set:
        """Review R16 N9 (Opus): „Start anyway“ gilt nur für die Konflikte auf der bestätigten Karte - ein später neu
        auftretender Konflikt (andere Allianz) hält den Start erneut an. -> {(Kürzel, stfc-ID, andere ID)}."""
        return {(c.get("tag"), c.get("stfc_id"), c.get("other_id"))
                for card in await db.closed_cards(draft_id, "tag_conflict", "start")
                for c in _json_of(card["data"], {}).get("conflicts") or () if isinstance(c, dict)}

    async def recheck_tag_conflicts(self, guild: discord.Guild, now: Optional[float] = None,
                                    periodic: bool = False) -> bool:
        """Y7b: nach „Apply rename now“ - ein wegen doppelten Kürzels angehaltener Start läuft weiter, sobald kein
        Konflikt mehr besteht (Karte zu, Start gleich fällig). Review R16 M2 (Sonnet): auch im Minutentakt (periodic,
        alle 30 Min, nur frische Daten) - z. B. wenn die andere Allianz ihr Kürzel wieder ändert. True = fortgesetzt."""
        draft = await db.current_draft(guild.id)
        cards = await db.open_cards(guild.id, draft["id"], "tag_conflict") if draft is not None else []
        if draft is None or draft["status"] != "scheduled" or not draft.get("ranking_id") or not cards:
            return False
        if periodic:
            now = time.time() if now is None else now
            last = self.__dict__.setdefault("_dup_recheck_at", {})
            if now - last.get(draft["id"], 0.0) < STFC_RETRY:
                return False
            last[draft["id"]] = now
        ranking = await db.get_ranking(draft["ranking_id"])
        pro = getattr(self.bot.get_cog("RenameCog"), "pro", None)
        try:
            found = await pro.alliances(stale_ok=not periodic) if pro is not None else None
        except Exception:  # noqa: BLE001 - stfc.pro weg: Karte bleibt
            found = None
        accepted = await self.accepted_conflicts(draft["id"])          # Review R16 N9
        if ranking is None or not found or [c for c in tag_conflicts(self.frozen(ranking)[0], found,
                                                                     await self.bot_tags())
                                            if (c["tag"], c["stfc_id"], c["other_id"]) not in accepted]:
            return False
        closed = await db.release_hold(draft["id"], "tag_conflict", "resolved", time.time(), None)
        if closed is None:
            return False
        for card in cards:
            if card["id"] in closed:
                await self._strip_card(guild, card)
        await self._admin(guild, t("rank_log_dup_resolved", season=draft["season"]))
        return True

    async def _post_tag_conflict_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        from bot401.cogs.rename import ApplyRenameButton     # rename importiert draft nicht, aber spät = sicher
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = card["data"] if isinstance(card["data"], dict) else _json_of(card["data"], {})
        lines = [t("rank_dup_line", tag=c["tag"], sid=c["stfc_id"], now=c.get("now_tag") or "?", other=c["other_id"])
                 for c in data.get("conflicts") or ()]
        view = discord.ui.View(timeout=None)
        for c in [c for c in data.get("conflicts") or () if c.get("now_tag")][:20]:   # Review R16 L4: bis 20
            if c.get("now_tag"):
                view.add_item(ApplyRenameButton(c["stfc_id"], t("btn_apply_rename_to", old=c["tag"], new=c["now_tag"])))
        view.add_item(TagConflictButton(card["id"]))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("rank_dup_t"), logs.ORANGE, [], description=t(
                                      "rank_dup_card", season=data.get("season", "?"), lines="\n".join(lines))),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def tag_conflict_click(self, interaction: discord.Interaction, card_id: int):
        """Y7b: „Start anyway“ - doppeltes Kürzel bewusst hinnehmen, Start gleich."""
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("scheduled",))
        if reason or not await db.close_card(card_id, "start"):
            await interaction.response.send_message(t(reason or "card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        draft = await db.get_draft(card["draft_id"])
        await self._admin(interaction.guild, t("rank_log_dup_start", season=draft["season"],
                                               user=interaction.user.mention), ping=True)
        await self.launch(interaction.guild, draft)

    async def hold_for_merge_new(self, guild: discord.Guild, draft: dict, ranking: dict, plan: dict,
                                 now: Optional[float] = None) -> bool:
        """F12 [N]: X + Y -> neue Allianz Z vor dem Start - kein automatischer Start. Je Fusion eine Admin-Karte mit
        Ping „Z gets the higher place“ / „Drop both“; ohne Antwort bis zur Frist (merge_card_deadline) bekommt Z den
        höheren Platz. True = Start angehalten (zurück auf „scheduled“, Start zur Frist erneut, Qoda-Karte wieder
        offen); False = alle Fristen vorbei, Vorgaben gespeichert - der Plan ist neu zu rechnen."""
        now = time.time() if now is None else now
        cards = {c["ref"]: c for c in await self.merge_new_cards(guild, draft["id"], ranking["id"])}
        until, new_cards, timed_out = None, [], []
        for ev in plan["merge_new"]:
            card = cards.get(str(ev["target_id"]))
            due = _json_of(card["data"], {}).get("until", 0) if card is not None else None
            if card is None:
                due = merge_card_deadline(now)
                new_cards.append((ev, due))
            elif now >= due:
                timed_out.append((card, ev))
                continue
            until = max(until or 0, due)
        for card, ev in timed_out:
            if await db.close_card(card["id"], "timeout"):
                await self._strip_card(guild, card)
                # Review R16 N4 (Opus): nur die Vorgabe dieses Ziels, atomar - eine gerade geklickte Wahl bleibt
                await db.set_merge_new_choice(ranking["id"], ev["target_id"], "z", only_unset=True)
                await self._admin(guild, t("rank_log_merge_new_timeout", season=draft["season"], target=ev["target_tag"],
                                           sources=", ".join(f"[{x[1]}]" for x in ev["sources"])))
        if until is None:
            return False
        if not await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled", begin_at=until):
            return True
        for card in cards.values():                         # Review R16 L3: Vorschau-Karte gehört jetzt zum Draft
            if card["draft_id"] is None:                    # (Klick startet ihn dann wie bei einer eigenen Karte)
                await db.update_card(card["id"], draft_id=draft["id"])
        for ev, due in new_cards:
            cid = await db.open_card(guild.id, draft["id"], "merge_new", ref=str(ev["target_id"]), data={
                "season": draft["season"], "ranking_id": ranking["id"], "target_id": ev["target_id"],
                "target": ev["target_tag"], "sources": [x[1] for x in ev["sources"]], "until": due})
            card = await db.get_card(cid)
            if card is not None:
                await self.post_registered_card(guild, card)
        if new_cards:
            await self._admin(guild, t("rank_log_merge_new_wait", season=draft["season"], until=f"<t:{int(until)}:F>"))
        fresh = await db.get_ranking(ranking["id"])
        if fresh is not None:
            await self.post_qoda_card(guild, fresh)
        return True

    async def merge_new_cards(self, guild: discord.Guild, draft_id: int, ranking_id: Optional[int]) -> List[dict]:
        """Offene F12-Karten des Drafts und - Review R16 L3 (Sonnet) - die aus der Vorschau (noch ohne Draft) für
        denselben Ranking-Datensatz."""
        out = []
        for card in await db.open_cards(guild.id, None, "merge_new"):
            if card["draft_id"] == draft_id or (card["draft_id"] is None and ranking_id is not None
                                                 and _json_of(card["data"], {}).get("ranking_id") == ranking_id):
                out.append(card)
        return out

    async def close_merge_new_cards(self, guild: discord.Guild, draft_id: int, reason: str,
                                    ranking_id: Optional[int] = None):
        """F12: offene Karten „Z gets the higher place / Drop both“ schließen (Start läuft, Fusion nicht mehr da)."""
        for card in await self.merge_new_cards(guild, draft_id, ranking_id):
            if await db.close_card(card["id"], reason):
                await self._strip_card(guild, card)

    async def _post_merge_new_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = _json_of(card["data"], {}) if not isinstance(card["data"], dict) else card["data"]
        view = discord.ui.View(timeout=None)
        view.add_item(MergeNewButton("z", card["id"], data["target"]))
        view.add_item(MergeNewButton("drop", card["id"]))
        role = _role(guild, await db.get_config(guild.id), "admin")
        sources = ", ".join(f"[{x}]" for x in data["sources"])
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("rank_merge_new_t"), logs.ORANGE, [], description=t(
                                      "rank_merge_new_card", season=data["season"], sources=sources,
                                      target=data["target"], until=f"<t:{int(data['until'])}:F>")),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def merge_new_click(self, interaction: discord.Interaction, card_id: int, act: str):
        """F12: Admin entscheidet X + Y -> Z - Wahl am Datensatz speichern, Karte zu; ist keine weitere Karte offen,
        startet der angehaltene Draft gleich (sonst zur Frist)."""
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        if card is not None and card["draft_id"] is None and \
                await db.ranking_started(_json_of(card["data"], {}).get("ranking_id") or 0):
            # Review R16 N3 (Opus): Karte aus der Vorschau - nach dem Start ändert sie den Datensatz nicht mehr
            if await db.close_card(card_id, "started"):
                await self._strip_card(interaction.guild, card)
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("scheduled",))
        if reason or not await db.close_card(card_id, act):
            await interaction.response.send_message(t(reason or "card_closed"), ephemeral=True)
            return
        data = _json_of(card["data"], {})
        what = t("rank_merge_new_what_z", target=data["target"]) if act == "z" else \
            t("rank_merge_new_what_drop", sources=", ".join(f"[{x}]" for x in data["sources"]))
        await interaction.response.edit_message(view=None)
        if data.get("ranking_id"):                          # Review R16 N4 (Opus): atomar je Ziel
            await db.set_merge_new_choice(data["ranking_id"], data["target_id"], act)
        await self._admin(interaction.guild, t("rank_log_merge_new_choice", season=data["season"], what=what,
                                               user=interaction.user.mention))
        draft = await db.get_draft(card["draft_id"]) if card.get("draft_id") else None
        if draft is not None and draft["status"] == "scheduled" and \
                not await db.open_cards(interaction.guild_id, draft["id"], "merge_new"):
            await self.launch(interaction.guild, draft)

    async def page_check_missing(self, guild: discord.Guild, draft: dict, ranking: dict, plan: dict,
                                 exclude_season: Optional[str] = None, now: Optional[float] = None) -> Optional[dict]:
        """R18-9 [N]: jede beim Start fehlende Allianz mit bekannter stfc.pro-ID über ihre eigene Seite nachprüfen.
        Seite mit Mitgliedern -> sie bleibt (start_keep, Plan neu); keine Antwort -> Start wartet 30 Min wie bei einem
        stfc.pro-Ausfall, nach WAIT_MIN_WINDOW zählt sie als fehlend (dann entscheiden die Admins über die Karte);
        404/leer -> fehlend (zweite Prüfung recheck_missing, dann Karte hold_for_missing). None = Start verschoben."""
        if not plan["dropped"]:
            return plan
        pro = getattr(self.bot.get_cog("RenameCog"), "pro", None)
        if pro is None or not hasattr(pro, "alliance_page"):
            return plan
        now = time.time() if now is None else now
        entries, _rosters, _values = self.frozen(ranking)
        id_of = {e["tag"]: e.get("stfc_id") for e in entries}
        decided = _json_of(ranking.get("start_missing"), {})
        found_ok, unreachable = [], []
        for tag in plan["dropped"]:
            sid = id_of.get(tag)
            if sid is None or decided.get(tag) == "drop":
                continue
            try:
                status, _players = await pro.alliance_page(sid)
            except Exception:  # noqa: BLE001 - wie keine Antwort
                status = "unreachable"
            if status == "ok":
                found_ok.append(tag)
            elif status == "unreachable":
                unreachable.append(tag)
        if found_ok:
            await db.add_start_keep(ranking["id"], found_ok)
            await self._admin(guild, t("rank_log_start_page_found", season=draft["season"],
                                       tags=", ".join(f"[{x}]" for x in found_ok)))
            ranking = await db.get_ranking(ranking["id"]) or ranking
            plan = await self.start_plan_from(guild, ranking, exclude_season=exclude_season)
        since = ranking.get("start_unreach_at")
        if not unreachable and since is not None:          # wieder erreichbar: nächster Ausfall zählt neu
            await db.update_ranking(ranking["id"], start_unreach_at=None)
        if unreachable and (since is None or now - since < WAIT_MIN_WINDOW):
            at = now + STFC_RETRY
            if not await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled",
                                         begin_at=at):
                return None
            if since is None:
                await db.update_ranking(ranking["id"], start_unreach_at=now)
            await self._admin(guild, t("rank_log_start_page_unreachable", season=draft["season"],
                                       tags=", ".join(f"[{x}]" for x in unreachable), when=f"<t:{int(at)}:t>"),
                              ping=since is None)
            fresh = await db.get_ranking(ranking["id"])
            if fresh is not None:
                await self.post_qoda_card(guild, fresh)
            return None
        return plan

    async def hold_for_missing(self, guild: discord.Guild, draft: dict, ranking: dict, plan: dict,
                               now: Optional[float] = None) -> bool:
        """R18-9 [N]: fehlt eine Allianz auch bei der zweiten Prüfung, fällt sie nicht von selbst weg - Admin-Karte mit
        Ping („Drop [TAG]“ / „Keep [TAG]“ je Allianz). Der Start wartet bis zur Frist (merge_card_deadline); ohne
        Antwort fällt sie dann weg wie bisher (R14) [A]. True = Start angehalten."""
        now = time.time() if now is None else now
        fresh_ranking = await db.get_ranking(ranking["id"]) or ranking      # Prüfrunde 18: Klick während des Starts
        decided = _json_of(fresh_ranking.get("start_missing"), {})
        if any(decided.get(tag) == "keep" for tag in plan["dropped"]):
            # ein „Keep“ kam nach der Planung an - Plan neu rechnen (Start gleich noch einmal)
            await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled", begin_at=now)
            return True
        pending = [tag for tag in plan["dropped"] if decided.get(tag) != "drop"]
        cards = await db.open_cards(guild.id, draft["id"], "start_missing")
        card = cards[0] if cards else None
        data = _json_of(card["data"], {}) if card is not None else {}
        if not pending:
            await self.close_start_missing_cards(guild, draft["id"], "resolved")
            return False
        if card is not None and set(pending) <= set(data.get("tags") or ()):
            if now < float(data.get("until") or 0):
                await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled",
                                      begin_at=float(data["until"]))
                await self.post_qoda_card(guild, fresh_ranking)     # Prüfrunde 18: Qoda bleibt änderbar
                return True
            if await db.close_card(card["id"], "timeout"):
                await self._strip_card(guild, card)
                dropped = [tag for tag in pending
                           if await db.set_start_missing_choice(ranking["id"], tag, "drop", only_unset=True)]
                after = _json_of((await db.get_ranking(ranking["id"]) or {}).get("start_missing"), {})
                if any(after.get(tag) == "keep" for tag in pending):    # gerade noch geklickt: neu planen
                    await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled",
                                          begin_at=now)
                    return True
                await self._admin(guild, t("rank_log_start_missing_timeout", season=draft["season"],
                                           tags=", ".join(f"[{x}]" for x in dropped or pending)))
            return False
        if card is not None and await db.close_card(card["id"], "superseded"):
            await self._strip_card(guild, card)
        until = merge_card_deadline(now)
        if not await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled", begin_at=until):
            return True
        entries, _rosters, _values = self.frozen(ranking)
        rank_of = {e["tag"]: e.get("rank") for e in entries}
        cid = await db.open_card(guild.id, draft["id"], "start_missing", ref=str(ranking["id"]), data={
            "season": draft["season"], "ranking_id": ranking["id"], "tags": pending,
            "ranks": {x: rank_of.get(x) for x in pending}, "until": until})
        fresh_card = await db.get_card(cid)
        if fresh_card is not None:
            await self.post_registered_card(guild, fresh_card)
        await self._admin(guild, t("rank_log_start_missing_wait", season=draft["season"], until=f"<t:{int(until)}:F>",
                                   tags=", ".join(f"[{x}]" for x in pending)), ping=True)
        fresh = await db.get_ranking(ranking["id"])
        if fresh is not None:
            await self.post_qoda_card(guild, fresh)
        return True

    async def close_start_missing_cards(self, guild: discord.Guild, draft_id: int, reason: str):
        """R18-9 (Prüfrunde 18): offene Karten „Drop/Keep“ schließen (alle entschieden, Allianz wieder da, Start)."""
        for card in await db.open_cards(guild.id, draft_id, "start_missing"):
            if await db.close_card(card["id"], reason):
                await self._strip_card(guild, card)

    def _start_missing_view(self, card: dict, decided: dict) -> discord.ui.View:
        data = _json_of(card["data"], {}) if not isinstance(card["data"], dict) else card["data"]
        view = discord.ui.View(timeout=None)
        shown = 0
        for i, tag in enumerate(data.get("tags") or ()):
            if tag in decided:
                continue
            if shown >= 12:                                 # höchstens 24 Knöpfe + „Drop all open“ je Karte
                break
            view.add_item(StartMissingButton("drop", card["id"], i, tag))
            view.add_item(StartMissingButton("keep", card["id"], i, tag))
            shown += 1
        if [x for x in data.get("tags") or () if x not in decided]:
            view.add_item(StartMissingButton("dropall", card["id"], 0))
        return view

    def _start_missing_text(self, data: dict, decided: dict) -> str:
        lines = [t("rank_start_missing_card", season=data.get("season", "?"), until=f"<t:{int(data.get('until') or 0)}:F>")]
        for tag in data.get("tags") or ():
            state = decided.get(tag)
            mark = "🗑️ dropped" if state == "drop" else "✅ kept" if state == "keep" else "⏳ open"
            lines.append(f"• [{tag}] (rank {(data.get('ranks') or {}).get(tag) or '?'}) - {mark}")
        return "\n".join(lines)

    async def _post_start_missing_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = _json_of(card["data"], {}) if not isinstance(card["data"], dict) else card["data"]
        ranking = await db.get_ranking(data.get("ranking_id") or 0) if data.get("ranking_id") else None
        decided = _json_of(ranking.get("start_missing"), {}) if ranking else {}
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("rank_start_missing_t"), logs.ORANGE, [],
                                                   description=self._start_missing_text(data, decided)),
                                  view=self._start_missing_view(card, decided),
                                  allowed_mentions=discord.AllowedMentions(roles=True))

    async def start_missing_click(self, interaction: discord.Interaction, card_id: int, act: str, index: int):
        """R18-9: Admin entscheidet je fehlende Allianz; sind alle entschieden, Karte zu und Start gleich."""
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        busy = card is not None and card["status"] == "open" and card.get("draft_id") and \
            ((await db.get_draft(card["draft_id"])) or {}).get("status") == "launching"
        if busy:                                            # Prüfrunde 18: der Start läuft gerade
            await interaction.response.send_message(t("card_try_again"), ephemeral=True)
            return
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("scheduled",))
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        data = _json_of(card["data"], {})
        tags = data.get("tags") or []
        if act == "dropall":
            ranking = await db.get_ranking(data["ranking_id"])
            already = _json_of(ranking.get("start_missing"), {}) if ranking else {}
            chosen = [x for x in tags if x not in already
                      and await db.set_start_missing_choice(data["ranking_id"], x, "drop", only_unset=True)]
            if not chosen:
                await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
                return
            tag, act = ", ".join(chosen), "drop"
        elif not 0 <= index < len(tags):
            await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
            return
        else:
            tag = tags[index]
            if not await db.set_start_missing_choice(data["ranking_id"], tag, act, only_unset=True):
                await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
                return
        ranking = await db.get_ranking(data["ranking_id"])
        decided = _json_of(ranking.get("start_missing"), {}) if ranking else {}
        left = [x for x in tags if x not in decided]
        done = not left and await db.close_card(card_id, "decided")
        await interaction.response.edit_message(
            embed=logs.embed(t("rank_start_missing_t"), logs.ORANGE, [],
                             description=self._start_missing_text(data, decided)),
            view=None if not left else self._start_missing_view(card, decided))
        await self._admin(interaction.guild, t("rank_log_start_missing_choice", season=data.get("season", "?"),
                                               tag=tag, what=t("rank_start_what_" + act),
                                               user=interaction.user.mention))
        draft = await db.get_draft(card["draft_id"]) if card.get("draft_id") else None
        if done and draft is not None and draft["status"] == "scheduled":
            await self.launch(interaction.guild, draft)

    async def recheck_missing(self, guild: discord.Guild, draft: dict, ranking: dict, plan: dict) -> bool:
        """Review R11 M4 [A-auto, Z34]: bis Paket 3 (Einzelprüfung 3.4) lässt der Start eine Allianz nur aus, wenn ihr
        Fehlen bestätigt ist - von der Überwachung W2 schon gemeldet oder bei einem zweiten Abruf 30 Min später
        wieder fehlend. Sonst zurück auf „scheduled“, Qoda-Karte wieder offen, Admin-Log. True = Start verschoben."""
        try:
            seen = set(json.loads(ranking.get("monitor_seen") or "[]"))
        except (TypeError, ValueError):
            seen = set()
        new = [tag for tag in plan["dropped"] if f"gone:{tag}" not in seen]
        if not new:
            return False
        at = time.time() + STFC_RETRY
        if not await db.update_draft(draft["id"], only_if={"status": "launching"}, status="scheduled", begin_at=at):
            return False
        # Review R12 N4: wer jetzt wieder da ist, braucht beim nächsten Fehlen wieder eine zweite Bestätigung
        present = {tag for _r, tag, _c in plan["slots"]} | {i.get("tag") for i in plan.get("initial_ranking") or ()}
        present |= {old for old, _new in plan.get("renamed") or ()}
        seen = {k for k in seen if not (k.startswith("gone:") and k[5:] in present)}
        await db.update_ranking(ranking["id"], monitor_seen=json.dumps(sorted(seen | {f"gone:{x}" for x in new})))
        await self._admin(guild, t("rank_log_start_recheck", season=draft["season"], when=f"<t:{int(at)}:t>",
                                   tags=", ".join(f"[{x}]" for x in new)), ping=True)
        fresh = await db.get_ranking(ranking["id"])
        if fresh is not None:
            await self.post_qoda_card(guild, fresh)
        return True

    async def start_failed(self, guild: discord.Guild, draft: dict, exc: Exception):
        """Start auf halbem Weg gescheitert: eigener Status "failed" (kein Weiterlaufen, /draft resume lehnt ab),
        Fristen und Erinnerungen aus, laute Meldung an die Admins. Weiter nur mit /draft cancel + /draft start."""
        log.error("Gebietswahl Saison %s: Start gescheitert", draft["season"], exc_info=exc)
        current = await db.get_draft(draft["id"])            # Review R11 N5: nie einen abgebrochenen Draft überschreiben
        if current is None or current["status"] in ("cancelled", "done") or not await db.update_draft(
                draft["id"], only_if={"status": current["status"]}, status="failed", qoda_remind_at=None):
            log.warning("Start gescheitert, Draft %s ist schon %s", draft["id"], current and current["status"])
            return
        for s in await db.draft_slots(draft["id"]):
            if s["deadline"] or s["remind_at"]:
                await db.update_slot(draft["id"], s["rank"], deadline=None, remind_at=None)
        await self._admin(guild, t("draft_log_start_failed", season=draft["season"],
                                   reason=f"{type(exc).__name__}: {exc}"[:300]), ping=True)
        try:                    # Review R15 M2 (Sonnet): der Start läuft allein, der Kanal ist evtl. schon geleert
            await self.say(guild, "draft_start_failed_public")
        except Exception:  # noqa: BLE001 - der öffentliche Hinweis darf die Meldung nie verhindern
            log.exception("Öffentlicher Hinweis zum gescheiterten Start nicht gepostet")

    async def kickoff(self, guild: discord.Guild, did: int, cleared: List[str]):
        config = await db.get_config(guild.id)
        try:
            saved = await self.capture_snapshot(guild, did)
            draft = await db.get_draft(did)
            slots = await db.draft_slots(did)
            season = draft["season"] if draft else "?"
            if saved >= len(slots):
                await self._admin(guild, t("draft_log_snapshot_saved", n=saved, total=len(slots), season=season))
            else:                               # laut: Erkennung deckt nur gespeicherte Allianzen ab, Nachholen läuft
                await self._admin(guild, t("draft_log_snapshot_missing", n=saved, total=len(slots), season=season),
                                  ping=True)
        except Exception:  # noqa: BLE001 - Snapshot darf den Draft-Start nie verhindern
            log.exception("stfc.pro Start-Snapshot für Draft %s fehlgeschlagen", did)
        await self.write_sheet(did)
        await self.post_ranking(guild, config, await db.get_draft(did))
        if cleared:
            await self._admin(guild, t("draft_log_cleared", channels=", ".join(cleared)))
        await self.refresh_qoda_history(guild)
        draft = await db.get_draft(did)
        if draft["qoda_a"] or draft["qoda_b"]:              # erst die Frage, dann der Status: kein "qoda" ohne Frage
            await self.ask_qoda(guild, config, draft)
            await db.update_draft(did, only_if={"status": "launching"}, status="qoda")
        elif await db.update_draft(did, only_if={"status": "launching"}, status="running"):
            await self.flush_pending_health_actions(guild, did)                  # R15 M2 (Opus): SPEC 3.5
            await self.next_turn(guild, did)

    # ---------- Kanäle für die neue Saison ----------
    async def clear_channel(self, channel: Optional[discord.TextChannel], keep=()) -> Optional[int]:
        """Alle Nachrichten löschen außer keep und angepinnten (ältere als 14 Tage einzeln - dauert etwas).
        Währenddessen darf niemand schreiben; danach gelten wieder genau die vorherigen Rechte."""
        if channel is None:
            return None
        locked = await self.lock_channel(channel)
        try:
            deleted = await channel.purge(limit=None, check=lambda m: m.id not in keep and not m.pinned,
                                          reason="401-Bot: new territory season")
        except discord.HTTPException as exc:
            log.warning("#%s nicht leerbar: %s", channel.name, exc)
            return None
        finally:
            if locked:
                await self.unlock_channel(channel.guild, channel.id)
        return len(deleted)

    async def lock_channel(self, channel: discord.TextChannel) -> bool:
        return await locks.lock_channel(channel, "401-Bot: locked while the channel is cleared")

    async def unlock_channel(self, guild: discord.Guild, channel_id: int, restore: bool = True):
        await locks.unlock_channel(guild, channel_id, restore)

    async def unlock_leftovers(self):
        await locks.unlock_leftovers(self.bot.guilds)

    async def reset_channels(self, guild: discord.Guild, config, keep_territory=()) -> List[str]:
        """Neue Saison: Draft-Kanal leer (bis auf keep_territory, z. B. die Rangliste beim Senats-Neustart), im
        Qoda-Kanal bleiben nur die beiden Karten. Die Diskussionskanäle bleiben unberührt (dort schreiben die
        Mitglieder). Normal beim Einfrieren (clear_for_freeze), beim Start nur ohne gepostete Rangliste."""
        out = []
        cards = tuple(int(config.get(key) or 0) for key in QODA_CARDS)
        for key, keep in (("territory", tuple(x for x in keep_territory if x)), ("qoda", cards)):
            channel = _channel(guild, config, key)
            n = await self.clear_channel(channel, keep)
            if n is not None:
                out.append(f"{channel.mention} ({n})")
        return out

    @staticmethod
    async def ranking_post_of(ranking_id: Optional[int]) -> Tuple[int, ...]:
        """ID der beim Einfrieren geposteten Rangliste als Tupel (leer ohne Post)."""
        ranking = await db.get_ranking(ranking_id) if ranking_id else None
        return (int(ranking["public_message_id"]),) if ranking and ranking.get("public_message_id") else ()

    async def clear_for_start(self, guild: discord.Guild, ranking_id: Optional[int]) -> List[str]:
        """Start: geräumt wurde schon beim Einfrieren (Nutzer 2026-12-24) - die Rangliste bleibt stehen. Nur ohne
        gepostete Rangliste (alter Datensatz, Start ohne Einfrieren, Post gescheitert) räumt der Start wie bisher."""
        if await self.ranking_post_of(ranking_id):
            return []
        return await self.reset_channels(guild, await db.get_config(guild.id))

    async def refresh_qoda_history(self, guild: discord.Guild, draft: Optional[dict] = None,
                                   ranking: Optional[dict] = None):
        """Zwei Karten oben im Qoda-Kanal (Regel 3.3): Auslegung der Rotation mit aktuellem Stand und die Historie.
        Sie werden bearbeitet statt neu gepostet; fehlt eine, kommen beide neu (Reihenfolge bleibt). ranking: beim
        Einfrieren (Nutzer 2026-12-24) - die Karte zeigt dann schon die Top 6 des neuen Rankings."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "qoda")
        if channel is None or not (self.sheet and self.sheet.client):
            return
        try:
            raw = await self.sheet.client.values(sheets.QODA)
            history, tops = sheets.parse_qoda_history(raw), sheets.parse_qoda_tops(raw)
            lost = sheets.parse_qoda_lost(raw)
        except Exception as exc:  # noqa: BLE001 - lieber alte Karten stehen lassen als leere posten
            log.warning("Qoda History nicht lesbar: %s", exc)
            return
        slots = await db.draft_slots(draft["id"]) if draft else None      # G2: Qoda im normalen Zug
        cards = [await self._qoda_rules_card(guild, history, draft, slots, tops, ranking),
                 self._qoda_history_card(history, draft, slots, lost)]
        ids = [int(config.get(key) or 0) for key in QODA_CARDS]
        if all(ids):
            try:
                for msg_id, embed in zip(ids, cards):
                    await channel.get_partial_message(msg_id).edit(embed=embed)
                return
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                log.warning("Qoda-Karten nicht bearbeitbar: %s", exc)
                return
        for msg_id in filter(None, ids):
            try:
                await channel.get_partial_message(msg_id).delete()
            except discord.HTTPException:
                pass
        new = {}
        for key, embed in zip(QODA_CARDS, cards):
            new[key] = str((await channel.send(embed=embed, allowed_mentions=NONE_MENTIONS)).id)
        await db.set_config(guild.id, new)

    async def _qoda_rules_card(self, guild: discord.Guild, history, draft: Optional[dict],
                               slots: Optional[List[dict]] = None,
                               tops: Optional[Dict[str, List[str]]] = None,
                               frozen: Optional[dict] = None) -> discord.Embed:
        """Nutzer 2026-12-24: „Last 3“ - die letzten 3 Seasons mit ihren Top 6 (Spalte „Top 6“ der Qoda History bzw.
        der laufende Draft), „Had their turn“ laufend über dieselben 3 Seasons, „Blocked“ nach 3.1.1. frozen: gerade
        eingefrorenes Ranking - dessen Season und Rangliste statt des letzten Drafts."""
        embed = discord.Embed(title=t("qoda_rules_title"), description=t("qoda_rules_text"),
                              color=discord.Color.dark_gold())
        base = None
        if frozen is not None:
            try:
                entries = sorted(json.loads(frozen.get("entries") or "[]"), key=lambda e: int(e["rank"]))
            except (TypeError, ValueError, KeyError):
                entries = []
            if entries:
                base = {"season": frozen["season"]}
                ranking = list(dict.fromkeys(e["tag"] for e in entries))
                draft, slots, current_top = None, None, ranking[:6]
        if base is None:
            base = draft or await db.latest_draft(guild.id)
            if base:
                base_slots = await db.draft_slots(base["id"])
                ranking = [s["tag"] for s in sorted(base_slots, key=lambda s: s["rank"])]
                current_top = season_top(base, base_slots)
        if base:
            rows = qoda_rows(history, draft, slots)
            done, held, _start = sheets.qoda_rotation(rows, ranking)
            tops = dict(tops or {})
            tops.setdefault(str(base["season"]).casefold(), current_top)
            tags = lambda xs: " · ".join(f"[{x}]" for x in xs) or "–"        # noqa: E731
            last = [t("qoda_rules_last_line", season=s, top6=tags(tops[s.casefold()])) if tops.get(s.casefold())
                    else t("qoda_rules_last_bare", season=s) for s, *_r in rows[-sheets.QODA_WINDOW:]] or ["  –"]
            top6 = ranking[:6]
            embed.add_field(name=t("qoda_rules_state"), inline=False, value=t(
                "qoda_rules_state_text", season=base["season"], top6=tags(top6), last="\n".join(last),
                done=tags(done), held=tags(sorted(held, key=lambda x: (top6 + [x]).index(x))))[:1024])
        return embed

    @staticmethod
    def _qoda_history_card(history, draft: Optional[dict], slots: Optional[List[dict]] = None,
                           lost: Optional[Dict[str, Set[str]]] = None) -> discord.Embed:
        lines = qoda_history_lines(history, draft, slots, lost)
        text = "\n".join(lines[-40:]) or t("qoda_history_empty")
        embed = discord.Embed(title=t("qoda_history_title"), description=text[:4000], color=discord.Color.gold())
        embed.set_footer(text=t("qoda_history_footer"))
        return embed

    async def post_ranking(self, guild: discord.Guild, config, draft: dict):
        """Zum Start: Rangliste mit Gebietszahlen, Qoda A/B und Ablauf - wie bisher von Hand gepostet."""
        slots = await db.draft_slots(draft["id"])
        pending_roe = set(await db.pending_roe_tags(guild.id))
        values = await self.draft_values(draft)                  # eingefrorene Bänder und Stunden (Review R9 H2)
        bands, hours = values["bands"] or tt.RANK_COUNTS, int(values["hours"])

        def build(lang):
            groups = []
            for low, high, count in bands:
                tags = [f"{pos(s)}. **[{s['tag']}]**" + (" (RoE pending)" if s["tag"] in pending_roe else "")
                        for s in slots if low <= pos(s) <= high]
                if tags:
                    groups.append(tl(lang, "draft_ranking_group", low=low, high=high, count=count,
                                     tags=" · ".join(tags)))
            if link:                                             # Nutzer 2026-12-24: Rangliste steht im Ranking-Post
                pending = [f"**[{s['tag']}]**" for s in slots if s["tag"] in pending_roe]
                groups = [tl(lang, "draft_ranking_pending", tags=" · ".join(pending))] if pending else []
            embed = discord.Embed(title=tl(lang, "draft_ranking_title", season=draft["season"]),
                                  color=discord.Color.blurple(), description="\n".join(groups) or None)
            if draft["qoda_a"] or draft["qoda_b"]:
                embed.add_field(name="👑 Qoda", value=tl(lang, "draft_ranking_qoda", a=draft["qoda_a"] or "–",
                                                          b=draft["qoda_b"] or "–"), inline=False)
            embed.add_field(name=tl(lang, "draft_ranking_how_title"),
                            value=tl(lang, "draft_ranking_how", hours=hours, remind=self.remind_hours()),
                            inline=False)
            if link:                                             # Rangliste vom Einfrieren steht weiter im Kanal
                embed.add_field(name="📋 Ranking", value=tl(lang, "draft_ranking_link", link=link), inline=False)
            embed.set_footer(text=tl(lang, "draft_footer", season=draft["season"]))
            embed.set_image(url="attachment://map.png")
            return None, embed

        # Nutzer 2026-12-24: die Rangliste mit stfc.pro-Screenshot vom Einfrieren bleibt stehen - hier nur der Link
        ranking = await db.get_ranking(draft["ranking_id"]) if draft.get("ranking_id") else None
        channel = _channel(guild, config, "territory") if config else None
        link = (f"https://discord.com/channels/{guild.id}/{channel.id}/{ranking['public_message_id']}"
                if ranking and ranking.get("public_message_id") and channel is not None else "")
        await self.post(guild, build, image=await self.image(slots, title=f"Season {draft['season']} - resources",
                                                             resources=True))

    # ---------- Qoda ----------
    async def ask_qoda(self, guild: discord.Guild, config, draft: dict):
        channel = _channel(guild, config, "qoda") or _channel(guild, config, "territory")
        view = discord.ui.View(timeout=None)
        ping = []
        for side, tag in (("a", draft["qoda_a"]), ("b", draft["qoda_b"])):
            if tag:
                view.add_item(QodaButton("keep", side, draft["id"], tag))
                view.add_item(QodaButton("pass", side, draft["id"], tag))
                ping += await self.first_ping(guild, tag)
        text = t("draft_qoda_question", season=draft["season"], a=draft["qoda_a"] or "–", b=draft["qoda_b"] or "–",
                 ping=" ".join(f"<@{u}>" for u in ping))
        hours = (await self.draft_values(draft)).get("hours") or self.hours()   # Z39: eine Zugzeit (eingefroren)
        now = time.time()
        await db.update_draft(draft["id"], qoda_remind_at=None,                  # Review R13 N3: vor dem Senden
                              qoda_force_at=now + float(hours) * HOUR)          # 4.2 U6.1: Frist wie ein Zug
        await self.schedule_qoda_reminders(guild, draft["id"], now, now + float(hours) * HOUR)
        msg = await channel.send(text, view=view,
                                 allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
        await db.update_draft(draft["id"], qoda_message_id=msg.id)
        for side, tag in (("a", draft["qoda_a"]), ("b", draft["qoda_b"])):
            if tag and not await self.contacts(guild, tag):                     # R22: niemand kann antworten
                await self.open_qoda_card(guild, draft, "qoda_nocontact", side, tag)

    async def schedule_qoda_reminders(self, guild: discord.Guild, draft_id: int, start: float, deadline: float):
        """4.2 U6.1 [A]: Erinnerungen nach 480 und 840 Min an die Seiten ohne Antwort (Erinnerungshelfer 5.4,
        friert in einer Pause ein)."""
        await db.cancel_reminders(kind="qoda_answer", draft_id=draft_id)
        raw = (self.sheet.settings if self.sheet else {}).get("qoda_remind_minutes")
        steps = [int(x) for x in raw] if isinstance(raw, (list, tuple)) and raw else list(QODA_REMIND_STEPS)
        await db.create_reminder(guild.id, "qoda_answer", "start", start, steps, deadline=deadline,
                                 ref=str(draft_id), draft_id=draft_id)

    async def open_qoda_card(self, guild: discord.Guild, draft: dict, kind: str, side: str, tag: str):
        cid = await db.open_card(guild.id, draft["id"], kind, ref=side, data={"side": side, "tag": tag,
                                                                              "season": draft["season"]})
        card = await db.get_card(cid)
        if card is not None:
            await self.post_registered_card(guild, card)

    async def _post_qoda_undo_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = _json_of(card["data"], {}) if not isinstance(card["data"], dict) else card["data"]
        view = discord.ui.View(timeout=None)
        undo = card["kind"] == "qoda_undo"
        view.add_item(QodaUndoButton("undo" if undo else "extend", card["id"], data.get("tag", "?")))
        draft = await db.get_draft(card["draft_id"]) if card.get("draft_id") else None
        when = f"<t:{int(draft['qoda_start_at'])}:F>" if draft and draft.get("qoda_start_at") else "–"
        text = t("draft_qundo_card" if undo else "draft_qnocontact_card", tag=data.get("tag", "?"),
                 season=data.get("season", "?"), when=when)
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_qundo_card_t" if undo else "draft_qnocontact_card_t"),
                                                   logs.ORANGE, [], description=text),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def qoda_undo_click(self, interaction: discord.Interaction, card_id: int, act: str):
        """V7/W1: Pass durch Fristablauf zurücknehmen (die Allianz wird neu gefragt, neue Frist) - nur in der
        Qoda-Phase, also bevor ein regulärer Zug gelaufen ist. R22: „Extend 8 h“ verlängert die Qoda-Frist."""
        guild = interaction.guild
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("qoda",))
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        data = _json_of(card["data"], {})
        side, tag = data.get("side"), data.get("tag")
        async with self.lock:
            draft = await db.get_draft(card["draft_id"])
            hours = float((await self.draft_values(draft)).get("hours") or self.hours())
            now = time.time()
            if act == "undo":
                # Y10: steht noch eine zweite Undo-Karte offen, bleibt der Fensterzeitpunkt
                other_open = any(c["id"] != card_id for c in await db.open_cards(guild.id, draft["id"], "qoda_undo"))
                if not await db.update_draft(draft["id"], only_if={"status": "qoda", f"{side}_choice": "timeout"},
                                             **{f"{side}_choice": "pending"},
                                             qoda_start_at=draft.get("qoda_start_at") if other_open else None,
                                             qoda_force_at=now + hours * HOUR):
                    await interaction.response.send_message(t("card_closed"), ephemeral=True)
                    return
                deadline = now + hours * HOUR
            else:
                if draft.get(f"{side}_choice") != "pending":   # Review R17 N4: Seite hat schon geantwortet
                    if await db.close_card(card_id, "answered"):
                        await self._strip_card(guild, card)
                    await interaction.response.send_message(t("card_closed"), ephemeral=True)
                    return
                deadline = max(draft.get("qoda_force_at") or now, now) + 8 * HOUR
                await db.update_draft(draft["id"], qoda_force_at=deadline)
            await db.close_card(card_id, act)
        await interaction.response.edit_message(view=None)
        await self.schedule_qoda_reminders(guild, draft["id"], now, deadline)
        if act == "undo":
            await self._admin(guild, t("draft_log_qundo", user=interaction.user.mention, tag=tag))
            await self.say(guild, "draft_qoda_reopened", tag=tag, when=f"<t:{int(deadline)}:F>",
                           notify=await self.first_ping(guild, tag))
        else:
            await self._admin(guild, t("draft_log_qextend", user=interaction.user.mention, tag=tag,
                                       when=f"<t:{int(deadline)}:F>"))

    async def qoda_timeout(self, guild: discord.Guild, draft: dict):
        """4.2 U6.1 [N]: keine Qoda-Antwort bis zur Frist - zählt als Pass (3.4.3), Admin-Log. Danach Rücknahme-Fenster
        (W1): die Gebietswahl beginnt erst zum nächsten 06:00/18:00 UTC (mind. 2 h), Karte „Undo timeout pass“."""
        timed: List[Tuple[str, str]] = []
        async with self.lock:
            fresh = await db.get_draft(draft["id"])
            if fresh is None or fresh["status"] != "qoda" or (fresh.get("qoda_force_at") or 0) > time.time():
                return
            for side in ("a", "b"):
                if fresh[f"qoda_{side}"] and fresh[f"{side}_choice"] == "pending" and \
                        await db.update_draft(fresh["id"], only_if={"status": "qoda", f"{side}_choice": "pending"},
                                              **{f"{side}_choice": "timeout"}):
                    timed.append((side, fresh[f"qoda_{side}"]))
            fresh = await db.get_draft(fresh["id"])
            if not timed:
                return
            # X2: „Undo timeout pass“ einmal je Allianz und Draft - wer schon zurückgenommen wurde, bekommt keine Karte
            undone = {_json_of(c["data"], {}).get("tag") for c in await db.closed_cards(fresh["id"], "qoda_undo", "undo")}
            with_card = [(side, tag) for side, tag in timed if tag not in undone]
            again = [tag for _side, tag in timed if tag in undone]
            window = bool(with_card) or bool(await db.open_cards(guild.id, fresh["id"], "qoda_undo"))
            started = False
            if "pending" not in (fresh["a_choice"], fresh["b_choice"]):
                now = time.time()
                if window:
                    start_at = fresh.get("qoda_start_at")
                    if not start_at or start_at <= now:
                        # Y10: ab dem geplanten Fristende (Sekunden Verzug ändern das Fenster nicht)
                        start_at = undo_window_start(fresh.get("qoda_force_at") or now)
                        if start_at <= now:
                            start_at = undo_window_start(now)
                    await db.update_draft(fresh["id"], qoda_start_at=start_at)
                else:                                   # keine Rücknahme mehr möglich: Gebietswahl beginnt
                    started = await db.update_draft(fresh["id"], only_if={"status": "qoda"}, status="running",
                                                    qoda_start_at=None)
        tags = ", ".join(f"[{x}]" for _s, x in timed)
        await self.say(guild, "draft_qoda_timeout_pass", tags=tags)
        for side, _tag in timed:                        # Review R17 N4: „Extend 8 h“ dieser Seite ist vorbei
            await self._close_side_card(guild, fresh["id"], "qoda_nocontact", side, "timeout")
        if with_card:
            await self._admin(guild, t("draft_log_qoda_timeout", season=fresh["season"],
                                       tags=", ".join(f"[{x}]" for _s, x in with_card)))
        if again:
            await self._admin(guild, t("draft_log_qoda_timeout_again", season=fresh["season"],
                                       tags=", ".join(f"[{x}]" for x in again)))
        for side, tag in with_card:
            await self.open_qoda_card(guild, fresh, "qoda_undo", side, tag)
        if started:
            await self.begin_after_qoda(guild, fresh["id"])

    async def _close_side_card(self, guild: discord.Guild, draft_id: int, kind: str, side: str, reason: str):
        """Offene Qoda-Karte einer Seite schließen und ihre Knöpfe entfernen."""
        for card in await db.open_cards(guild.id, draft_id, kind):
            if card.get("ref") == side and await db.close_card(card["id"], reason):
                await self._strip_card(guild, card)

    async def qoda_window_over(self, guild: discord.Guild, draft: dict):
        """4.2 W1: Rücknahme-Fenster vorbei - Undo-Karten schließen, Gebietswahl beginnt."""
        async with self.lock:
            if not await db.update_draft(draft["id"], only_if={"status": "qoda", "qoda_start_at": draft["qoda_start_at"]},
                                         status="running", qoda_start_at=None):
                return
        await self.begin_after_qoda(guild, draft["id"])

    async def begin_after_qoda(self, guild: discord.Guild, draft_id: int):
        """Qoda-Phase vorbei (Status schon „running“): Frage-Knöpfe weg, Karten zu, Historie, Nachholen, erster Zug."""
        await self._end_qoda_phase(guild, draft_id)
        await self.flush_pending_health_actions(guild, draft_id)
        await self.next_turn(guild, draft_id)

    async def _end_qoda_phase(self, guild: discord.Guild, draft_id: int):
        """Aufräumen am Ende der Qoda-Phase: Erinnerungen weg, Karten „Undo timeout pass“/„Extend 8 h“ zu,
        Frage-Knöpfe weg, Historie."""
        await db.cancel_reminders(kind="qoda_answer", draft_id=draft_id)
        for card in await db.open_cards(guild.id, draft_id):
            if card["kind"] in ("qoda_undo", "qoda_nocontact") and await db.close_card(card["id"], "started"):
                await self._strip_card(guild, card)
        fresh = await db.get_draft(draft_id)
        await self._strip_qoda_question(guild, fresh)
        await self.refresh_qoda_history(guild, fresh)

    async def qoda_answer(self, interaction: discord.Interaction, draft_id: int, side: str, act: str):
        draft = await db.get_draft(draft_id)
        tag = draft and draft[f"qoda_{side}"]
        if draft and draft["status"] == "paused" and draft["paused_from"] == "qoda":
            await interaction.response.send_message(tu(interaction, "draft_click_paused"), ephemeral=True)
            return
        if not draft or draft["status"] != "qoda" or draft[f"{side}_choice"] != "pending":
            late = bool(draft) and draft["status"] == "qoda" and draft[f"{side}_choice"] == "timeout"   # X2
            await interaction.response.send_message(tu(interaction, "draft_qoda_deadline_passed" if late
                                                       else "draft_qoda_done"), ephemeral=True)
            return
        if not await self.may_act(interaction.user, tag):
            await interaction.response.send_message(tu(interaction, "draft_not_yours", tag=tag), ephemeral=True)
            return
        await interaction.response.defer()
        started = False
        async with self.lock:
            if not await db.update_draft(draft_id, only_if={"status": "qoda", f"{side}_choice": "pending"},
                                         **{f"{side}_choice": act}):
                now_draft = await db.get_draft(draft_id)       # Review R12 N2 (Sonnet): gerade pausiert?
                paused = bool(now_draft) and now_draft["status"] == "paused" and now_draft["paused_from"] == "qoda"
                await interaction.followup.send(tu(interaction, "draft_click_paused" if paused else "draft_qoda_done"),
                                                ephemeral=True)
                return
            draft = await db.get_draft(draft_id)
            if "pending" not in (draft["a_choice"], draft["b_choice"]):
                # W1/Y10: steht noch eine „Undo timeout pass“-Karte offen, erst nach dem Rücknahme-Fenster
                if await db.open_cards(interaction.guild.id, draft_id, "qoda_undo"):
                    if (draft.get("qoda_start_at") or 0) <= time.time():
                        await db.update_draft(draft_id, qoda_start_at=undo_window_start(time.time()))
                elif await db.update_draft(draft_id, only_if={"status": "qoda"}, status="running",
                                           qoda_start_at=None):
                    started = True
        await self._close_side_card(interaction.guild, draft_id, "qoda_nocontact", side, "answered")   # R17 N4
        key = "draft_qoda_answer_keep" if act == "keep" else "draft_qoda_answer_pass"
        try:                          # Review R15 M1 (Opus): ein Postfehler hält die Runde nicht an
            await interaction.channel.send(t(key, tag=tag, user=interaction.user.mention),
                                           allowed_mentions=NONE_MENTIONS)
        except (discord.HTTPException, AttributeError):
            log.exception("Qoda-Antwort nicht öffentlich gepostet")
            await self._admin(interaction.guild, t("draft_log_qoda_post_failed", tag=tag))   # Z50 [N]
            await self.queue_announcement(interaction.guild, draft_id, "qoda", key=key, tag=tag,
                                          user=interaction.user.mention,
                                          channel_id=cid if isinstance(cid := getattr(interaction.channel, "id", None),
                                                                       int) else None)
        if started:
            try:
                await interaction.message.edit(view=None)
            except discord.HTTPException:
                pass
            await self.begin_after_qoda(interaction.guild, draft_id)              # R15 M2 (Opus): SPEC 3.5

    # ---------- Zug ----------
    async def next_turn(self, guild: discord.Guild, draft_id: int):
        """Nächsten Zug öffnen. Statuswechsel laufen unter self.lock + only_if - so öffnen Neustart, pause/undo und
        parallele Aktionen nie denselben Zug zweimal. Schleife statt Rekursion bei NO_T1."""
        while True:
            full_breaks_42: List[dict] = []
            async with self.lock:
                draft = await db.get_draft(draft_id)
                if not draft or draft["status"] != "running":
                    return
                slots = await db.draft_slots(draft_id)
                if any(s["status"] == "active" for s in slots):
                    return
                slot = next_slot(draft, slots)
                if slot is None:
                    if await db.pending_merge_choices(draft_id):   # 2b: auf offene 24-h-Fusionskarte warten!
                        return
                    action = ("finish", None)
                else:
                    role = qoda_role(draft, slot["tag"])
                    values = await self.draft_values(draft)
                    min_tier = int(values["min_tier"])
                    rank_count = band_count(values["bands"], pos(slot))
                    q_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
                    roles = {"qoda": role, "qoda_taken": q_taken}       # Review R14 M2: mit den Qoda-Vorgaben
                    possible = self.map.max_possible(rank_count, taken_by(slots),
                                                     reach=reach_of(slots, slot["rank"]), min_tier=min_tier, **roles)
                    unavoidable = not possible
                    if unavoidable:
                        possible = self.map.max_possible(rank_count, taken_by(slots), strict=False, **roles)
                    elif possible < rank_count:
                        # Review R12 H1 [A-auto, Z40]: bis 2.7 nie still kürzen - mehr nur mit 4.2-Verstoß möglich:
                        # die höchste mögliche Zahl bleibt, Wahl mit Warnung und Bestätigung, Admin-Log.
                        # Review R15 (Sonnet): auch wenn selbst ohne 4.2 nicht die volle Zahl geht
                        loose = self.map.max_possible(rank_count, taken_by(slots), strict=False, **roles)
                        if loose > possible:
                            possible, unavoidable = loose, True
                            full_breaks_42.append(slot)
                    if not possible:
                        if not await db.update_slot(draft_id, slot["rank"], only_if={"status": "waiting"},
                                                    status=NO_T1, deadline=None, qoda=role):
                            return
                        action = ("no_t1", slot)
                    elif not any(s["status"] == "waiting" and s["rank"] != slot["rank"] for s in slots):
                        action = ("maybe_auto", (draft, slots, slot, role, rank_count, possible, unavoidable))
                    else:
                        deadline = time.time() + (slot.get("resume_left") or int(values["hours"]) * HOUR)   # R17-2
                        if not await db.update_slot(draft_id, slot["rank"], only_if={"status": "waiting"},
                                                    status="active", deadline=deadline, qoda=role, resume_left=None,
                                                    count=possible, remind_at=await self.check_remind(guild, draft_id),
                                                    **turn_fields(unavoidable and bool(possible))):
                            return
                        self._turn_opened[(draft_id, slot["rank"])] = time.time()
                        action = ("turn", (draft, slot["rank"], await db.draft_slots(draft_id),
                                           possible < rank_count, unavoidable and bool(possible)))
            kind, payload = action
            for broken in full_breaks_42 if kind in ("maybe_auto", "turn") else ():
                await self._admin(guild, t("draft_log_full_breaks_42", tag=broken["tag"], rank=pos(broken)))
            if kind == "finish":
                await self.finish(guild, draft_id)
                return
            if kind == "no_t1":
                await self.say(guild, "draft_no_pick", tag=payload["tag"], rank=pos(payload))
                await self._admin(guild, t("draft_log_no_pick", tag=payload["tag"], rank=pos(payload)))
                await self.write_sheet(draft_id)
                continue
            if kind == "maybe_auto":
                draft, slots, slot, role, rank_count, possible, unavoidable = payload
                # Paket 8.1: automatisch nur mit voller Zahl ohne 4.2-Verstoß (sonst normale Zugkarte)
                if possible == rank_count and not unavoidable and \
                        await self.auto_assign(guild, draft, slots, slot, role, possible, strict=True):
                    continue
                async with self.lock:
                    fresh_draft = await db.get_draft(draft_id)
                    fresh_slots = await db.draft_slots(draft_id)
                    if not fresh_draft or fresh_draft["status"] != "running" or \
                            any(s["status"] == "active" for s in fresh_slots):
                        return
                    deadline = time.time() + (slot.get("resume_left") or await self.turn_hours(draft) * HOUR)
                    if not await db.update_slot(draft_id, slot["rank"], only_if={"status": "waiting"},
                                                status="active", deadline=deadline, qoda=role, resume_left=None,
                                                count=possible, remind_at=await self.check_remind(guild, draft_id),
                                                **turn_fields(unavoidable and bool(possible))):
                        return
                    self._turn_opened[(draft_id, slot["rank"])] = time.time()
                    fresh_slots = await db.draft_slots(draft_id)
                await self.post_turn(guild, fresh_draft, next(s for s in fresh_slots if s["rank"] == slot["rank"]),
                                     fresh_slots, reduced=possible < rank_count,
                                     note=("draft_turn_deadend", {}) if unavoidable and possible else None)
                await self.write_sheet(draft_id)
                self.spawn_feasible(draft_id)                        # 2.7: Neuberechnung im Hintergrund
                return
            draft, rank, fresh_slots, reduced, is_unavoidable = payload
            await self.post_turn(guild, draft, next(s for s in fresh_slots if s["rank"] == rank), fresh_slots,
                                 reduced=reduced, note=("draft_turn_deadend", {}) if is_unavoidable else None)
            await self.write_sheet(draft_id)
            self.spawn_feasible(draft_id)                            # 2.7: Neuberechnung im Hintergrund
            return

    async def strictness(self, picks: Sequence[str], slot: dict, taken: Set[str], qoda_taken: List[str],
                         reach: Optional[int], min_tier: int) -> Tuple[bool, Optional[int]]:
        """Prüf-Strenge zu Regel 4.2 für eine Abgabe (Z40/Z43): streng, wenn die volle Zahl ohne Verstoß geht oder es
        für die gewählte Größe eine Wahl ohne Verstoß gibt; sonst nur so wenig Verstoß wie unvermeidbar (least)."""
        if self.map.max_possible(slot["count"], taken, reach=reach, min_tier=min_tier, qoda=slot["qoda"],
                                 qoda_taken=qoda_taken) == slot["count"]:
            return True, None
        k = len(set(picks))
        least = await asyncio.to_thread(self.map.least_isolated, k, set(taken), slot["qoda"], qoda_taken, reach,
                                        min_tier) if 1 <= k <= slot["count"] else None   # R14 N1: zu groß -> Zahlfehler
        return (True, None) if least == 0 else (False, least)

    async def auto_assign(self, guild: discord.Guild, draft: dict, slots: List[dict], slot: dict, role: Optional[str],
                          count: int, strict: bool) -> bool:
        """Letzte Allianz mit genau einer gültigen Auswahl: ohne Zug, Ping und Frist direkt zuteilen (To-do 38,
        Nutzer 2026-12-19: nur der letzte Rang). Gleiche Prüfung wie bei einer Abgabe (strict/reach, Qoda)."""
        if any(s["status"] == "waiting" and s["rank"] != slot["rank"] for s in slots):
            return False
        taken = taken_by(slots)
        qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
        values = await self.draft_values(draft)
        min_tier = int(values["min_tier"])
        options = await asyncio.to_thread(suggest.candidates, self.map, count, taken, role, qoda_taken,
                                          strict=strict, reach=reach_of(slots, slot["rank"]), min_tier=min_tier)
        if len(options) != 1:
            return False
        picks = sorted(options[0])
        async with self.lock:
            fresh_draft = await db.get_draft(draft["id"])
            fresh_slots = await db.draft_slots(draft["id"])
            if not fresh_draft or fresh_draft["status"] != "running" or taken_by(fresh_slots) != taken or \
                    any(s["status"] == "active" for s in fresh_slots):
                return False
            if not await db.update_slot(draft["id"], slot["rank"], only_if={"status": "waiting"}, status="done",
                                        picks=json.dumps(picks), picked_at=time.time(), picked_by=None, deadline=None,
                                        qoda=role, count=count, allowed=band_count(values["bands"], pos(slot))):
                return False
            slots = await db.draft_slots(draft["id"])
        names = self.map.names(picks)
        await self._admin(guild, t("draft_log_auto", tag=slot["tag"], rank=pos(slot), names=names))
        try:                          # Review R16 M6 (Sonnet): Postfehler wie bei einer Wahl nachholen (Z50)
            await self.post_auto(guild, draft, slots, slot, picks)
        except Exception:  # noqa: BLE001
            log.exception("Automatische Zuteilung für [%s] nicht öffentlich gepostet", slot["tag"])
            await self._admin(guild, t("draft_log_post_failed", tag=slot["tag"], rank=pos(slot)))
            await self.queue_announcement(guild, draft["id"], "auto", rank=slot["rank"])
        await self.write_sheet(draft["id"])
        return True

    async def post_auto(self, guild: discord.Guild, draft: dict, slots: List[dict], slot: dict, picks: List[str],
                        late: bool = False):
        """Öffentliche Meldung einer automatischen Zuteilung (letzter Rang). late: Nachholung (Z50)."""
        names = self.map.names(picks)

        def build(lang):
            lines = [tl(lang, "draft_auto_text", names=names), tl(lang, "draft_map_link", url=self.link(draft, slots))]
            if late:
                lines.append(tl(lang, "draft_posted_late"))
            embed = discord.Embed(title=tl(lang, "draft_auto_title", tag=slot["tag"], rank=pos(slot)),
                                  description="\n".join(lines), color=discord.Color.green())
            embed.set_image(url="attachment://map.png")
            return None, embed

        if await self.post(guild, build, image=await self.image(slots, picks, f"Season {draft['season']}")) is None:
            raise LookupError("territory channel missing")

    async def active_restart_vote(self, guild: discord.Guild, draft: dict) -> Optional[Tuple[int, str]]:
        """Liefert (vote_id, link), solange eine Neustart-Abstimmung für diesen Draft noch läuft; sonst None."""
        vid = draft.get("restart_vote_id")
        if not vid:
            return None
        v = await db.get_vote(vid)
        if v is None or v["status"] != "running":
            return None
        opts = json.loads(v["settings"]) if v.get("settings") else {}
        ch = guild.get_channel(int(opts.get("channel") or 0))
        link = ch.get_partial_message(v["message_id"]).jump_url if ch and v.get("message_id") else f"VOTE-{vid:04d}"
        return vid, link

    async def post_turn(self, guild: discord.Guild, draft: dict, slot: dict, slots: List[dict], reduced=False,
                        note: Optional[Tuple[str, dict]] = None, ping_all: bool = False):
        """note: (Textschlüssel, Werte) für einen Hinweis über dem Zug (in beiden Sprachen).
        ping_all: Territory, Admiral und Vize pingen (G1 B-Kette), sonst nur first_ping."""
        if ping_all:
            ping = list(dict.fromkeys(u for group in await self.contact_groups(guild, slot["tag"]) for u in group))
        else:
            ping = await self.first_ping(guild, slot["tag"])
        role = slot["qoda"]
        restart_vote = await self.active_restart_vote(guild, draft)
        roe_pending = slot["tag"] in set(await db.pending_roe_tags(guild.id))

        def build(lang):
            lines = [tl(lang, "draft_turn_text" + ("_one" if slot["count"] == 1 else ""), count=slot["count"], when=f"<t:{int(slot['deadline'])}:F>",
                        rel=f"<t:{int(slot['deadline'])}:R>")]
            if note:
                lines.insert(0, tl(lang, note[0], **note[1]))
            if restart_vote:
                lines.insert(0, tl(lang, "draft_turn_restart_vote", link=restart_vote[1]))
            if reduced:
                lines.append(tl(lang, "draft_turn_reduced" + ("_one" if slot["count"] == 1 else ""), count=slot["count"], rank=pos(slot)))
            least = 2 if role in ("A", "B", "solo") else 1   # Qoda A/B: Qoda bzw. Nujord + eins (3.5); solo: Qoda + T1
            if slot["count"] > least and not (note and note[0] == "draft_turn_deadend"):   # R17 N10: steht schon da
                lines.append(tl(lang, "draft_turn_fewer", min=least))
            if role == "A":
                lines.append(tl(lang, "draft_turn_qoda_a"))
            elif role == "B":
                lines.append(tl(lang, "draft_turn_qoda_b"))
            elif role == "solo" or slot["tag"] in holders(draft):
                lines.append(tl(lang, "draft_turn_qoda_first"))
            lines.append(tl(lang, "draft_map_link", url=self.link(draft, slots)))
            title = tl(lang, "draft_turn_title", tag=slot["tag"], rank=pos(slot))
            if roe_pending:
                title += " (RoE pending)"
            embed = discord.Embed(title=title, description="\n".join(lines), color=discord.Color.blurple())
            embed.set_image(url="attachment://map.png")
            embed.set_footer(text=tl(lang, "draft_footer", season=draft["season"]))
            return " ".join(f"<@{u}>" for u in ping) or f"[{slot['tag']}]", embed

        view = discord.ui.View(timeout=None)
        view.add_item(SubmitButton(draft["id"], slot["rank"]))
        view.add_item(SuggestButton("community", draft["id"], slot["rank"]))
        view.add_item(SuggestButton("isogenite", draft["id"], slot["rank"]))
        if slot.get("deadend") and not slot.get("full_ok"):          # 2.7: Sackgasse - Hilfe auf der Zugkarte
            view.add_item(HelpButton(draft["id"], slot["rank"], draft.get("revision") or 0, "d"))
        msg = await self.post(guild, build, image=await self.image(slots, title=f"Season {draft['season']}"),
                              view=view, ping=ping)
        if msg is None:
            return
        await db.update_slot(draft["id"], slot["rank"], turn_message_id=msg.id)

    # ---------- Abgabe ----------
    async def open_submit(self, interaction: discord.Interaction, draft_id: int, rank: int):
        draft = await db.get_draft(draft_id)
        slot = next((s for s in await db.draft_slots(draft_id) if s["rank"] == rank), None) if draft else None
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await interaction.response.send_message(tu(interaction, _inactive_key(draft, slot)), ephemeral=True)
            return
        if not await self.may_act(interaction.user, slot["tag"]):
            await interaction.response.send_message(tu(interaction, "draft_not_yours", tag=slot["tag"]), ephemeral=True)
            return
        await interaction.response.send_modal(SubmitModal(self, draft_id, rank, slot["tag"], slot["count"], lang_of(interaction.locale)))

    def parse(self, text: str, tag: str, taken: set, lang: str = "en") -> Tuple[List[str], List[str]]:
        """Gebietsnamen oder territory.lol-Link -> (Gebiete, Probleme)."""
        if "territory.lol" in text and "d=" in text:
            url = next(w for w in text.split() if "territory.lol" in w)
            try:
                entries = self.map.decode_link(url)
            except (ValueError, UnicodeDecodeError):
                return [], [tl(lang, "draft_bad_link")]
            mine = {k: v for k, v in entries.items() if tt._key(k) == tt._key(tag)}
            if not mine:
                mine = {k: v for k, v in entries.items() if set(v) - taken}
            if len(mine) != 1:
                return [], [tl(lang, "draft_link_which", tag=tag)]
            return list(dict.fromkeys(next(iter(mine.values())))), []   # R8: doppeltes Gebiet zählt einmal
        tids, unknown = self.map.parse_names(text)
        return tids, ([tl(lang, "draft_unknown", names=", ".join(tt.tr_msg(u, lang) for u in unknown))]
                      if unknown else [])

    # ---------- Vorschlag per Klick ----------
    async def suggest(self, interaction: discord.Interaction, draft_id: int, rank: int, mode: str):
        draft = await db.get_draft(draft_id)
        slots = await db.draft_slots(draft_id) if draft else []
        slot = next((s for s in slots if s["rank"] == rank), None)
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await interaction.response.send_message(tu(interaction, _inactive_key(draft, slot)), ephemeral=True)
            return
        if not await self.may_act(interaction.user, slot["tag"]):
            await interaction.response.send_message(tu(interaction, "draft_not_yours", tag=slot["tag"]), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
        values = await self.draft_values(draft)
        min_tier, taken = int(values["min_tier"]), taken_by(slots)
        count = slot["count"]
        if slot.get("deadend") and not slot.get("full_ok"):        # 2.7 F11: Vorschlag ohne 4.2-Verstoß
            count = self.map.max_possible(count, taken, reach=reach_of(slots, rank), min_tier=min_tier,
                                          qoda=slot["qoda"], qoda_taken=qoda_taken) or count
        keep_full = None
        if min_tier <= 1:                                            # 2.6 Stufe 1: nur ohne Fehlbestand [A]
            later = upcoming_turns(draft, slots, rank, values["bands"])
            done_a = list(qoda_taken)

            def keep_full(sub):
                return self.map.can_fill_ordered(later, taken | set(sub), min_tier,
                                                 list(sub) if slot["qoda"] == "A" else done_a, time.time() + 10)
        async with self.search:
            picks = await asyncio.to_thread(suggest.suggest, self.map, mode, count, taken, slot["qoda"], qoda_taken,
                                            upcoming(draft, slots, rank, values["bands"]), reach_of(slots, rank),
                                            min_tier, keep_full)
            hint = keep_full is not None and picks is not None and \
                await asyncio.to_thread(keep_full, frozenset(picks)) is False
        if not picks:
            await interaction.followup.send(tu(interaction, "draft_suggest_none"), ephemeral=True)
            return
        intro = tu(interaction, f"draft_suggest_{mode}") + ("\n" + tu(interaction, "draft_suggest_short_hint")
                                                             if hint else "")
        await self.check_submission(interaction, draft_id, rank, ", ".join(self.map.territories[x].name for x in picks),
                                    intro=intro)

    async def check_submission(self, interaction: discord.Interaction, draft_id: int, rank: int, text: str,
                               intro: str = ""):
        draft = await db.get_draft(draft_id)
        slots = await db.draft_slots(draft_id)
        slot = next((s for s in slots if s["rank"] == rank), None)
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await interaction.followup.send(tu(interaction, _inactive_key(draft, slot)), ephemeral=True)
            return
        taken = taken_by(slots)
        picks, problems = self.parse(text, slot["tag"], taken, lang_of(interaction.locale))
        if problems:
            await interaction.followup.send(_fit("\n".join(problems)), ephemeral=True)
            return
        qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
        reach = reach_of(slots, rank)
        min_tier = int((await self.draft_values(draft))["min_tier"])
        strict, least = await self.strictness(picks, slot, taken, qoda_taken, reach, min_tier)
        errors, hints = self.map.validate(picks, slot["count"], taken, slot["qoda"], qoda_taken, strict=strict,
                                          reach=reach, min_tier=min_tier, least=least)
        if errors:
            lang = lang_of(interaction.locale)
            await interaction.followup.send(_fit(tu(interaction, "draft_invalid", names=self.map.names(picks) or "–",
                                                   errors="\n".join(f"❌ {tt.tr_msg(e, lang)}" for e in errors))),
                                            ephemeral=True)
            return
        if not strict and not slot.get("full_ok"):
            # 2.7 F11 [N]: volle Zahl nur mit 4.2-Verstoß - keine Selbstbestätigung mehr, nur „Call for help“
            await interaction.followup.send(tu(interaction, "draft_needs_help_42"), ephemeral=True)
            return
        # Stufe 1 (2.5): T1 ohne freien Nachbarn ist ein Verstoß (Fehler bzw. ohne andere Wahl in stranded)
        lonely = self.map.lonely_t1(taken, set(picks)) if min_tier >= 2 else []
        stranded = [] if strict else self.map.stranded(taken, set(picks), reach, min_tier)
        short = await self.shortfall_with_notice(interaction, draft, slots, rank, picks, CHECK_PREVIEW)
        stage1 = min_tier <= 1
        if short:
            await db.update_slot(draft_id, rank, rejected_json=json.dumps(
                {"picks": list(picks), "by": interaction.user.id, "rev": draft["revision"]}))
        if short and stage1 and not slot.get("full_ok"):
            # 2.6 Stufe 1 [N, U1]: Wahl abgelehnt - weniger wählen (8.1) oder „Call for help“ (W11)
            view = discord.ui.View(timeout=900)
            view.add_item(HelpButton(draft_id, rank, draft["revision"], "s"))
            await interaction.followup.send(tu(interaction, "draft_short_rejected", names=self.map.names(picks)),
                                            view=view, ephemeral=True)
            return
        embed = discord.Embed(title=tu(interaction, "draft_preview_title", tag=slot["tag"]),
                              description=(intro + "\n" if intro else "") +
                              tu(interaction, "draft_preview_text", names=self.map.names(picks)),
                              color=discord.Color.orange() if lonely or stranded or short else discord.Color.green())
        fewer = (len(picks), slot["count"]) if len(picks) < slot["count"] else None
        if fewer:
            embed.add_field(name=tu(interaction, "draft_fewer_title"),
                            value=tu(interaction, "draft_fewer_warning", n=fewer[0], count=fewer[1]), inline=False)
        if short:
            embed.add_field(name=tu(interaction, "draft_short_title"), value=tu(interaction, "draft_short_warning"),
                            inline=False)
        elif short is None and stage1:
            embed.add_field(name=tu(interaction, "draft_short_title"), value=tu(interaction, "draft_check_unclear"),
                            inline=False)
        if lonely:
            embed.add_field(name=tu(interaction, "draft_isolates_title"), value=tu(interaction, "draft_isolates_warning",
                                                                    names=self.map.names(lonely)), inline=False)
        if stranded:
            embed.add_field(name=tu(interaction, "draft_isolates_title"), value=tu(interaction, "draft_stranded_warning",
                                                                    names=self.map.names(stranded)), inline=False)
        if hints:
            embed.add_field(name=tu(interaction, "draft_hints"), value=fit_lines([f"💡 {tt.tr_msg(h, lang_of(interaction.locale))}" for h in hints], 1024),
                            inline=False)
        embed.set_image(url="attachment://map.png")
        file = await self.image(slots, picks, extra=(slot["tag"], pos(slot) - 1, picks))
        view = ConfirmView(self, interaction.user.id, draft_id, rank, picks, lonely + stranded, bool(short), fewer)
        if short:                                     # 2.6 Stufe 2 [N, U1]: „Call for help“ steht zusätzlich offen
            view.add_item(HelpButton(draft_id, rank, draft["revision"], "s"))
        await interaction.followup.send(embed=embed, file=file, ephemeral=True, view=view)

    async def confirm(self, interaction: discord.Interaction, draft_id: int, rank: int, picks: List[str],
                      isolates: List[str] = (), short_ok: bool = False):
        """Wahl bestätigen (Klick). Antworten gehen privat an die Person; der Ablauf steht in confirm_pick."""
        async def reply(key: Optional[str] = None, view=None, text: Optional[str] = None, **kw):
            body = text if text is not None else tu(interaction, key, **kw)
            if view is None:
                await interaction.followup.send(body, ephemeral=True)
            else:
                await interaction.followup.send(body, view=view, ephemeral=True)
        await self.confirm_pick(interaction.guild, draft_id, rank, picks, interaction.user.id, isolates, short_ok,
                                reply, lang_of(interaction.locale), interaction=interaction)

    async def confirm_pick(self, guild: discord.Guild, draft_id: int, rank: int, picks: List[str], by: int,
                           isolates=(), short_ok: bool = False, reply=None, lang: str = "en",
                           interaction: Optional[discord.Interaction] = None, clicked: Optional[float] = None
                           ) -> str:
        """2.6: Ab dem Klick steht die Frist (submitted_at, missed() wartet); die Prüfung auf Fehlbestand läuft vor dem
        Draft-Lock (bis CHECK_CONFIRM). Stufe 1: Fehlbestand -> Ablehnung, unklar -> Annahme unter Vorbehalt mit Pause.
        Danach wird unter dem Lock geprüft, ob sich das Brett geändert hat. R18-8 [N]: die eingereichte Wahl steht in
        submitted_json, damit ein Neustart die Prüfung fortsetzen kann (resume_submitted; clicked = ursprünglicher
        Klick). -> "saved" | "reserved" | "rejected" | "inactive"."""
        clicked = time.time() if clicked is None else clicked
        draft = await db.get_draft(draft_id)
        slots = await db.draft_slots(draft_id)
        slot = next((s for s in slots if s["rank"] == rank), None)
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await reply(_inactive_key(draft, slot))
            return "inactive"
        if slot["deadline"] and slot["deadline"] < clicked:     # Frist vorbei, Fristen-Takt kommt gleich
            await reply("draft_too_late")
            return "inactive"
        stage1 = await self.stage1(draft)
        checking = self.__dict__.setdefault("_checking", set())   # Prüfrunde 18: läuft in diesem Prozess
        checking.add((draft_id, rank))
        cancelled = False
        await db.update_slot(draft_id, rank, submitted_at=time.time(), submitted_json=json.dumps(
            {"picks": list(picks), "by": by, "isolates": list(isolates or ()), "short_ok": bool(short_ok),
             "clicked": clicked, "rev": draft["revision"]}))     # R18-14: Brett-Stand beim Klick
        try:
            if interaction is not None:
                short = await self.shortfall_with_notice(interaction, draft, slots, rank, picks, CHECK_CONFIRM)
            else:
                short = await self.shortfall(draft, slots, rank, picks, CHECK_CONFIRM)
            check_time = time.time() - clicked
            reserve = False
            async with self.lock:
                fresh_draft = await db.get_draft(draft_id)
                fresh_slots = await db.draft_slots(draft_id)
                slot = next((s for s in fresh_slots if s["rank"] == rank), None)
                if not fresh_draft or fresh_draft["status"] != "running" or not slot or slot["status"] != "active":
                    await reply(_inactive_key(fresh_draft, slot))
                    return "inactive"
                if taken_by(fresh_slots) != taken_by(slots) or fresh_draft["revision"] != draft["revision"]:
                    await reply("draft_recheck")
                    return "rejected"
                qoda_taken = [tid for s in fresh_slots if s["qoda"] == "A" and s["status"] == "done"
                              for tid in picks_of(s)]
                taken = taken_by(fresh_slots)
                reach = reach_of(fresh_slots, rank)
                min_tier = int((await self.draft_values(fresh_draft))["min_tier"])
                strict, least = await self.strictness(picks, slot, taken, qoda_taken, reach, min_tier)
                errors, _hints = self.map.validate(picks, slot["count"], taken, slot["qoda"], qoda_taken,
                                                   strict=strict, reach=reach, min_tier=min_tier, least=least)
                warn = (self.map.lonely_t1(taken, set(picks)) if min_tier >= 2 else []) + \
                    ([] if strict else self.map.stranded(taken, set(picks), reach, min_tier))
                if not strict and not slot.get("full_ok"):
                    errors = errors or [None]                # 2.7 F11: nur über „Call for help“
                rejected = short and stage1 and not slot.get("full_ok")
                if errors or not set(warn) <= set(isolates) or rejected or (short and not short_ok):
                    if slot["deadline"] and slot["deadline"] < time.time():
                        # 2.6 [A]: Ablehnung nach der ursprünglichen Frist - Frist um die Prüfdauer verlängern
                        await db.update_slot(draft_id, rank, deadline=slot["deadline"] + check_time)
                    if rejected:
                        await db.update_slot(draft_id, rank, rejected_json=json.dumps(
                            {"picks": list(picks), "by": by, "rev": fresh_draft["revision"]}))
                        view = discord.ui.View(timeout=900)
                        view.add_item(HelpButton(draft_id, rank, fresh_draft["revision"], "s"))
                        await reply("draft_short_rejected", view=view, names=self.map.names(picks))
                        return "rejected"
                    if errors == [None]:
                        await reply("draft_needs_help_42")
                        return "rejected"
                    await reply(text=fit_lines([f"❌ {tt.tr_msg(e, lang)}" for e in errors])
                                or tl(lang, "draft_recheck"))
                    return "rejected"
                reserve = short is None and stage1 and not slot.get("full_ok")
                bands = (await self.draft_values(fresh_draft))["bands"]
                await db.update_slot(draft_id, rank, status="done", picks=json.dumps(picks), picked_at=time.time(),
                                     picked_by=by, deadline=None, submitted_at=None, submitted_json=None,
                                     allowed=band_count(bands, pos(slot)))
        except asyncio.CancelledError:
            cancelled = True                        # Prozessende: die Wahl bleibt für die Fortsetzung stehen (R18-8)
            raise
        finally:
            checking.discard((draft_id, rank))
            if not cancelled:
                await db.update_slot(draft_id, rank, submitted_at=None, submitted_json=None)
        if reserve:                                   # 2.6 T5: unklar nach 3 Minuten - Annahme unter Vorbehalt
            left = max(0.0, (slot["deadline"] or clicked) - clicked)
            await self.reserve_pick(guild, draft_id, slot, picks, by, left)
            await reply("draft_check_reserved")
        await self.after_pick(guild, draft_id, slot, picks, f"<@{by}>", isolates, bool(short_ok and short))
        return "reserved" if reserve else "saved"

    def resume_if_due(self, guild: discord.Guild, draft: dict, slot: dict) -> bool:
        """R18-8 (Nachprüfung 18), Minutentakt: eine abgebrochene Prüfung fortsetzen - auch wenn der Draft beim
        Neustart pausiert war - solange in diesem Prozess keine Prüfung für den Zug läuft."""
        if not slot.get("submitted_json") or (draft["id"], slot["rank"]) in self.__dict__.get("_checking", ()) \
                or time.time() - (slot.get("submitted_at") or 0) < CHECK_CONFIRM + 60:
            return False
        self._spawn(self.resume_submitted(guild, draft["id"], slot["rank"]))
        return True

    async def resume_submitted(self, guild: discord.Guild, draft_id: int, rank: int):
        """R18-8 [N]: Der Bot wurde während der Prüfung einer eingereichten Wahl neu gestartet. Die Prüfung läuft mit
        der gespeicherten Wahl noch einmal (ursprünglicher Klick zählt für die Frist). Wird die Wahl nicht gespeichert,
        sagt der Bot das öffentlich mit Ping an die Person (die private Antwort ist mit dem Neustart verloren); die
        Frist ist danach mindestens noch 1 h offen."""
        key = (draft_id, rank)
        running = self.__dict__.setdefault("_resuming", set())
        if key in running:
            return
        running.add(key)
        try:
            slot = next((s for s in await db.draft_slots(draft_id) if s["rank"] == rank), None)
            data = _json_of(slot.get("submitted_json") if slot else None, {})
            if not data.get("picks"):
                if slot is not None and slot.get("submitted_json"):     # kaputte Eingabe: nicht jede Minute neu
                    await db.update_slot(draft_id, rank, submitted_at=None, submitted_json=None)
                return
            notes: List[str] = []
            draft_now = await db.get_draft(draft_id)
            if draft_now is None or draft_now["status"] != "running":
                return                  # Nachprüfung 18: erst wenn es weitergeht (Minutentakt), Eingabe bleibt stehen
            if draft_now is not None and data.get("rev") is not None and draft_now["revision"] != data["rev"] \
                    and draft_now["status"] in ("running", "paused"):
                # R18-14 [N]: das Brett hat sich seit dem Klick geändert - Wahl verwerfen, neu wählen lassen
                await db.update_slot(draft_id, rank, submitted_at=None, submitted_json=None)
                if draft_now["status"] == "running" and slot["status"] == "active" and slot["deadline"] \
                        and slot["deadline"] < time.time() + db.MIN_RESUME_LEFT:
                    await db.update_slot(draft_id, rank, deadline=time.time() + db.MIN_RESUME_LEFT)
                await self._admin(guild, t("draft_log_resume_check", tag=slot["tag"], result="discarded",
                                           detail="the board changed since the click"))
                if slot["status"] == "active":
                    await self.say(guild, "draft_resume_board_changed", notify=[int(data["by"])], tag=slot["tag"],
                                   user=f"<@{data['by']}>")
                return

            async def collect(key: Optional[str] = None, view=None, text: Optional[str] = None, **kw):
                notes.append(text if text is not None else t(key, **kw))
            try:
                result = await self.confirm_pick(guild, draft_id, rank, list(data["picks"]), int(data["by"]),
                                                 data.get("isolates") or (), bool(data.get("short_ok")), collect,
                                                 "en", clicked=float(data.get("clicked") or time.time()))
            except Exception:  # noqa: BLE001
                log.exception("Fortgesetzte Prüfung für Draft %s Rang %s gescheitert", draft_id, rank)
                await db.update_slot(draft_id, rank, submitted_at=None, submitted_json=None)
                result = "rejected"
            await self._admin(guild, t("draft_log_resume_check", tag=slot["tag"], result=result,
                                       detail=" · ".join(n.replace("\n", " ") for n in notes)[:900] or "-"))
            if result in ("saved", "reserved"):
                return
            now_draft = await db.get_draft(draft_id)
            if now_draft is None or now_draft["status"] not in ("running", "paused"):
                return                                      # Draft zu Ende/abgebrochen: niemand muss neu wählen
            fresh = next((s for s in await db.draft_slots(draft_id) if s["rank"] == rank), None)
            # Prüfrunde 18: in einer Pause gilt beim Fortsetzen ohnehin mindestens 1 h (paused_left, R18-6)
            if fresh is not None and fresh["status"] == "active" and now_draft["status"] == "running" \
                    and fresh["deadline"] and fresh["deadline"] < time.time() + db.MIN_RESUME_LEFT:
                await db.update_slot(draft_id, rank, deadline=time.time() + db.MIN_RESUME_LEFT)
            if fresh is not None and fresh["status"] == "active":
                await self.say(guild, "draft_resume_check_failed", notify=[int(data["by"])], tag=slot["tag"],
                               user=f"<@{data['by']}>")
        finally:
            running.discard(key)

    async def after_pick(self, guild: discord.Guild, draft_id: int, slot: dict, picks: List[str], user: str,
                         isolates=(), short_ok: bool = False):
        """Nach einer gespeicherten Wahl: Zugkarte schließen, Admin-Spur, öffentliche Meldung, Sheet, nächster Zug."""
        draft = await db.get_draft(draft_id)
        slots = await db.draft_slots(draft_id)
        await self._close_turn_message(guild, slot)
        if isolates:
            await self._admin(guild, t("draft_log_isolates", tag=slot["tag"], names=self.map.names(isolates),
                                       user=user))
        if short_ok:
            await self._admin(guild, t("draft_log_short", tag=slot["tag"], user=user))
        if len(picks) < slot["count"]:                # 8.1: freiwillig weniger (Spur im Admin-Log, Review R7)
            await self._admin(guild, t("draft_log_fewer", tag=slot["tag"], n=len(picks), count=slot["count"],
                                       user=user))
        try:                          # Review R15 M1 (Opus): ein Postfehler hält den Draft nicht an
            await self.post_pick(guild, draft, slots, slot, picks, user, isolates, short_ok)
        except Exception:  # noqa: BLE001
            log.exception("Wahl von [%s] nicht öffentlich gepostet", slot["tag"])
            await self._admin(guild, t("draft_log_post_failed", tag=slot["tag"], rank=slot["rank"]))
            await self.queue_announcement(guild, draft_id, "pick", rank=slot["rank"], user=user,
                                          isolates=list(isolates or ()), short=bool(short_ok))
        await self.write_sheet(draft_id)
        await self.next_turn(guild, draft_id)

    async def post_pick(self, guild: discord.Guild, draft: dict, slots: List[dict], slot: dict, picks: List[str],
                        user: str, isolates=(), short_ok: bool = False, late: bool = False):
        """Öffentliche Meldung einer Wahl (Draft-Kanal + Hinweis in den Diskussionskanälen). late: Nachholung (Z50)."""
        rank = pos(slot)

        def build(lang):
            lines = [tl(lang, "draft_picked_text", names=self.map.names(picks), user=user)]
            if isolates:
                lines.append(tl(lang, "draft_isolates_public", names=self.map.names(isolates)))
            if short_ok:
                lines.append(tl(lang, "draft_short_public"))
            lines.append(tl(lang, "draft_map_link", url=self.link(draft, slots)))
            if late:
                lines.append(tl(lang, "draft_posted_late"))
            embed = discord.Embed(title=tl(lang, "draft_picked_title", tag=slot["tag"], rank=rank),
                                  description="\n".join(lines), color=discord.Color.green())
            embed.set_image(url="attachment://map.png")
            return None, embed

        if await self.post(guild, build, image=await self.image(slots, picks, f"Season {draft['season']}")) is None:
            raise LookupError("territory channel missing")      # Review R16 M6 (Sonnet): wie ein Postfehler

    async def queue_announcement(self, guild: discord.Guild, draft_id: int, kind: str, **data):
        """Z50 [N]: gescheiterte öffentliche Ankündigung später erneut posten (übersteht einen Neustart)."""
        try:
            await db.queue_announcement(guild.id, draft_id, kind, data, time.time() + OUTBOX_RETRY[0])
        except Exception:  # noqa: BLE001 - die Wahl selbst ist gespeichert, nur die Nachholung fehlt
            log.exception("Ankündigung nicht zum Nachholen vorgemerkt")

    async def retry_announcements(self, guild: discord.Guild, now: Optional[float] = None):
        """Z50 [N]: vorgemerkte Ankündigungen erneut posten - mit Hinweis „nachgeholt“; ist die Wahl inzwischen
        zurückgenommen, entfällt sie. Nach OUTBOX_RETRY-Versuchen aufgeben (Admin-Log)."""
        now = time.time() if now is None else now
        for row in await db.due_announcements(guild.id, now):
            data = json.loads(row["data"] or "{}")
            draft = await db.get_draft(row["draft_id"])
            what = data.get("tag") or "?"
            try:
                if draft is None or draft["status"] in ("cancelled", "failed"):
                    await db.drop_announcement(row["id"])
                    continue
                if row["kind"] == "final":                             # Review R16 M2 (Opus): Ergebnis-Post
                    what = t("draft_final_what", season=draft["season"])
                    if draft["status"] != "done" or draft.get("final_message_id"):
                        await db.drop_announcement(row["id"])          # wieder geöffnet oder schon gepostet: entfällt
                        continue
                    if self.map is None and await self.load_map() is None:
                        raise LookupError("no map")
                    if await self.post_final(guild, draft, await db.draft_slots(draft["id"]), late=True) is None:
                        raise LookupError("final allocations channel missing")
                elif row["kind"] in ("pick", "auto"):
                    slots = await db.draft_slots(draft["id"])
                    slot = next((x for x in slots if x["rank"] == data.get("rank")), None)
                    what = f"[{slot['tag']}]" if slot else "?"
                    if slot is None or slot["status"] != "done" or not picks_of(slot) or self.map is None:
                        await db.drop_announcement(row["id"])          # zurückgenommen oder ohne Karte: entfällt
                        continue
                    if row["kind"] == "auto":                          # Review R16 M6: automatische Zuteilung
                        await self.post_auto(guild, draft, slots, slot, picks_of(slot), late=True)
                    else:
                        await self.post_pick(guild, draft, slots, slot, picks_of(slot), data.get("user") or "?",
                                             data.get("isolates") or (), data.get("short"), late=True)
                else:                                                   # Qoda-Antwort
                    channel = guild.get_channel(int(data.get("channel_id") or 0)) or _channel(
                        guild, await db.get_config(guild.id), "qoda") or _channel(
                        guild, await db.get_config(guild.id), "territory")
                    what = f"[{data.get('tag')}]"
                    if channel is None:
                        raise LookupError("no channel")
                    await channel.send(t(data["key"], tag=data.get("tag"), user=data.get("user") or "?") + "\n" +
                                       t("draft_posted_late"), allowed_mentions=NONE_MENTIONS)
            except Exception as exc:  # noqa: BLE001 - nächster Versuch später
                tries = row["tries"] + 1
                if tries >= len(OUTBOX_RETRY):
                    if await db.drop_announcement(row["id"]):
                        await self._admin(guild, t("draft_log_post_gave_up", what=what, n=tries,
                                                   reason=f"{type(exc).__name__}"[:80]))
                else:
                    await db.announcement_failed(row["id"], tries, now + OUTBOX_RETRY[tries])
                continue
            if await db.drop_announcement(row["id"]):
                await self._admin(guild, t("draft_log_post_retried", what=what))

    async def _close_turn_message(self, guild: discord.Guild, slot: dict):
        channel = _channel(guild, await db.get_config(guild.id), "territory")
        if channel and slot["turn_message_id"]:
            try:
                await channel.get_partial_message(slot["turn_message_id"]).edit(view=None)
            except discord.HTTPException:
                pass

    # ---------- Fristen ----------
    @tasks.loop(minutes=1)
    @loop_safe
    async def deadlines(self):
        for guild in self.bot.guilds:                             # fällige Rankings (2.3)
            if time.time() - self._rules_at.get(guild.id, 0) >= 600:   # Season-Schätzung kann sich ändern (2.4)
                self._rules_at[guild.id] = time.time()
                await self.refresh_rule_values(guild)
            if guild.id not in self._retired:                  # Übergang vom alten Ablauf (W6), je Prozess einmal
                try:
                    await self.retire_old_plans(guild)
                    self._retired.add(guild.id)
                except Exception:  # noqa: BLE001 - nächste Minute erneut
                    log.exception("Alter Draft-Plan nicht umgestellt")
            try:
                await db.close_past_rankings(guild.id, time.time())
                await self.due_rankings(guild)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Fälliges Ranking nicht eingefroren")
            try:
                await self.monitor_rankings(guild)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Überwachung zwischen Ranking und Start fehlgeschlagen")
            try:
                await self._check_pending_restarts(guild, inline=False)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Offene Neustart-Abstimmung nicht geprüft")
            now_ts = time.time()
            if now_ts - self._health_at.get(guild.id, 0.0) >= HEALTH_CHECK_EVERY:
                self._health_at[guild.id] = now_ts
                try:
                    await self.check_draft_health(guild, now=now_ts)
                except Exception:  # noqa: BLE001 - in 6 h erneut
                    log.exception("Draft-Überwachung (Auflösung/Fusion) fehlgeschlagen")
        for guild in self.bot.guilds:                             # Review R10 N2: gescheitertes Posten nachholen
            try:
                for card in await db.unposted_cards(guild.id, time.time() - 120):
                    await self.post_registered_card(guild, card)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Register-Karte nicht nachgepostet")
            try:
                await self.retry_announcements(guild)              # Z50: gescheiterte Ankündigungen
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Ankündigungen nicht nachgeholt")
            try:
                await self.stfc_back_while_card_open(guild)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Prüfung „stfc.pro wieder da“ fehlgeschlagen")
            try:
                await self.recover_background_checks(guild)         # 2.6 T5: nach einem Neustart weiterrechnen
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Hintergrundprüfung nicht wieder aufgenommen")
            try:
                await self.resume_orphaned_hold(guild)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Angehaltenen Draft ohne Karte nicht fortgesetzt")
            try:
                await self.recheck_tag_conflicts(guild, periodic=True)    # Review R16 M2: Konflikt von selbst weg?
            except Exception:  # noqa: BLE001 - in 30 Min erneut
                log.exception("Kürzel-Konflikt nicht erneut geprüft")
        try:
            await reminders.run_due(self.bot)                     # Erinnerungshelfer 5.4 (alle Arten mit Handler)
        except Exception:  # noqa: BLE001 - nächste Minute erneut
            log.exception("Erinnerungen nicht verschickt")
        for draft in await db.due_drafts(time.time()):            # geplante Wahl (draft_start) ist fällig
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.launch(guild, draft)
                except Exception:  # noqa: BLE001 - Status ist schon gesetzt; Admins sehen es in /draft status
                    log.exception("Geplante Gebietswahl nicht gestartet")
        for draft in await db.qoda_deadline_due(time.time()):     # 4.2 U6.1: Qoda-Frist ohne Antwort = Pass
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.qoda_timeout(guild, draft)
                except Exception:  # noqa: BLE001 - nächste Minute erneut
                    log.exception("Qoda-Frist nicht ausgewertet")
        for draft in await db.qoda_start_due(time.time()):        # 4.2 W1: Rücknahme-Fenster vorbei
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.qoda_window_over(guild, draft)
                except Exception:  # noqa: BLE001 - nächste Minute erneut
                    log.exception("Gebietswahl nach dem Qoda-Fenster nicht begonnen")
        for draft in await db.qoda_reminders_due(time.time()):     # Qoda-Frage ohne Antwort (alter Weg, Übergang)
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.remind_qoda(guild, draft)
                except Exception:  # noqa: BLE001 - nicht erneut versuchen (Zeitpunkt ist schon gelöscht)
                    log.exception("Qoda-Erinnerung nicht gesendet")
        for draft in await db.season_ping_due():                  # X6/F16: einmal Admin-Ping, keine Automatik
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.season_start_ping(guild, draft)
                except Exception:  # noqa: BLE001 - nächste Minute erneut
                    log.exception("Hinweis „Draft läuft bei Season-Start noch“ nicht gesendet")
        for draft in await db.running_drafts():
            guild = self.bot.get_guild(draft["guild_id"])
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            if guild:
                try:
                    await self.heal_stalled(guild, draft, slot)
                except Exception:  # noqa: BLE001 - nächste Minute erneut
                    log.exception("Hängenden Zug nicht fortgesetzt")
            if guild and slot:
                self.resume_if_due(guild, draft, slot)
            if guild and slot and slot["remind_at"] and slot["remind_at"] <= time.time():
                try:
                    await self.remind_turn(guild, draft, slot)
                except Exception:  # noqa: BLE001 - nicht erneut versuchen (Zeitpunkt ist schon gelöscht)
                    log.exception("Erinnerung der Gebietswahl nicht gesendet")
            if guild and slot and slot["deadline"] and slot["deadline"] < time.time():
                try:
                    await self.missed(guild, draft, slot)
                except Exception:  # noqa: BLE001 - nächste Minute
                    log.exception("Frist der Gebietswahl nicht verarbeitet")
        for choice in await db.due_merge_choices(time.time()):
            d = await db.get_draft(choice["draft_id"])
            guild = self.bot.get_guild(d["guild_id"]) if d else None
            if guild:
                try:
                    await self.resolve_merge_choice(guild, choice["id"], "timeout")
                except Exception:  # noqa: BLE001
                    log.exception("Fusions-Auswahlkarte %s nicht automatisch aufgelöst", choice["id"])

    @deadlines.before_loop
    async def _before_deadlines(self):
        await self.bot.wait_until_ready()
        for guild in self.bot.guilds:                 # R8: Regel 4.3 gilt schon vor dem ersten Takt (nicht 16)
            self._rules_at[guild.id] = time.time()
            await self.refresh_rule_values(guild)
        try:
            await self.unlock_leftovers()
        except Exception:  # noqa: BLE001 - die Fristen laufen trotzdem
            log.exception("Gesperrte Kanäle nicht freigegeben")
        try:
            await self.recover_after_restart()
        except Exception:  # noqa: BLE001 - die Fristen laufen trotzdem
            log.exception("Gebietswahl nach dem Neustart nicht geprüft")

    async def recover_after_restart(self):
        """Einmal beim Start: ein Start, den der letzte Prozess nicht beendet hat ("launching"), wird "failed" (laute
        Meldung, weiter mit /draft cancel + /draft start). Hängende Änderungen ohne gepostete Karte werden geschlossen.
        Eine laufende Wahl ohne Zug bekommt ihren nächsten Zug."""
        for guild in self.bot.guilds:
            try:
                await self._check_pending_restarts(guild, inline=True)
            except Exception:  # noqa: BLE001
                log.exception("Neustart-Abstimmung nach Bot-Neustart nicht geprüft")
            draft = await db.current_draft(guild.id)
            if draft is None or draft["id"] in self.launching:
                continue
            orphans = []
            async with self.lock:
                for amend in await db.pending_amends(draft["id"]):
                    if not amend["message_id"] and await db.update_amend(
                            amend["id"], only_if={"status": "pending"}, status="cancelled", closed_at=time.time()):
                        orphans.append(amend["id"])
            for aid in orphans:
                await self._admin(guild, t("draft_log_amend_orphan", id=aid))
            if draft["status"] == "running":
                for ch in await db.pending_merge_choices(draft["id"]):
                    if not ch.get("message_id"):
                        await self._post_merge_choice_card(guild, draft, ch)
            for card in await db.open_cards(guild.id, draft["id"]):
                if not card["message_id"]:
                    try:
                        await self.post_registered_card(guild, card)
                    except Exception:  # noqa: BLE001
                        log.exception("Register-Karte #%s nicht nachgepostet", card["id"])
            if draft["status"] == "launching":
                await self.start_failed(guild, draft, RuntimeError("the bot restarted during the start"))
            elif draft["status"] == "running" and self.map is not None:
                slots = await db.draft_slots(draft["id"])
                active = next((s for s in slots if s["status"] == "active"), None)
                if active is not None and active.get("submitted_json"):     # R18-8: Prüfung fortsetzen
                    self._spawn(self.resume_submitted(guild, draft["id"], active["rank"]))
                elif active is None:
                    await self.next_turn(guild, draft["id"])
                elif not active["turn_message_id"] and active["deadline"]:   # Review R15 H1 (Opus)
                    await self.repost_turn(guild, draft, active, slots)

    async def repost_turn(self, guild: discord.Guild, draft: dict, slot: dict, slots: List[dict]):
        """Review R15 H1 (Opus): aktiver Zug ohne Zugkarte (Absturz oder Postfehler) - Karte nachposten, Frist bleibt.
        Nicht, wenn dieser Prozess den Zug gerade erst geöffnet hat (dann läuft sein Post noch).
        Review R16 M5 (Sonnet): Meldung erst nach erfolgreichem Posten; scheitert es weiter (z. B. Rechte fehlen), immer
        längere Abstände und höchstens einmal je Stunde eine laute Meldung mit Ursache."""
        key, now = (draft["id"], slot["rank"]), time.time()
        if now - self._turn_opened.get(key, 0.0) < STALL_AFTER:
            return
        fails = self.__dict__.setdefault("_repost_fail", {})
        count, next_at, told_at = fails.get(key, (0, 0.0, 0.0))
        if now < next_at:
            return
        self._turn_opened[key] = now                       # höchstens einmal je STALL_AFTER
        error = None
        try:
            await self.post_turn(guild, draft, slot, slots)
        except Exception as exc:  # noqa: BLE001 - unten gemeldet, später erneut
            error = exc
            log.warning("Zugkarte [%s] nicht nachgepostet: %s", slot["tag"], exc)
        fresh = next((s for s in await db.draft_slots(draft["id"]) if s["rank"] == slot["rank"]), None)
        if fresh is not None and fresh["turn_message_id"]:
            fails.pop(key, None)
            await self._admin(guild, t("draft_log_turn_reposted", tag=slot["tag"], rank=pos(slot)))
            return
        count += 1
        wait = min(REPOST_MAX_WAIT, STALL_AFTER * 2 ** count)
        loud = now - told_at >= REPOST_TELL_EVERY
        fails[key] = (count, now + wait, now if loud else told_at)
        if loud:
            await self._admin(guild, t("draft_log_turn_repost_failed", tag=slot["tag"], rank=pos(slot), n=count,
                                       error=type(error).__name__ if error else t("draft_repost_no_channel"),
                                       when=f"<t:{int(now + wait)}:t>"), ping=True)

    async def heal_stalled(self, guild: discord.Guild, draft: dict, slot: Optional[dict]):
        """Review R15 H1/M1 (Opus): im Minuten-Takt - aktiver Zug ohne Karte oder laufender Draft ohne aktiven Zug.
        Erst wenn derselbe Zustand bei zwei Takten im Abstand von STALL_AFTER besteht (kein Wettlauf mit einem Post,
        der gerade läuft), und nie während des Starts in diesem Prozess."""
        did = draft["id"]
        if did in self.launching or self.map is None:
            self._stalled.pop(did, None)
            return
        if slot is not None and (slot["turn_message_id"] or not slot["deadline"]):
            self._stalled.pop(did, None)
            return
        done = sum(1 for s in await db.draft_slots(did) if s["status"] != "waiting")
        key = (slot["rank"] if slot is not None else None, done)
        first = self._stalled.get(did)
        now = time.time()
        if first is None or first[0] != key:
            self._stalled[did] = (key, now)
            return
        if now - first[1] < STALL_AFTER:
            return
        self._stalled.pop(did, None)
        if slot is not None:
            slots = await db.draft_slots(did)
            fresh = next((s for s in slots if s["rank"] == slot["rank"]), None)
            if fresh and fresh["status"] == "active" and not fresh["turn_message_id"]:
                await self.repost_turn(guild, await db.get_draft(did), fresh, slots)
        else:
            await self.next_turn(guild, did)

    async def remind_turn(self, guild: discord.Guild, draft: dict, slot: dict):
        """Nach remind_hours ohne bestätigte Wahl: Erinnerung an Territory-Person, Admiral und Vize (einmal je Zug)."""
        async with self.lock:
            fresh = next((s for s in await db.draft_slots(draft["id"]) if s["rank"] == slot["rank"]), None)
            if fresh is None or fresh["status"] != "active" or not fresh["remind_at"] \
                    or fresh["remind_at"] > time.time() or not fresh["deadline"] or fresh["deadline"] <= time.time():
                return
            await db.update_slot(draft["id"], slot["rank"], remind_at=None)
        channel = _channel(guild, await db.get_config(guild.id), "territory")
        if channel is None:
            return
        ping = await self.contacts(guild, fresh["tag"])
        link = channel.get_partial_message(fresh["turn_message_id"]).jump_url if fresh["turn_message_id"] else ""
        await self.say(guild, "draft_reminder", notify=ping, ping=" ".join(f"<@{u}>" for u in ping) or f"[{fresh['tag']}]",
                       tag=fresh["tag"], when=f"<t:{int(fresh['deadline'])}:F>", rel=f"<t:{int(fresh['deadline'])}:R>",
                       link=link)

    async def remind_qoda(self, guild: discord.Guild, draft: dict):
        """Qoda-Frage nach remind_hours noch offen: Erinnerung an alle Zuständigen der Seiten ohne Antwort."""
        due = draft["qoda_remind_at"]
        if not due or due > time.time() or not await db.update_draft(
                draft["id"], only_if={"status": "qoda", "qoda_remind_at": due}, qoda_remind_at=None):
            return                                  # schon erinnert (zwei Takte) oder inzwischen beantwortet
        await self.remind_qoda_open(guild, draft)

    async def remind_qoda_open(self, guild: discord.Guild, draft: dict):
        """Erinnerung an die Seiten ohne Qoda-Antwort (4.2 U6.1 [A]: nur an diese)."""
        open_tags = [draft[f"qoda_{side}"] for side in ("a", "b")
                     if draft[f"qoda_{side}"] and draft[f"{side}_choice"] == "pending"]
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "qoda") or _channel(guild, config, "territory")
        if not open_tags or channel is None:
            return
        ping = []
        for tag in open_tags:
            ping += await self.contacts(guild, tag)
        ping = list(dict.fromkeys(ping))
        link = channel.get_partial_message(draft["qoda_message_id"]).jump_url if draft["qoda_message_id"] else ""
        text = t("draft_qoda_reminder", ping=" ".join(f"<@{u}>" for u in ping),
                 tags=" · ".join(f"[{x}]" for x in open_tags), link=link)
        if link:
            await self.notify_discussion(guild, lambda lang: (tl(lang, "draft_qoda_reminder", ping="",
                                                                 tags=" · ".join(f"[{x}]" for x in open_tags),
                                                                 link=link), None), link, config)
        await channel.send(text, allowed_mentions=discord.AllowedMentions(
            everyone=False, roles=False, users=[discord.Object(u) for u in ping]))

    async def missed(self, guild: discord.Guild, draft: dict, slot: dict):
        """Regel 4.4: einen Rang nach unten, die nächste Allianz rückt auf; die letzte bleibt (neue Frist)."""
        async with self.lock:
            draft = await db.get_draft(draft["id"])
            slots = await db.draft_slots(draft["id"])
            slot = next((s for s in slots if s["rank"] == slot["rank"]), None)
            if draft["status"] != "running" or slot is None or slot["status"] != "active" or not slot["deadline"] \
                    or slot["deadline"] >= time.time():          # inzwischen gewählt, verlängert oder pausiert
                return
            if slot.get("submitted_at") and time.time() - slot["submitted_at"] < CHECK_CONFIRM + 60:
                return                                      # 2.6: „Confirm“ vor der Frist, Prüfung läuft noch
            if slot.get("submitted_json"):                  # R18-8: Prüfung durch einen Neustart abgebrochen
                if (draft["id"], slot["rank"]) not in self.__dict__.get("_checking", ()):   # sonst läuft sie noch
                    self._spawn(self.resume_submitted(guild, draft["id"], slot["rank"]))
                return
            await self._close_turn_message(guild, slot)
            role = qoda_role(draft, slot["tag"])
            if role in ("A", "B"):                                  # G1 [N]: Rollentausch bzw. B-Kette
                await self._missed_holder_locked(guild, draft, slots, slot, role)
            elif slot["tag"] in holders(draft):                     # alleiniger Halter: verliert nur das Vorrecht
                side = "a" if slot["tag"] == draft["qoda_a"] else "b"
                await db.update_draft(draft["id"], **{f"{side}_choice": "missed"})
                await db.update_slot(draft["id"], slot["rank"], status="waiting", deadline=None, qoda=None,
                                     misses=slot["misses"] + 1)
                await self.say(guild, "draft_missed_qoda", tag=slot["tag"])
                await self._admin(guild, t("draft_log_missed_qoda", tag=slot["tag"]))
                await self.refresh_qoda_history(guild, await db.get_draft(draft["id"]))
            else:
                below = next((s for s in slots if pos(s) > pos(slot) and s["status"] == "waiting"
                              and s["tag"] not in holders(draft)), None)
                if below is None:                                   # letzte Allianz: bleibt, neue Frist
                    deadline = time.time() + await self.turn_hours(draft) * HOUR
                    await db.update_slot(draft["id"], slot["rank"], deadline=deadline, misses=slot["misses"] + 1,
                                         remind_at=await self.check_remind(guild, draft["id"]))
                    slots = await db.draft_slots(draft["id"])
                    fresh = next(s for s in slots if s["rank"] == slot["rank"])
                    await self.post_turn(guild, draft, fresh, slots,
                                         note=("draft_missed_last", {"tag": slot["tag"], "rank": pos(slot)}))
                    await self._admin(guild, t("draft_log_missed_last", tag=slot["tag"], rank=pos(slot)))
                    await self.write_sheet(draft["id"])
                    return
                bands = (await self.draft_values(draft))["bands"]
                await db.update_slot(draft["id"], slot["rank"], status="waiting", deadline=None,
                                     misses=slot["misses"] + 1, count=band_count(bands, pos(slot)))
                await db.update_slot(draft["id"], below["rank"], count=band_count(bands, pos(below)))
                await db.swap_slots(draft["id"], slot["rank"], below["rank"])
                await self.say(guild, "draft_missed", tag=slot["tag"], down=pos(below),
                               down_count=band_count(bands, pos(below)), up=below["tag"],
                               up_rank=pos(slot), up_count=band_count(bands, pos(slot)))
                await self._admin(guild, t("draft_log_missed", tag=slot["tag"], down=pos(below), up=below["tag"]))
        await self.outdate_turn_cards(guild, draft["id"], "missed")                 # Z55
        await self.next_turn(guild, draft["id"])

    async def _slide_down_locked(self, draft: dict, slot: dict, below: dict, bands) -> dict:
        """Regel 4.4: slot rutscht einen Platz ab, below rückt auf; die Zahlen folgen den Positionen."""
        await db.update_slot(draft["id"], slot["rank"], count=band_count(bands, pos(slot)))
        await db.update_slot(draft["id"], below["rank"], count=band_count(bands, pos(below)))
        await db.swap_slots(draft["id"], slot["rank"], below["rank"])
        return {"tag_down": slot["tag"], "down": pos(below), "down_count": band_count(bands, pos(below)), "up": below["tag"],
                "up_rank": pos(slot), "up_count": band_count(bands, pos(slot))}

    async def _missed_holder_locked(self, guild: discord.Guild, draft: dict, slots: List[dict], slot: dict,
                                    role: str):
        """G1 [N, 2026-12-24]: ein Qoda-Halter (beide behalten) verpasst seine Gebiets-Zugfrist.
        A versäumt (einmal, B wartet noch): Rollen tauschen, A rutscht einen Platz ab (4.4); der neue A wählt mit
        vollem Zug, danach der alte A als B. B versäumt (B-Kette): einen Platz ab, Zug +4 h mit Ping an Territory,
        Admiral und Vize, solange B noch 4 oder 5 Gebiete hat; bei 3 feste Zuteilung (Qoda-Rotation)."""
        bands = (await self.draft_values(draft))["bands"]
        other_tag = draft["qoda_b"] if role == "A" else draft["qoda_a"]
        other = next((s for s in slots if s["tag"] == other_tag), None)
        below = next((s for s in slots if pos(s) > pos(slot) and s["status"] == "waiting"), None)
        moved = await self._slide_down_locked(draft, slot, below, bands) if below else None
        if role == "A" and other is not None and other["status"] == "waiting":
            # R17-3 [N]: bei jedem weiteren Versäumnis des (neuen) A wieder tauschen - mögliche Schleife, Admin-Ping
            swaps = int(draft.get("qoda_swapped") or 0) + 1
            await db.update_slot(draft["id"], slot["rank"], status="waiting", deadline=None, qoda=None,
                                 misses=slot["misses"] + 1)
            await db.update_draft(draft["id"], qoda_a=other_tag, qoda_b=slot["tag"], qoda_swapped=swaps)
            await self._say_moved(guild, "draft_missed_qoda_swap", moved, tag=slot["tag"], other=other_tag)
            down = moved["down"] if moved else pos(slot)
            if swaps > 1:
                await self._admin(guild, t("draft_log_missed_qoda_swap_again", tag=slot["tag"], other=other_tag,
                                           down=down, n=swaps), ping=True)
            else:
                await self._admin(guild, t("draft_log_missed_qoda_swap", tag=slot["tag"], other=other_tag, down=down))
            await self.refresh_qoda_history(guild, await db.get_draft(draft["id"]))
            await self.write_sheet(draft["id"])
            return
        slots = await db.draft_slots(draft["id"])
        fresh = next(s for s in slots if s["rank"] == slot["rank"])
        if role == "B" and moved and fresh["count"] <= 3:
            picks = await asyncio.to_thread(self._qoda_b_fixed, draft, slots, fresh)
            if picks:
                await db.update_slot(draft["id"], slot["rank"], status="done", picks=json.dumps(picks),
                                     picked_at=time.time(), picked_by=None, deadline=None, qoda="B",
                                     count=max(fresh["count"], len(picks)), misses=slot["misses"] + 1,
                                     allowed=max(fresh["count"], len(picks)))
                names = self.map.names(picks)
                await self._say_moved(guild, "draft_missed_qoda_fixed", moved, tag=slot["tag"], names=names)
                await self._admin(guild, t("draft_log_missed_qoda_fixed", tag=slot["tag"], names=names))
                slots = await db.draft_slots(draft["id"])
                try:
                    await self.post_auto(guild, draft, slots, next(s for s in slots if s["rank"] == slot["rank"]),
                                         picks)
                except Exception:  # noqa: BLE001
                    log.exception("Feste Qoda-B-Zuteilung für [%s] nicht öffentlich gepostet", slot["tag"])
                    await self.queue_announcement(guild, draft["id"], "auto", rank=slot["rank"])
                await self.write_sheet(draft["id"])
                return
            await self._admin(guild, t("draft_log_missed_qoda_fixed_failed", tag=slot["tag"]))
        deadline = time.time() + QODA_MISS_HOURS * HOUR
        await db.update_slot(draft["id"], slot["rank"], deadline=deadline, misses=slot["misses"] + 1, remind_at=None)
        slots = await db.draft_slots(draft["id"])
        fresh = next(s for s in slots if s["rank"] == slot["rank"])
        await self._say_moved(guild, "draft_missed_qoda_chain", moved, tag=slot["tag"], role=role,
                             hours=QODA_MISS_HOURS)
        await self.post_turn(guild, draft, fresh, slots, ping_all=True,
                             note=("draft_turn_qoda_missed", {"hours": QODA_MISS_HOURS, "count": fresh["count"]}))
        await self._admin(guild, t("draft_log_missed_qoda_chain", tag=slot["tag"], role=role, rank=pos(fresh),
                                   count=fresh["count"]))
        await self.write_sheet(draft["id"])

    async def _say_moved(self, guild: discord.Guild, key: str, moved: Optional[dict], **kw):
        """Meldung im Draft-Kanal, bei einem Abrutschen (4.4) mit dem Satz, wer wohin rückt - in jeder Sprache."""
        await self.post(guild, lambda lang: (tl(lang, key, **kw)
                                             + (" " + tl(lang, "draft_missed_moved", **moved) if moved else ""), None))

    def _qoda_b_fixed(self, draft: dict, slots: List[dict], slot: dict) -> Optional[List[str]]:
        """G1: feste Auswahl für B (3 Gebiete) nach dem, was A genommen hat. Sonst (Namen fehlen, Gebiet belegt,
        Regeln verletzt) die erste gültige Auswahl mit den Qoda-Vorgaben für B; None, wenn es keine gibt."""
        a_slot = next((s for s in slots if s["tag"] == draft["qoda_a"]), None)
        a_picks = picks_of(a_slot) if a_slot and a_slot["status"] == "done" else []
        taken = taken_by(slots) - set(picks_of(slot))
        for key, names in QODA_B_FIXED_SETS.items():
            if self.map.tid(key) not in a_picks:
                continue
            ids = [self.map.tid(n) for n in names]
            if all(ids) and not self.map.validate(ids, len(ids), taken, qoda="B", qoda_taken=a_picks, strict=False)[0]:
                return sorted(ids)
        options = suggest.candidates(self.map, max(slot["count"], 2), taken, "B", a_picks, strict=False)
        return sorted(options[0]) if options else None

    # ---------- Admin-Befehle ----------
    async def _current(self, interaction: discord.Interaction, failed_ok: bool = False) -> Optional[dict]:
        """Aktuelle Gebietswahl. Nach einem gescheiterten Start nur /draft status und /draft cancel."""
        draft = await db.current_draft(interaction.guild_id)
        if draft is None:
            await interaction.response.send_message(t("draft_none"), ephemeral=True)
        elif draft["status"] == "failed" and not failed_ok:
            await interaction.response.send_message(t("draft_failed"), ephemeral=True)
            return None
        return draft

    async def waiting_restart(self, guild_id: int) -> Optional[dict]:
        """Review R16 M3 (Opus): Senats-Neustart, der schon begonnen hat (alter Draft abgebrochen, restart_handled=2),
        aber noch keinen neuen Draft hat - meist wartet er auf stfc.pro (Z42)."""
        rows = [d for d in await db.pending_restart_drafts() if d["guild_id"] == guild_id
                and d.get("restart_handled") == 2 and d.get("restart_new_draft_id") is None]
        return rows[-1] if rows else None

    @staticmethod
    def restart_waiting_text(draft: dict) -> str:
        from bot401 import votes as vt
        since, nxt = draft.get("restart_stfc_since"), draft.get("restart_stfc_next")
        wait = t("draft_restart_waiting_stfc", next=f"<t:{int(nxt)}:t>" if nxt else "–",
                 until=f"<t:{int(since + RESTART_STFC_WAIT)}:t>") if since else ""
        ref = vt.vote_ref(draft["restart_vote_id"]) if draft.get("restart_vote_id") else t("draft_restart_ref_admin")
        return t("draft_restart_waiting", season=draft["season"], id=ref, wait=wait)

    @app_commands.command(name="status", description="Show the current territory selection")
    async def status(self, interaction: discord.Interaction):
        if await db.current_draft(interaction.guild_id) is None and \
                (waiting := await self.waiting_restart(interaction.guild_id)) is not None:
            await interaction.response.send_message(self.restart_waiting_text(waiting), ephemeral=True)
            return
        draft = await self._current(interaction, failed_ok=True)
        if draft is None:
            return
        slots = await db.draft_slots(draft["id"])
        pending_roe = set(await db.pending_roe_tags(interaction.guild_id))
        icons = {"done": "✅", "active": "⏳", "waiting": "·", "skipped": "⏭️", NO_T1: "⏭️",
                 "dissolved": "💨", "merged": "🔀", "excluded": "🚫"}
        lines = [f"{icons.get(s['status'], '·')} {pos(s)}. [{s['tag']}]"
                 + (" (RoE pending)" if s["tag"] in pending_roe else "")
                 + f" {s['count']}"
                 + (f" - {self.map.names(picks_of(s))}" if s["status"] == "done" else "")
                 + ((f" (paused, {int(draft['paused_left'] // 3600)} h {int(draft['paused_left'] % 3600 // 60)} min left)"
                     if draft["status"] == "paused" and draft.get("paused_left") is not None else
                     f" (until <t:{int(s['deadline'])}:t>)") if s["status"] == "active" and s["deadline"] else "")
                 for s in slots]                     # Review R14 N1: in der Pause die Restzeit statt der alten Frist
        qoda = f"Qoda: A {draft['qoda_a'] or '–'} ({draft['a_choice']}) · B {draft['qoda_b'] or '–'} ({draft['b_choice']})"
        state = draft["status"] + ((f" - starts <t:{int(draft['begin_at'])}:F>" if draft.get("begin_at") else
                                    f" - {t('draft_waiting_card')}") if draft["status"] == "scheduled" else
                                   f"\n{t('draft_failed')}" if draft["status"] == "failed" else "")
        if draft["status"] == "paused":                 # Review R11 L3: Gründe und vorheriger Status
            state += f" ({', '.join(await db.pause_reasons(draft['id']))}; from {draft.get('paused_from') or 'running'})"
        elif draft["status"] == "scheduled" and draft.get("wait_until") and draft.get("begin_at"):
            until = f"<t:{int(draft['wait_until'])}:t>"
            state += " · " + t("draft_waiting_stfc", until=until)
        await interaction.response.send_message(fit_lines([f"**Season {draft['season']}** · {state}", qoda] + lines),
                                                ephemeral=True)   # Review R15 L3: nur ganze Zeilen

    @app_commands.command(name="pause", description="Pause the territory selection (stops the timer)")
    async def pause(self, interaction: discord.Interaction):
        """Stufe 2: auch in der Qoda-Phase; Grund 'manual' kommt zur Menge der Pausengründe hinzu."""
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            result = await db.pause_draft(draft["id"], "manual")
        if result is None:
            await interaction.response.send_message(t("draft_not_running"), ephemeral=True)
        elif result == "already":
            await interaction.response.send_message(t("draft_already_paused"), ephemeral=True)
        elif result == "added":                       # schon aus anderem Grund pausiert: nur Admin-Log
            await self._admin(interaction.guild, t("draft_log_pause_added", user=interaction.user.mention))
            await interaction.response.send_message(t("draft_pause_added"), ephemeral=True)
        else:
            await self._announce(interaction, "draft_paused")

    @app_commands.command(name="resume", description="Resume the territory selection")
    async def resume(self, interaction: discord.Interaction):
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            if draft["status"] == "qoda":                 # nicht pausiert: Notausstieg nur nach Rückfrage (Z26)
                if (draft.get("qoda_force_at") or 0) > time.time():   # Z39: erst nach einer vollen Zugzeit
                    await interaction.response.send_message(
                        t("draft_resume_qoda_wait", when=f"<t:{int(draft['qoda_force_at'])}:F>"), ephemeral=True)
                    return
                await interaction.response.send_message(t("draft_resume_qoda_confirm"),
                                                        view=QodaKeepView(self, draft["id"], interaction.user.id),
                                                        ephemeral=True)
                return
            elif draft["status"] == "paused":
                shown = await db.pause_reasons(draft["id"])
                others = [r for r in shown if r != "manual"]
                if others:                            # offene Karten-Gründe: nur nach Rückfrage
                    await interaction.response.send_message(
                        t("draft_resume_confirm", reasons=", ".join(others)),
                        view=ResumeConfirmView(self, draft["id"], interaction.user.id, shown), ephemeral=True)
                    return
                result = await db.unpause_draft(draft["id"], ["manual"]) or {}
                if not result.get("resumed"):
                    if result.get("left"):            # Review R12 N5: inzwischen kam ein anderer Grund dazu
                        await interaction.response.send_message(
                            t("draft_resume_new_reason", reasons=", ".join(result["left"])), ephemeral=True)
                    else:
                        await interaction.response.send_message(t("draft_not_paused"), ephemeral=True)
                    return
            else:
                await interaction.response.send_message(t("draft_not_paused"), ephemeral=True)
                return
            draft_id = draft["id"]
        await self.after_resume(interaction, draft_id)

    async def after_resume(self, interaction: discord.Interaction, draft_id: int):
        """Letzter Pausengrund entfernt: melden, dann erst Flush (3.5), dann den Zug neu prüfen und fortsetzen."""
        draft = await db.get_draft(draft_id)
        active = next((s for s in await db.draft_slots(draft_id) if s["status"] == "active"), None) \
            if draft is not None and draft["status"] == "running" else None
        if active is not None and active.get("deadline"):  # Review R11 L4: die Zugkarte nennt noch die alte Frist
            await self._announce(interaction, "draft_resumed_deadline", tag=active["tag"],
                                 when=f"<t:{int(active['deadline'])}:F>")
        else:
            await self._announce(interaction, "draft_resumed")
        if draft is not None and draft["status"] == "running":
            await self.flush_pending_health_actions(interaction.guild, draft_id)
            await self.next_turn(interaction.guild, draft_id)

    async def _strip_qoda_question(self, guild: discord.Guild, draft: Optional[dict]):
        """Knöpfe der Qoda-Frage entfernen (Notausstieg, cancel/restart - Review R11 M3/N7)."""
        if not draft or not draft.get("qoda_message_id"):
            return
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "qoda") or _channel(guild, config, "territory")
        if channel is None:
            return
        try:
            await channel.get_partial_message(draft["qoda_message_id"]).edit(view=None)
        except discord.HTTPException:
            pass

    async def qoda_force_pass(self, interaction: discord.Interaction, draft_id: int):
        async with self.lock:
            draft = await db.get_draft(draft_id)
            fields = {f"{side}_choice": "pass" for side in ("a", "b")
                      if draft is not None and draft[f"{side}_choice"] == "pending"}
            early = draft is not None and (draft.get("qoda_force_at") or 0) > time.time()    # Z39
            ok = draft is not None and draft["status"] == "qoda" and not early and \
                await db.update_draft(draft_id, only_if={"status": "qoda"}, status="running", **fields)
        if early and draft["status"] == "qoda":
            await interaction.response.edit_message(
                content=t("draft_resume_qoda_wait", when=f"<t:{int(draft['qoda_force_at'])}:F>"), view=None)
            return
        if not ok:
            await interaction.response.edit_message(content=t("card_state_changed"), view=None)
            return
        await interaction.response.edit_message(content="✅", view=None)
        text = t("draft_log_qoda_forced_pass", user=interaction.user.mention,
                 sides=", ".join(k[0].upper() for k in fields) or "–")
        solo = [draft[f"qoda_{x}"] for x in ("a", "b") if draft[f"{x}_choice"] == "keep" and draft.get(f"qoda_{x}")]
        if fields and solo:                            # F14 [N]: Notausstieg macht die Rolle „solo“ (8.2) erreichbar
            text += "\n" + t("draft_log_qoda_solo_hint", tag=solo[0])
        await self._admin(interaction.guild, text)
        tags = [draft[f"qoda_{k[0]}"] for k in fields if draft.get(f"qoda_{k[0]}")]
        if tags:                                       # Review R12 M3 (Sonnet): öffentlich wie eine verpasste Frist
            await self.say(interaction.guild, "draft_qoda_timeout_pass", tags=", ".join(f"[{x}]" for x in tags))
        await self._end_qoda_phase(interaction.guild, draft_id)     # Review R17: auch Karten und Erinnerungen
        await self.after_resume(interaction, draft_id)

    async def resume_all(self, interaction: discord.Interaction, draft_id: int, reasons: Optional[List[str]] = None):
        """Rückfrage bestätigt: die angezeigten Pausengründe entfernen (die Karten selbst bleiben offen). Ist inzwischen
        ein neuer Grund dazugekommen, bleibt der Draft pausiert und der Admin erfährt es (Review R10 M8)."""
        async with self.lock:
            result = await db.unpause_draft(draft_id, reasons)
        if result is not None and not result.get("resumed") and result.get("left"):
            await interaction.response.edit_message(content=t("draft_resume_new_reason",
                                                              reasons=", ".join(result["left"])), view=None)
            return
        if not (result or {}).get("resumed"):
            await interaction.response.edit_message(content=t("draft_not_paused"), view=None)
            return
        await interaction.response.edit_message(content="✅", view=None)
        await self._admin(interaction.guild, t("draft_log_resume_forced", user=interaction.user.mention))
        await self.after_resume(interaction, draft_id)

    @app_commands.command(name="skip", description="Skip the alliance whose turn it is")
    async def skip(self, interaction: discord.Interaction):
        draft = await self._current(interaction)
        if draft is None:
            return
        slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
        if slot is not None and slot["tag"] in holders(draft):
            # 4.2 W13/X1 [N]: Qoda-Halter überspringen kostet den Anspruch - erst nach Rückfrage
            view = SkipQodaConfirm(self, interaction.user.id, draft["id"], slot["rank"])
            await interaction.response.send_message(t("draft_skip_qoda_confirm", tag=slot["tag"]), view=view,
                                                    ephemeral=True)
            return
        await self.do_skip(interaction, None)

    async def do_skip(self, interaction: discord.Interaction, expect_rank: Optional[int]):
        """Allianz am Zug überspringen (keine Gebiete in diesem Draft). expect_rank: nach der Rückfrage nur, wenn
        dieselbe Allianz noch am Zug ist."""
        refresh_qoda = False
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            if slot is None or (expect_rank is not None and slot["rank"] != expect_rank):
                send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
                await send(tu(interaction, "draft_not_active"), ephemeral=True)
                return
            await db.update_slot(draft["id"], slot["rank"], status="skipped", deadline=None)
            if expect_rank is not None:
                await self._admin(interaction.guild, t("draft_log_skip_qoda", user=interaction.user.mention,
                                                       tag=slot["tag"]))
            if slot["tag"] in holders(draft):            # Qoda-Allianz übersprungen: behält Qoda nicht, die andere wählt
                side = "a" if slot["tag"] == draft["qoda_a"] else "b"     # ohne Vorgaben (wie bei verpasster Frist)
                await db.update_draft(draft["id"], **{f"{side}_choice": "skipped"})
                refresh_qoda = True
            draft_id = draft["id"]
        if refresh_qoda:
            await self.refresh_qoda_history(interaction.guild, await db.get_draft(draft_id))
        await self._close_turn_message(interaction.guild, slot)
        await self.outdate_turn_cards(interaction.guild, draft_id, "skip")         # Z55
        await self._announce(interaction, "draft_skipped", tag=slot["tag"])
        await self.write_sheet(draft_id)
        await self.next_turn(interaction.guild, draft_id)

    @app_commands.command(name="undo", description="Take back the last confirmed selection")
    async def undo(self, interaction: discord.Interaction):
        """Letzte Wahl zurücknehmen. Auch nach dem Ende (z. B. alle restlichen ohne T1 übersprungen): die Wahl läuft dann
        wieder; die Allianz und alle wegen fehlendem T1 übersprungenen sind ab ihrem Rang der Reihe nach dran."""
        reopen = False
        async with self.lock:
            draft = await db.current_draft(interaction.guild_id)
            if draft is None:
                draft = await db.latest_draft(interaction.guild_id)
                if draft is None or draft["status"] != "done":
                    await interaction.response.send_message(t("draft_none"), ephemeral=True)
                    return
                if draft["corrected_at"]:                  # nach /draft correct nicht mehr aufrollen
                    await interaction.response.send_message(t("draft_undo_corrected"), ephemeral=True)
                    return
                reopen = True
            elif draft["status"] == "failed":
                await interaction.response.send_message(t("draft_failed"), ephemeral=True)
                return
            slots = await db.draft_slots(draft["id"])
            done = [s for s in slots if s["status"] == "done"]
            if not done:
                await interaction.response.send_message(t("draft_nothing_to_undo"), ephemeral=True)
                return
            if reopen:
                if not await db.update_draft(draft["id"], only_if={"status": "done"}, status="running",
                                             final_message_id=None):
                    await interaction.response.send_message(t("draft_recheck"), ephemeral=True)
                    return
            last = max(done, key=lambda s: s["picked_at"] or 0)
            active = next((s for s in slots if s["status"] == "active"), None)
            bands = (await self.draft_values(draft))["bands"]
            if active:
                await db.update_slot(draft["id"], active["rank"], status="waiting", deadline=None,
                                     count=band_count(bands, pos(active)))
            await db.update_slot(draft["id"], last["rank"], status="waiting", picks="[]", picked_at=None, picked_by=None,
                                 count=band_count(bands, pos(last)))
            for s in slots:                                 # ohne T1 übersprungene bekommen ihren Zug zurück
                if s["status"] == NO_T1:
                    await db.update_slot(draft["id"], s["rank"], status="waiting", count=band_count(bands, pos(s)))
                if s.get("resume_left"):                    # R17-2: Restzeit nach einem Undo verworfen
                    await db.update_slot(draft["id"], s["rank"], resume_left=None)
            closed_amends = await self._cancel_pending_amends(draft["id"])
        if reopen:
            await self._mark_reopened(interaction.guild, draft)
        if active:
            await self._close_turn_message(interaction.guild, active)
        await self._finish_cancelled_amends(interaction.guild, draft["id"], closed_amends, "draft_amend_reason_undo")
        await self.outdate_turn_cards(interaction.guild, draft["id"], "undo")      # Z55
        await self._announce(interaction, "draft_undone", extra="draft_reopened" if reopen else "", tag=last["tag"])
        await self.write_sheet(draft["id"])
        await self.next_turn(interaction.guild, draft["id"])

    @app_commands.command(name="extend", description="Give the alliance whose turn it is more time")
    @app_commands.describe(hours="Extra hours (default: one turn after rule 4.3)")
    async def extend(self, interaction: discord.Interaction, hours: Optional[app_commands.Range[int, 1, 72]] = None):
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            hours = hours or await self.turn_hours(draft)
            if draft["status"] == "qoda" and "pending" in (draft["a_choice"], draft["b_choice"]):
                # 4.2 V7 [N]: in der Qoda-Phase verlängert extend die Qoda-Frist; Erinnerungen neu [A, Runde 6]
                deadline = max(draft.get("qoda_force_at") or time.time(), time.time()) + hours * HOUR
                await db.update_draft(draft["id"], qoda_force_at=deadline)
                tags = [draft[f"qoda_{x}"] for x in ("a", "b") if draft[f"{x}_choice"] == "pending"]
                start = time.time()
            else:
                tags = None
        if tags is not None:
            await self.schedule_qoda_reminders(interaction.guild, draft["id"], start, deadline)
            await self._announce(interaction, "draft_qoda_extended", tags=", ".join(f"[{x}]" for x in tags),
                                 when=f"<t:{int(deadline)}:F>")
            return
        async with self.lock:
            draft = await db.get_draft(draft["id"])
            if draft["status"] != "running":            # pausiert: kein Endzeitpunkt, /draft resume setzt die Restzeit
                await interaction.response.send_message(t("draft_not_running"), ephemeral=True)
                return
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            if slot is None or not slot["deadline"]:
                await interaction.response.send_message(tu(interaction, "draft_not_active"), ephemeral=True)
                return
            deadline = slot["deadline"] + hours * HOUR
            remind = {"remind_at": slot["remind_at"] + hours * HOUR} if slot.get("remind_at") else {}   # R13 N6
            await db.update_slot(draft["id"], slot["rank"], deadline=deadline, **remind)
        await self._announce(interaction, "draft_extended", tag=slot["tag"], when=f"<t:{int(deadline)}:F>")

    @app_commands.command(name="cancel", description="Cancel the territory selection")
    async def cancel(self, interaction: discord.Interaction):
        async with self.lock:
            if await db.current_draft(interaction.guild_id) is None and \
                    (waiting := await self.waiting_restart(interaction.guild_id)) is not None:
                # Review R16 M3 (Opus): wartender Senats-Neustart (Z42) - stoppen; der alte Draft bleibt abgebrochen
                if not await db.update_draft(waiting["id"], only_if={"restart_handled": 2, "restart_new_draft_id": None},
                                             restart_handled=1, restart_stfc_next=None):
                    await interaction.response.send_message(tu(interaction, "draft_cancel_raced"), ephemeral=True)
                    return
                from bot401 import votes as vt
                await interaction.response.send_message("✅", ephemeral=True)
                await self._admin(interaction.guild, t("draft_log_restart_stopped", user=interaction.user.mention,
                                                       season=waiting["season"],
                                                       id=vt.vote_ref(waiting["restart_vote_id"])))
                return
            draft = await self._current(interaction, failed_ok=True)
            if draft is None:
                return
            if draft["status"] == "launching" and draft["id"] in self.launching:
                await interaction.response.send_message(t("draft_starting"), ephemeral=True)
                return
            if draft["status"] in ("scheduled", "failed", "launching"):  # nicht (richtig) gestartet: nur Admin-Log
                disarmed_vid = draft["restart_vote_id"] if draft.get("restart_vote_id") and not draft.get("restart_handled") else None
                fields = {"status": "cancelled", "finished_at": time.time()}
                if disarmed_vid:
                    fields["restart_handled"] = 1
                if not await db.update_draft(draft["id"], only_if={"status": draft["status"]}, **fields):
                    # Review R9 N7: Start/Takt hat den Status gerade geändert (scheduled -> launching/running)
                    await interaction.response.send_message(tu(interaction, "draft_cancel_raced"), ephemeral=True)
                    return
                if draft["status"] == "scheduled" and draft.get("ranking_id"):   # geplantes Ranking entfällt mit
                    await db.update_ranking(draft["ranking_id"], only_if={"status": "planned"}, status="cancelled")
                closed_amends = await self._cancel_pending_amends(draft["id"])
                closed_merges = await self._cancel_pending_merges(draft["id"])
                early_key = "draft_log_unscheduled" if draft["status"] == "scheduled" else "draft_log_failed_cancelled"
                slot = None
            else:
                slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
                disarmed_vid = draft["restart_vote_id"] if draft.get("restart_vote_id") and not draft.get("restart_handled") else None
                fields = {"status": "cancelled", "finished_at": time.time()}
                if disarmed_vid:
                    fields["restart_handled"] = 1
                if not await db.update_draft(draft["id"], only_if={"status": draft["status"]}, **fields):
                    await interaction.response.send_message(tu(interaction, "draft_cancel_raced"), ephemeral=True)
                    return
                closed_amends = await self._cancel_pending_amends(draft["id"])
                closed_merges = await self._cancel_pending_merges(draft["id"])
                early_key = None
        await self._finish_cancelled_amends(interaction.guild, draft["id"], closed_amends, "draft_amend_reason_cancel")
        await self._close_merge_cards(interaction.guild, closed_merges)
        await self.close_all_cards(interaction.guild, draft["id"], "cancel")
        if disarmed_vid:
            await self._admin(interaction.guild, t("draft_log_cancel_disarmed_restart",
                                                   id=f"VOTE-{int(disarmed_vid):04d}", season=draft["season"]))
        if early_key:
            await self._admin(interaction.guild, t(early_key, season=draft["season"], user=interaction.user.mention))
            await interaction.response.send_message("✅", ephemeral=True)
            return
        if slot:
            await self._close_turn_message(interaction.guild, slot)
        await self._announce(interaction, "draft_cancelled")

    async def _announce(self, interaction: discord.Interaction, key: str, extra: str = "", **kw):
        """Admin-Aktion öffentlich melden (Territory-Kanal + deutscher Spiegel) und ins Admin-Log.
        extra: Schlüssel eines zweiten Absatzes (optional)."""
        kw.setdefault("user", interaction.user.mention)
        both = lambda lang: tl(lang, key, **kw) + ("\n" + tl(lang, extra) if extra else "")  # noqa: E731
        await self.post(interaction.guild, lambda lang: (both(lang), None))
        if not interaction.response.is_done():
            await interaction.response.send_message("✅", ephemeral=True)
        await self._admin(interaction.guild, both("en"))

    # ---------- Abschluss ----------
    async def finish(self, guild: discord.Guild, draft_id: int):
        async with self.lock:
            before = await db.get_draft(draft_id)
            if not before or not await db.update_draft(draft_id, only_if={"status": "running"},
                                                       status="done", finished_at=time.time()):
                return
            closed_amends = await self._cancel_pending_amends(draft_id)
            # 2b-Sicherheitsnetz: falls finish() direkt mit offener Fusionskarte gerufen wird, Default anwenden
            closed_merges = []
            for ch in await db.pending_merge_choices(draft_id):
                if await db.update_merge_choice(ch["id"], only_if={"status": "pending"},
                                                status="timeout_a", decided_at=time.time()):
                    await db.update_slot(draft_id, ch["drop_rank"], status="merged", picks="[]",
                                         deadline=None, remind_at=None)
                    closed_merges.append(ch)
            draft = await db.get_draft(draft_id)
        await self._finish_cancelled_amends(guild, draft_id, closed_amends, "draft_amend_reason_finish")
        await self._close_merge_cards(guild, closed_merges)
        await self.close_all_cards(guild, draft_id, "finish")
        first = before["finished_at"] is None   # nach /draft undo: Qoda-Zeile nicht doppelt
        slots = await db.draft_slots(draft_id)
        try:
            final = await self.post_final(guild, draft, slots)
        except Exception as exc:  # noqa: BLE001 - Review R16 M2 (Opus): Qoda-Zeile und Blatt trotzdem, Post später
            log.warning("Ergebnis-Post fehlgeschlagen: %s", exc)
            final = None
        if final is None:
            await self._admin(guild, t("draft_log_final_post_failed", season=draft["season"]), ping=True)
            await self.queue_announcement(guild, draft_id, "final")
        if first and (draft["qoda_a"] or draft["qoda_b"]):
            passed = qoda_passed(draft, slots)
            took = [tag for tag, c in ((draft["qoda_a"], draft["a_choice"]), (draft["qoda_b"], draft["b_choice"]))
                    if tag and c != "keep" and tag not in passed]          # G2 [N]: nach beidseitigem Pass genommen
            note = qoda_sheet_note(draft, took)
            top = season_top(draft, slots, int((await self.draft_values(draft)).get("qoda_top") or 6))
            await self.sheet.queue(sheets.QODA, [draft["season"], draft["qoda_a"] or "", draft["qoda_b"] or "",
                                                 ", ".join(passed), note, ", ".join(top)])
            for tag in took:
                await self._admin(guild, t("draft_log_qoda_took_after_pass", season=draft["season"], tag=tag))
            await self.refresh_qoda_history(guild, draft)
        await self.write_sheet(draft_id)
        await self._admin(guild, t("draft_log_done" if final is not None else "draft_log_done_unposted",
                                   season=draft["season"]))

    async def _mark_reopened(self, guild: discord.Guild, draft: dict):
        """Alter Ergebnis-Post: Hinweis, dass er nach /draft undo nicht mehr gilt (ein neuer folgt am Ende)."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "final_allocations") or _channel(guild, config, "territory")
        if channel and draft["final_message_id"]:
            try:
                await channel.get_partial_message(draft["final_message_id"]).edit(content=t("draft_reopened_post"))
            except discord.HTTPException as exc:
                log.warning("Ergebnis-Post nicht als überholt markiert: %s", exc)

    async def post_final(self, guild: discord.Guild, draft: dict, slots: List[dict],
                         corrected: Optional[Tuple[discord.abc.User, List[str]]] = None,
                         late: bool = False) -> Optional[discord.Message]:
        """Ergebnis in #final-allocations (Karte + Link); merkt sich den Post für spätere Korrekturen.
        late: nachgeholter Post (Z50-Nachholung, Review R16 M2) - mit Hinweis „posted late“."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "final_allocations") or _channel(guild, config, "territory")
        if channel is None:
            return None
        pending_roe = set(await db.pending_roe_tags(guild.id))
        lines = [f"{s['rank']}. [{s['tag']}]" + (" (RoE pending)" if s["tag"] in pending_roe else "")
                 + f" ({len(picks_of(s))}): {self.map.names(picks_of(s)) or '–'}" for s in slots]
        if corrected:
            lines = [t("draft_corrected_by", user=corrected[0].mention)] + [f"✏️ {c}" for c in corrected[1]] + [""] + lines
        if late:
            lines = [t("draft_posted_late"), ""] + lines
        free = self.map.selectable - taken_by(slots)
        title = t("draft_final_corrected" if corrected else "draft_final_title", season=draft["season"])
        embed = discord.Embed(title=title, description="\n".join(lines)[:3800], color=discord.Color.gold())
        embed.add_field(name=t("draft_free"), value=self.map.names(free)[:1024] or "–", inline=False)
        embed.add_field(name=t("draft_map"), value=t("draft_map_link", url=self.link(draft, slots)), inline=False)
        embed.set_image(url="attachment://map.png")
        embed.set_footer(text="Map data: territory.lol (Gherkin's Territory Helper)")
        msg = await channel.send(embed=embed, file=await self.image(slots, title=f"Season {draft['season']} - final",
                                                                   resources=True),
                                 allowed_mentions=NONE_MENTIONS)
        await db.update_draft(draft["id"], final_message_id=msg.id)
        await self.notify_discussion(guild, lambda lang: (None, discord.Embed(
            title=tl(lang, "draft_final_corrected" if corrected else "draft_final_title", season=draft["season"]))),
            msg.jump_url, config)
        return msg

    # ---------- /draft correct ----------
    @app_commands.command(name="correct", description="After the end: post corrected allocations (territory.lol map)")
    @app_commands.describe(link="territory.lol link with the agreed changes (start from the map in the final post)")
    async def correct(self, interaction: discord.Interaction, link: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = await db.latest_draft(interaction.guild_id)
        if draft is None:
            await interaction.followup.send(t("draft_correct_none"), ephemeral=True)
            return
        if draft["status"] != "done":
            await interaction.followup.send(t("draft_correct_running"), ephemeral=True)
            return
        if self.map is None and await self.load_map() is None:
            await interaction.followup.send(t("draft_no_map"), ephemeral=True)
            return
        try:
            entries = self.map.decode_link(link)
        except (ValueError, UnicodeDecodeError):
            await interaction.followup.send(t("draft_correct_bad"), ephemeral=True)
            return
        slots = await db.draft_slots(draft["id"])
        new, errors, hints = correction(self.map, entries, slots, draft["season"], values=await self.draft_values(draft))
        if errors:
            await interaction.followup.send(_fit_errors("draft_correct_errors", [f"❌ {e}" for e in errors]),
                                            ephemeral=True)
            return
        diff = changes(self.map, slots, new)
        if not diff:
            await interaction.followup.send(t("draft_correct_same"), ephemeral=True)
            return
        embed = discord.Embed(title=t("draft_correct_title", season=draft["season"]), color=discord.Color.orange(),
                              description=t("draft_correct_hint") + "\n\n" + "\n".join(f"✏️ {c}" for c in diff))
        if hints:
            embed.add_field(name=t("draft_correct_warnings"), value="\n".join(f"⚠️ {h}" for h in hints)[:1024],
                            inline=False)
        preview = [dict(s, picks=json.dumps(new.get(s["tag"], []))) for s in slots]
        embed.set_image(url="attachment://map.png")
        await interaction.followup.send(embed=embed, ephemeral=True,
                                        file=await self.image(preview, title=f"Season {draft['season']} - corrected",
                                                              resources=True),
                                        view=CorrectView(self, interaction.user.id, draft["id"], new))

    async def apply_correction(self, interaction: discord.Interaction, draft_id: int, new: Dict[str, List[str]]):
        guild = interaction.guild
        async with self.lock:
            draft = await db.get_draft(draft_id)
            latest = await db.latest_draft(guild.id)
            if not draft or draft["status"] != "done" or not latest or latest["id"] != draft_id:
                await interaction.followup.send(t("draft_correct_none"), ephemeral=True)
                return
            slots = await db.draft_slots(draft_id)
            diff = changes(self.map, slots, new)
            for slot in slots:
                if set(picks_of(slot)) != set(new.get(slot["tag"], [])):
                    await db.update_slot(draft_id, slot["rank"], picks=json.dumps(new.get(slot["tag"], [])))
            await db.update_draft(draft_id, corrected_at=time.time())
        passed_before = qoda_passed(draft, slots) if draft["qoda_a"] or draft["qoda_b"] else None
        slots = await db.draft_slots(draft_id)
        old_id = draft["final_message_id"]
        msg = await self.post_final(guild, draft, slots, corrected=(interaction.user, diff))
        if old_id and msg is not None:
            try:
                await msg.channel.get_partial_message(old_id).edit(content=t("draft_superseded", url=msg.jump_url))
            except discord.HTTPException:
                pass
        await self.write_sheet(draft_id)
        await self._admin(guild, t("draft_log_corrected", season=draft["season"], user=interaction.user.mention,
                                   changes="\n".join(diff)))
        if passed_before is not None and qoda_passed(draft, slots) != passed_before:
            # G2: die Zeile der Qoda History steht seit dem Abschluss im Sheet - die Korrektur ändert, wer als
            # Qoda-Halter zählt; das Sheet nicht still umschreiben, Admins sagen, was dort stehen muss
            passed = qoda_passed(draft, slots)
            await self._admin(guild, t("draft_log_qoda_history_fix", season=draft["season"],
                                       passed=", ".join(f"[{x}]" for x in passed) or "–"), ping=True)
        await interaction.followup.send(f"✅ {msg.jump_url}" if msg else "✅", ephemeral=True)

    async def write_sheet(self, draft_id: int):
        """Blatt Territory Draft = aktueller Stand (Rang, Anzahl, Allianz, Gebiete, Status)."""
        if not (self.sheet and self.sheet.client and self.map):
            return
        rows = [[str(pos(s)), str(s["count"]), s["tag"], self.map.names(picks_of(s)), s["status"]]
                for s in await db.draft_slots(draft_id)]
        try:
            await self.sheet.client.replace(sheets.TERRITORY, rows)
        except Exception as exc:  # noqa: BLE001 - nicht kritisch
            log.warning("Blatt Territory Draft nicht beschreibbar: %s", exc)

    async def amend_shortfall(self, slots: List[dict], new: Dict[str, List[str]]) -> bool:
        """True, wenn vor dieser Änderung noch alle offenen Ränge (inkl. aktivem Zug) ihre volle Anzahl bekommen
        konnten, danach aber nicht mehr."""
        if self.map is None:
            return False
        bands = (await self.draft_values(await db.get_draft(slots[0]["draft_id"])))["bands"] if slots else None
        sizes = [band_count(bands, pos(s)) for s in slots if s["status"] in ("active", "waiting")]
        if not sizes:
            return False
        old_taken = taken_by(slots)
        new_taken = taken_by(self._amended(slots, new))
        if old_taken == new_taken:
            return False
        async with self.search:
            before = await asyncio.to_thread(self.map.can_fill, sizes, old_taken)
            if before is not True:
                return False
            after = await asyncio.to_thread(self.map.can_fill, sizes, new_taken)
        return after is False

    async def _missing_contacts(self, guild: discord.Guild, tags: Iterable[str]) -> List[str]:
        """Harter Fehler, wenn eine geänderte Allianz niemanden auf Discord hat, der zustimmen kann."""
        return [t("draft_amend_no_contact_err", tag=tag) for tag in tags if not await self.contacts(guild, tag)]

    async def amend_warnings(self, guild: discord.Guild, slots: List[dict], new: Dict[str, List[str]],
                             isolates: bool = True, draft: Optional[dict] = None) -> List[str]:
        """Warnungen zu einer Änderung: Allianz gibt alles ab, Qoda A/B gibt Qoda-Gebiete (auch teilweise) ab,
        T1 wird eingeschlossen."""
        out = []
        by_tag = {s["tag"]: s for s in slots}
        drops = qoda_dropped(self.map, slots, new, draft=draft)
        for tag, tids in new.items():
            slot = by_tag.get(tag)
            if slot is not None and not tids and picks_of(slot):
                out.append(t("draft_amend_empty_qoda" if (slot["qoda"] in ("A", "B", "solo") or tag in drops)
                             else "draft_amend_empty", tag=tag))
            elif drops.get(tag) == "qoda" and slot is not None and self.map is not None:
                second = {tid for tid, ter in self.map.territories.items() if ter.name in tt.QODA_A_SECOND}
                nujord = {tid for tid, ter in self.map.territories.items() if ter.name == tt.QODA_B_FIXED}
                watched = ({tt.QODA_ID} | second) if slot["qoda"] == "A" else (
                    (nujord | second) if slot["qoda"] == "B" else {tt.QODA_ID} if slot["qoda"] == "solo"
                    else ({tt.QODA_ID} | second | nujord))
                lost = sorted((set(picks_of(slot)) - set(tids)) & watched)
                out.append(t("draft_amend_qoda_drop", tag=tag, names=self.map.names(lost)))
        lonely = amend_isolates(self.map, slots, new) if isolates and self.map is not None else []
        if lonely:                                  # in der Vorschau eigenes Feld (siehe amend)
            out.append(t("draft_amend_isolates_card", names=self.map.names(lonely)))
        return out

    async def _cancel_pending_amends(self, draft_id: int, tags: Optional[Set[str]] = None) -> List[dict]:
        """Unter self.lock: offene Änderungen dieses Drafts auf 'cancelled' setzen (tags: nur die mit einer dieser
        Allianzen - Paket 4.1, Wegfall)."""
        closed = []
        for amend in await db.pending_amends(draft_id):
            if tags is not None and not (set(json.loads(amend["affected"] or "[]")) | set(json.loads(amend["new"] or "{}"))) & tags:
                continue
            if await db.update_amend(amend["id"], only_if={"status": "pending"}, status="cancelled",
                                     closed_at=time.time()):
                fresh = await db.get_amend(amend["id"])
                if fresh is not None:
                    closed.append(fresh)
        return closed

    async def _finish_cancelled_amends(self, guild: discord.Guild, draft_id: int, amends: List[dict], reason_key: str):
        """Außerhalb von self.lock: Karten geschlossener Änderungen ohne Buttons aktualisieren und im Admin-Log melden."""
        if not amends:
            return
        slots = await db.draft_slots(draft_id)
        reason = t(reason_key)
        for amend in amends:
            await self._edit_amend(guild, amend, slots, "cancelled", t("draft_amend_auto_cancelled", reason=reason))
            await self._admin(guild, t("draft_log_amend_auto_cancelled", id=amend["id"], reason=reason))

    # ---------- /draft amend (To-do 31) ----------
    @app_commands.command(name="amend", description="During the draft: change confirmed picks the alliances agreed on")
    @app_commands.describe(link="territory.lol link with the agreed changes (start from the map in the latest post)")
    async def amend(self, interaction: discord.Interaction, link: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = await db.current_draft(interaction.guild_id)
        if draft is not None and draft["status"] == "scheduled" and await db.restart_origin(draft["id"]):
            await interaction.followup.send(t("draft_restart_pending_wait"), ephemeral=True)   # W9: zweiter Antrag
            return
        if draft is None or draft["status"] not in AMEND_STATUS:
            await interaction.followup.send(t("draft_amend_none"), ephemeral=True)
            return
        pending = await db.pending_amends(draft["id"])
        if pending:
            await interaction.followup.send(t("draft_amend_pending", link=await self._amend_link(
                interaction.guild, pending[0])), ephemeral=True)
            return
        if self.map is None and await self.load_map() is None:
            await interaction.followup.send(t("draft_no_map"), ephemeral=True)
            return
        try:
            entries = self.map.decode_link(link)
        except (ValueError, UnicodeDecodeError):
            await interaction.followup.send(t("draft_correct_bad"), ephemeral=True)
            return
        slots = await db.draft_slots(draft["id"])
        new, errors, hints = amend_check(self.map, entries, slots, draft["season"], await self.draft_values(draft))
        if errors:
            await interaction.followup.send(_fit_errors("draft_correct_errors", [f"❌ {e}" for e in errors]),
                                            ephemeral=True)
            return
        if not new:
            await interaction.followup.send(t("draft_correct_same"), ephemeral=True)
            return
        missing = await self._missing_contacts(interaction.guild, new)
        if missing:
            await interaction.followup.send(_fit_errors("draft_correct_errors", [f"❌ {e}" for e in missing]),
                                            ephemeral=True)
            return
        diff = changes(self.map, slots, new)
        short = await self.amend_shortfall(slots, new)
        isolates = amend_isolates(self.map, slots, new)
        drops = qoda_dropped(self.map, slots, new, draft=draft)
        warnings = await self.amend_warnings(interaction.guild, slots, new, isolates=False, draft=draft)
        embed = discord.Embed(title=t("draft_amend_title"), color=discord.Color.orange(),
                              description=(t("draft_amend_preview_hint") + "\n\n" + "\n".join(f"✏️ {c}" for c in diff))[:4000])
        if isolates:
            embed.add_field(name=t("draft_isolates_title"), inline=False,
                            value=t("draft_amend_isolates", names=self.map.names(isolates)))
        if short:
            embed.add_field(name=t("draft_short_title"), value=t("draft_amend_short_warning"), inline=False)
        if warnings or hints:
            embed.add_field(name=t("draft_correct_warnings"), inline=False,
                            value="\n".join(f"⚠️ {h}" for h in warnings + hints)[:1024])
        embed.set_image(url="attachment://map.png")
        await interaction.followup.send(
            embed=embed, ephemeral=True,
            file=await self.image(self._amended(slots, new), title=f"Season {draft['season']}"),
            view=AmendView(self, interaction.user.id, draft["id"], new, isolates,
                           qoda_drops=drops, season=draft["season"], diff=diff))

    @staticmethod
    def _amended(slots: List[dict], new: Dict[str, List[str]]) -> List[dict]:
        return [dict(s, picks=json.dumps(new[s["tag"]])) if s["tag"] in new else s for s in slots]

    async def _amend_link(self, guild: discord.Guild, amend: dict) -> str:
        channel = _channel(guild, await db.get_config(guild.id), "territory")
        return channel.get_partial_message(amend["message_id"]).jump_url if channel and amend["message_id"] else "–"

    @staticmethod
    def _amend_build(amend: dict, slots: List[dict], state: str = "pending", note: str = "", short: bool = False,
                     warnings: List[str] = ()):
        agreed, diff = json.loads(amend["agreed"]), json.loads(amend["diff"])

        def build(lang):
            color = {"pending": discord.Color.orange(), "applied": discord.Color.green()}.get(state,
                                                                                            discord.Color.dark_grey())
            text = "\n".join(f"✏️ {c}" for c in diff)
            if state == "pending":
                text += "\n\n" + tl(lang, "draft_amend_text")
            if note:
                text += "\n\n" + note
            embed = discord.Embed(title=tl(lang, f"draft_amend_title_{state}"), description=text[:4000], color=color)
            if short and state == "pending":
                embed.add_field(name=tl(lang, "draft_short_title"), value=tl(lang, "draft_amend_short_card"),
                                inline=False)
            if warnings and state == "pending":
                embed.add_field(name=tl(lang, "draft_correct_warnings"), inline=False,
                                value="\n".join(f"⚠️ {w}" for w in warnings)[:1024])
            embed.add_field(name=tl(lang, "draft_amend_field"), inline=False, value="\n".join(
                f"[{tag}] " + (f"✅ <@{agreed[tag]}>" if tag in agreed else "⏳")
                for tag in json.loads(amend["affected"]))[:1024])
            embed.set_footer(text=f"Change #{amend['id']}")
            return None, embed
        return build

    async def _post_amend_core(self, interaction: discord.Interaction, draft_id: int, new: Dict[str, List[str]],
                               isolates: List[str] = ()) -> Tuple[Optional[discord.Message], Optional[str]]:
        """Gemeinsamer Kern für post_amend und ask_senate_restart. -> (gepostete Nachricht, Fehlertext oder None)."""
        guild = interaction.guild
        if self.map is None and await self.load_map() is None:
            return None, t("draft_no_map")
        pre_slots = await db.draft_slots(draft_id)
        pre_taken = taken_by(pre_slots)
        short = await self.amend_shortfall(pre_slots, new)
        async with self.lock:
            draft = await db.get_draft(draft_id)
            if draft is None or draft["status"] not in AMEND_STATUS or await db.pending_amends(draft_id):
                return None, t("draft_amend_none")
            slots = await db.draft_slots(draft_id)
            entries = {s["tag"]: new.get(s["tag"], picks_of(s)) for s in slots}
            changed, errors, _hints = amend_check(self.map, entries, slots, draft["season"],
                                                  await self.draft_values(draft))
            if errors:
                return None, _fit_errors("draft_correct_errors", [f"❌ {e}" for e in errors])
            if not changed:
                return None, t("draft_correct_same")
            missing = await self._missing_contacts(guild, changed)
            if missing:
                return None, _fit_errors("draft_correct_errors", [f"❌ {e}" for e in missing])
            fresh = set(amend_isolates(self.map, slots, changed)) - set(isolates)
            if fresh:                                   # inzwischen schließt die Änderung ein T1 ein: neu bestätigen
                return None, t("draft_amend_isolates_new", names=self.map.names(sorted(fresh)))
            affected = [s["tag"] for s in slots if s["tag"] in changed]
            diff = changes(self.map, slots, changed)
            aid = await db.create_amend(draft_id, changed, affected, diff, interaction.user.id)
        amend = await db.get_amend(aid)
        if taken_by(slots) != pre_taken:
            short = await self.amend_shortfall(slots, changed)
        warnings = await self.amend_warnings(guild, slots, changed, draft=draft)
        ping = []
        for tag in affected:
            ping += await self.contacts(guild, tag)
        view = discord.ui.View(timeout=None)
        view.add_item(AmendButton("ok", aid))
        view.add_item(AmendButton("x", aid))
        msg = None
        try:
            img = await self.image(self._amended(slots, changed), title=f"Season {draft['season']}")
            msg = await self.post(guild, self._amend_build(amend, slots, short=short, warnings=warnings), view=view,
                                  ping=list(dict.fromkeys(ping)), image=img)
        except Exception:  # noqa: BLE001 - bei Fehler sofort aufräumen, sonst bleibt /draft amend blockiert
            log.exception("Änderungskarte #%s konnte nicht gepostet werden", aid)
        if msg is None:
            async with self.lock:
                await db.update_amend(aid, only_if={"status": "pending"}, status="cancelled", closed_at=time.time())
            await self._admin(guild, t("draft_log_amend_post_failed", id=aid))
            return None, t("draft_amend_post_failed")
        await db.update_amend(aid, message_id=msg.id)
        await self._admin(guild, t("draft_log_amend_posted", user=interaction.user.mention, changes="; ".join(diff)))
        return msg, None

    async def post_amend(self, interaction: discord.Interaction, draft_id: int, new: Dict[str, List[str]],
                         isolates: List[str] = ()):
        msg, err = await self._post_amend_core(interaction, draft_id, new, isolates)
        if err is not None:
            await interaction.followup.send(err, ephemeral=True)
            return
        await interaction.followup.send(t("draft_amend_posted", link=msg.jump_url), ephemeral=True)

    async def ask_senate_restart(self, interaction: discord.Interaction, draft_id: int, new: Dict[str, List[str]],
                                 isolates: List[str], title: str, text: str, reason: str,
                                 duration: int, quorum: bool, mode: str = "secret"):
        """Postet die Änderung sofort zur Zustimmung und startet zusätzlich eine Senats-Neustart-Abstimmung
        (maximal eine laufende je Draft; geheim oder offen wählbar, Default geheim)."""
        guild = interaction.guild
        draft = await db.get_draft(draft_id)
        if draft is None or draft["status"] not in AMEND_STATUS:
            await interaction.followup.send(t("draft_amend_none"), ephemeral=True)
            return
        running = await self.active_restart_vote(guild, draft)
        if running is not None:
            await interaction.followup.send(t("draft_restart_already", link=running[1]), ephemeral=True)
            return
        votes_cog = self.bot.get_cog("VotesCog")
        if votes_cog is None:
            await interaction.followup.send(t("draft_restart_no_votes_cog"), ephemeral=True)
            return
        msg, err = await self._post_amend_core(interaction, draft_id, new, isolates)
        if err is not None:
            await interaction.followup.send(err, ephemeral=True)
            return
        full_text = f"**Reason:** {reason}\n\n{text}".strip() if reason else text
        chosen_mode = mode if mode in ("secret", "open") else "secret"
        vid, vote_link, vote_err = await votes_cog.start_draft_restart_vote(
            guild, interaction.user, draft_id, title, full_text, duration, quorum, mode=chosen_mode)
        if vid is None:
            await interaction.followup.send(
                t("draft_restart_vote_failed", amend_link=msg.jump_url, reason=vote_err or t("error")), ephemeral=True)
            return
        async with self.lock:
            await db.update_draft(draft_id, restart_vote_id=vid, restart_handled=0)
        v = await db.get_vote(vid)
        end_ts = f"<t:{int(v['end_at'])}:F>" if v else "–"
        await self._admin(guild, t("draft_log_restart_vote_started", user=interaction.user.mention,
                                   id=f"VOTE-{vid:04d}", link=vote_link, reason=reason or "–"))
        await interaction.followup.send(
            t("draft_restart_started", amend_link=msg.jump_url, vote_link=vote_link, end=end_ts), ephemeral=True)

    def schedule_restart_vote(self, guild: discord.Guild, vote: dict) -> Optional[asyncio.Task]:
        """Startet die Auswertung einer Senats-Neustart-Abstimmung als eigenen Hintergrund-Task, damit
        VotesCog.end_vote() und DraftCog.deadlines() nicht auf reset_channels() warten (2d)."""
        vid = vote.get("id")
        if vid is not None and vid in self._restart_vote_ids:
            return None
        if vid is not None:
            self._restart_vote_ids.add(vid)

        async def _runner():
            try:
                await self.handle_restart_vote(guild, vote)
            except Exception:  # noqa: BLE001 - deadlines()/recover_after_restart() holt idempotent nach
                log.exception("Hintergrund-Neustart für Abstimmung %s fehlgeschlagen", vid)
            finally:
                if vid is not None:
                    self._restart_vote_ids.discard(vid)
                self._restart_tasks.discard(asyncio.current_task())

        task = asyncio.create_task(_runner())
        self._restart_tasks.add(task)
        task.add_done_callback(lambda tsk: (self._restart_tasks.discard(tsk),
                                            self._restart_vote_ids.discard(vid) if vid is not None else None))
        return task

    async def season_started(self, draft: dict, now: Optional[float] = None) -> bool:
        """Hat die Season dieses Drafts begonnen (Season-Start aus seinem Ranking-Datensatz)? Ohne Datensatz: nein."""
        ranking = await db.get_ranking(draft["ranking_id"]) if draft.get("ranking_id") else None
        start = ranking.get("season_start") if ranking else None
        return bool(start) and (time.time() if now is None else now) >= float(start)

    async def season_start_ping(self, guild: discord.Guild, draft: dict, now: Optional[float] = None) -> bool:
        """X6/F16 [N]: läuft der Draft am Season-Start noch, einmal die Admins pingen (keine Automatik)."""
        if not await self.season_started(draft, now):
            return False
        if not await db.update_draft(draft["id"], only_if={"season_pinged": 0}, season_pinged=1):
            return False
        await self._admin(guild, t("draft_log_season_started_running", season=draft["season"],
                                   status=draft["status"]), ping=True)
        return True

    async def _check_pending_restarts(self, guild: discord.Guild, inline: bool = False):
        """Backup/Recovery: holt abgeschlossene oder mitten im Neustart abgebrochene (restart_handled=2)
        Senats-Neustart-Abstimmungen idempotent nach. Im Minutentakt (inline=False) als Hintergrund-Task (2d)."""
        for d in await db.pending_restart_drafts():
            if d["guild_id"] != guild.id:
                continue
            if not d.get("restart_vote_id"):
                if d.get("restart_handled") == 2 and d.get("restart_new_draft_id") is None and inline:
                    await self.handle_restart_vote(guild, self._admin_restart_vote(d["id"]), admin=True)   # 4.2-Karte
                elif d.get("restart_handled") == 2 and d.get("restart_new_draft_id") is None \
                        and ("admin", d["id"]) not in self._restart_vote_ids:
                    self._restart_vote_ids.add(("admin", d["id"]))
                    task = asyncio.create_task(self.handle_restart_vote(guild, self._admin_restart_vote(d["id"]),
                                                                        admin=True))
                    self._restart_tasks.add(task)
                    task.add_done_callback(lambda tsk, key=("admin", d["id"]): (
                        self._restart_tasks.discard(tsk), self._restart_vote_ids.discard(key)))
                continue
            v = await db.get_vote(d["restart_vote_id"])
            if v is not None and v["status"] in ("done", "cancelled"):
                if inline:
                    await self.handle_restart_vote(guild, v)
                else:
                    self.schedule_restart_vote(guild, v)

    async def handle_restart_vote(self, guild: discord.Guild, vote: dict, admin: bool = False) -> bool:
        """Wertet das Ergebnis einer Senats-Neustart-Abstimmung aus.
        - 2a: Handelt niemals für abgebrochene oder bereits ersetzte Drafts; vote.id muss zu draft.restart_vote_id passen.
        - 2b: Filtert eigene Saison aus Qoda History (nach fertiggestelltem Draft) + ID-basierte Ranking-Prüfung.
        - 2c: Zwischenzustand restart_handled=2 + sofortiges Admin-Log + atomares create_restarted_draft (2 -> 1).
        Liefert True, wenn ein Neustart angestoßen wurde."""
        from bot401 import votes as vt
        draft_id = vote.get("draft_restart_id")
        if not draft_id or vote.get("status") not in ("done", "cancelled"):
            return False
        result = json.loads(vote["result"]) if vote.get("result") else {}
        passed = vote["status"] == "done" and result.get("tag") == vt.TAG_PASSED
        vote_ref = t("draft_restart_ref_admin") if admin else vt.vote_ref(vote["id"])

        async with self.start_lock:
            resuming = False
            obsolete_season = None
            non_pass_key = None
            async with self.lock:
                old = await db.get_draft(draft_id)
                if old is None or old.get("restart_handled") == 1:
                    return False
                if not admin and old.get("restart_vote_id") != vote["id"]:
                    return False
                cur = await db.current_draft(guild.id)
                latest = await db.latest_draft(guild.id)
                replaced = (cur is not None and cur["id"] != draft_id) or (latest is not None and latest["id"] > draft_id)
                if old.get("restart_handled") == 2:
                    if old.get("restart_new_draft_id") is not None or replaced:
                        await db.update_draft(draft_id, only_if={"restart_handled": 2}, restart_handled=1)
                        if replaced:
                            obsolete_season = old["season"]
                        old = None
                    elif (old.get("restart_stfc_next") or 0) > time.time():    # Z42: wartet auf stfc.pro
                        return False
                    elif await self.season_started(old):
                        # Review R16 M3 (Opus): 3.3 [N] auch nach dem Warten - kein automatischer Neustart mitten in der
                        # Season; der alte Draft bleibt abgebrochen, Admins entscheiden (Start „late“ von Hand)
                        if not await db.update_draft(draft_id, only_if={"restart_handled": 2}, restart_handled=1,
                                                     restart_stfc_next=None):
                            return False
                        non_pass_key = "draft_log_restart_late_season"
                        no_season = old["season"]
                        old = None
                    else:
                        resuming = True
                        old_slots = await db.draft_slots(draft_id)
                        active_slot = next((s for s in old_slots if s["status"] == "active"), None)
                        closed_amends = await self._cancel_pending_amends(draft_id)
                        closed_merges = await self._cancel_pending_merges(draft_id)
                        was_done = bool(old.get("final_message_id"))
                elif old["status"] == "cancelled" or replaced:
                    # 2a: Manuell abgebrochen oder schon durch neueren Draft ersetzt -> niemals neu starten!
                    await db.update_draft(draft_id, only_if={"restart_handled": 0}, restart_handled=1)
                    obsolete_season = old["season"]
                    old = None
                elif not passed:
                    if not await db.update_draft(draft_id, only_if={"restart_handled": 0}, restart_handled=1):
                        return False
                    non_pass_key = "draft_log_restart_cancelled" if vote["status"] == "cancelled" else "draft_log_restart_no"
                    no_season = old["season"]
                    old = None
                elif await self.season_started(old):
                    # 3.3 [N] (Review R10 H1): nach dem Season-Start kein automatischer Neustart - Admins entscheiden
                    # (Karte kommt mit Paket 3; bis dahin Admin-Log mit Ping, der Draft bleibt unverändert)
                    if not await db.update_draft(draft_id, only_if={"restart_handled": 0}, restart_handled=1):
                        return False
                    non_pass_key = "draft_log_restart_after_season"
                    no_season = old["season"]
                    old = None
                else:
                    if not await db.update_draft(draft_id, only_if={"restart_handled": 0},
                                                 restart_handled=2, status="cancelled", finished_at=time.time()):
                        return False
                    old_slots = await db.draft_slots(draft_id)
                    active_slot = next((s for s in old_slots if s["status"] == "active"), None)
                    closed_amends = await self._cancel_pending_amends(draft_id)
                    closed_merges = await self._cancel_pending_merges(draft_id)
                    was_done = old["status"] == "done"

            if old is None:
                if obsolete_season is not None:
                    await self._admin(guild, t("draft_log_restart_obsolete", season=obsolete_season, id=vote_ref))
                elif non_pass_key is not None:
                    await self._admin(guild, t(non_pass_key, season=no_season, id=vote_ref),
                                      ping=non_pass_key in ("draft_log_restart_after_season",
                                                             "draft_log_restart_late_season"))
                return False

            # Sofort vor allen externen Nebeneffekten loggen (2c: auch bei Crash sichtbar)
            if not resuming:
                await self._admin(guild, t("draft_log_restart_yes", season=old["season"], id=vote_ref))

            await self._finish_cancelled_amends(guild, draft_id, closed_amends, "draft_amend_reason_cancel")
            await self._close_merge_cards(guild, closed_merges)
            await self.close_all_cards(guild, draft_id, "restart")
            if active_slot:
                await self._close_turn_message(guild, active_slot)
            if was_done:
                config = await db.get_config(guild.id)
                ch = _channel(guild, config, "final_allocations") or _channel(guild, config, "territory")
                if ch and old.get("final_message_id"):
                    try:
                        await ch.get_partial_message(old["final_message_id"]).edit(content=t("draft_restart_overruled"))
                    except discord.HTTPException as exc:
                        log.warning("Ergebnis-Post nicht als überholt markiert: %s", exc)
                drop_ids = [rid for rid, tab, row in await db.pending_rows()
                            if tab == sheets.QODA and row and str(row[0]) == str(old["season"])]
                if drop_ids:
                    await db.drop_rows(drop_ids)
                elif not resuming:
                    await self._admin(guild, t("draft_log_restart_qoda_warn", season=old["season"]))

            # 2a: Ursprünglich gezogene Rangliste (unberührt von missed()/swap_slots!)
            if old.get("initial_ranking"):
                init_raw = sorted(json.loads(old["initial_ranking"]), key=lambda x: int(x["rank"]))
                init_entries = [(item["tag"], item.get("stfc_id")) for item in init_raw]
            else:
                init_entries = [(s["tag"], None) for s in sorted(old_slots, key=lambda s: s["rank"])]

            ranking = await db.get_ranking(old["ranking_id"]) if old.get("ranking_id") else None
            found, waiting = await self.restart_stfc(guild, old)          # Z42 [N]
            if waiting:
                return False
            plan, restart_merge_new, partial, hand_wait = None, [], None, []
            if ranking is not None and ranking["status"] in ("frozen", "used"):   # used: Season-Start vorbei (R9 N1)
                # V5 (Review R9 M6): Neustart = alles neu bis auf das Ranking - Reihenfolge, eingefrorene Werte, Hand-Qoda
                # (bleibt, solange die Halter dabei sind; sonst bis Paket 3 Vorschlag wie beim Start)
                plan = await self.start_plan_from(guild, ranking, exclude_season=old["season"], found=found,
                                                  strict=found is not None)          # P3: gespeicherter Stand
                if plan.get("merge_new"):
                    # Review R16 H1 (Opus) [A]: X + Y -> Z ohne Admin-Wahl - bis zur Neustart-Karte (W9) gleich die
                    # Vorgabe nach Ablauf der F12-Karte (Z bekommt den höheren Platz), laut gemeldet. Nicht am Datensatz
                    # gespeichert: ein neuer Start von Hand fragt wieder mit der Karte.
                    restart_merge_new = plan["merge_new"]
                    choice = _json_of(ranking.get("merge_new_choice"), {})
                    for ev in restart_merge_new:
                        choice.setdefault(str(ev["target_id"]), "z")
                    plan = await self.start_plan_from(guild, dict(ranking, merge_new_choice=json.dumps(choice)),
                                                      exclude_season=old["season"], found=found,
                                                      strict=found is not None)
                new_slots, dropped, renamed, new_initial = (plan["slots"], plan["dropped"], plan["renamed"],
                                                            plan["initial_ranking"])
                partial = plan.get("partial")
                plan_qoda = (plan["a"], plan["b"])
                conflicts = plan.get("conflicts") or []
            else:
                # 2b: ID-basierte Ranking-Prüfung (umbenannte bleiben erhalten, aufgelöste raus, Aufrücken)
                report: dict = {}
                new_slots, dropped, renamed, new_initial = await self.check_ranking_live(
                    init_entries, found=found, strict=found is not None, report=report)
                partial = report.get("partial")
                plan_qoda = None
                conflicts = []
            kept_tags = [tag for _r, tag, _c in new_slots]
            rename_map = dict(renamed)
            qoda_a = rename_map.get(old["qoda_a"], old["qoda_a"]) if old["qoda_a"] else None
            qoda_b = rename_map.get(old["qoda_b"], old["qoda_b"]) if old["qoda_b"] else None
            if self.sheet and self.sheet.client:
                try:
                    raw_history = sheets.parse_qoda_history(await self.sheet.client.values(sheets.QODA))
                    # 2b: Bereits geschriebene Zeile derselben Saison herausfiltern (sonst falsche Qoda A/B!)
                    history = [row for row in raw_history if str(row[0]).strip() != str(old["season"]).strip()]
                    qoda_a, qoda_b = sheets.qoda_proposal(history, kept_tags)
                except Exception:  # noqa: BLE001
                    pass
            if plan_qoda is not None:
                qoda_a, qoda_b = plan_qoda
            kept_set = set(kept_tags)
            qoda_a = qoda_a if qoda_a in kept_set else None
            qoda_b = qoda_b if qoda_b in kept_set else None
            hand_wait = self.restart_hand_missing(ranking, plan, new_initial, kept_set)
            if hand_wait:
                # W9 [N]: eine der beiden Hand-Qoda-Allianzen fehlt - der Neustart wartet als „scheduled“ (ohne Plätze)
                # auf die Karte „Change Qoda“ (F7: 8 h, aufgerundet auf 06:00/18:00 UTC); danach normaler Start mit
                # den Prüfungen des geplanten Starts
                new_did = await db.create_restarted_draft(
                    draft_id, guild.id, old["season"], old["start_date"], [], None, None,
                    initial_ranking=new_initial, ranking_id=old.get("ranking_id"), status="scheduled",
                    begin_at=rk.card_deadline(time.time()))
                if new_did is None:
                    return False
            else:
                # 2c: Atomar neuen Draft ('launching') anlegen UND restart_handled 2 -> 1 setzen
                new_did = await db.create_restarted_draft(
                    draft_id, guild.id, old["season"], old["start_date"], new_slots,
                    qoda_a, qoda_b, initial_ranking=new_initial, ranking_id=old.get("ranking_id"),
                )
                if new_did is None:
                    return False
                self.launching.add(new_did)
        if hand_wait:
            await self.restart_wait_for_qoda(guild, old, ranking, new_did, hand_wait)
            return True

        if dropped:
            await self._admin(guild, t("draft_log_restart_pruned", tags=", ".join(f"[{x}]" for x in dropped)))
        if renamed:
            await self._admin(guild, t("draft_log_restart_renamed",
                                       pairs=", ".join(f"[{o}]→[{n}]" for o, n in renamed)))
        if partial:                                     # P3 [N]: gespeicherter Stand unvollständig - niemand raus
            await self._admin(guild, self.partial_text(old["season"], partial), ping=True)
        if restart_merge_new:                           # Review R16 H1 (Opus): Vorgabe „Z oben“ laut melden
            await self._admin(guild, t("draft_log_restart_merge_new", season=old["season"], pairs=", ".join(
                " + ".join(f"[{x[1]}]" for x in ev["sources"]) + f" → [{ev['target_tag']}]"
                for ev in restart_merge_new)), ping=True)
        if plan is not None and (plan.get("merged") or plan.get("merge_kept") or plan.get("merge_dropped")):
            await self._admin(guild, t("draft_log_restart_merges", season=old["season"],
                                       merged=", ".join(f"[{o}]→[{n}]" for o, n in plan.get("merged") or ()) or "–",
                                       kept=", ".join(f"[{y}] (→ [{x}])" for y, x in plan.get("merge_kept") or ())
                                       or "–",
                                       dropped=", ".join(f"[{x}]" for x in plan.get("merge_dropped") or ()) or "–"))
        if plan is not None and plan.get("hand_replaced"):
            await self._admin(guild, t("rank_log_hand_replaced", season=old["season"], a=plan["a"] or "–",
                                       b=plan["b"] or "–"))
        if conflicts:                                   # Review R16 M3 (Sonnet): Y7b - der Neustart hält (bis W9) nicht
            from bot401.cogs.rename import ApplyRenameButton
            view = discord.ui.View(timeout=None)
            for c in [c for c in conflicts if c.get("now_tag")][:20]:
                view.add_item(ApplyRenameButton(c["stfc_id"], t("btn_apply_rename_to", old=c["tag"], new=c["now_tag"])))
            await self._admin(guild, t("draft_log_restart_dup", season=old["season"], lines="\n".join(
                t("rank_dup_line", tag=c["tag"], sid=c["stfc_id"], now=c.get("now_tag") or "?", other=c["other_id"])
                for c in conflicts)), ping=True, view=view if view.children else None)
        try:                                            # die Rangliste des Rankings bleibt (gleiches Ranking)
            cleared = await self.reset_channels(guild, await db.get_config(guild.id),
                                                keep_territory=await self.ranking_post_of(old.get("ranking_id")))
            await self.kickoff(guild, new_did, cleared)
        except Exception as exc:  # noqa: BLE001
            await self.start_failed(guild, await db.get_draft(new_did), exc)
        finally:
            self.launching.discard(new_did)
        return True

    def restart_hand_missing(self, ranking: Optional[dict], plan: Optional[dict], initial: List[dict],
                             kept: Set[str]) -> List[str]:
        """W9: von Hand gesetzte Qoda-Allianzen, die beim Neustart fehlen - nur wenn genau eine fehlt (fehlen beide,
        gilt der Vorschlag nach 5.2 ohne Wartekarte, X3). -> fehlende Kürzel (leer = nicht warten)."""
        if not ranking or not ranking.get("qoda_hand") or plan is None or not plan.get("hand_replaced"):
            return []
        hand_ids = [x for x in (ranking.get("qoda_a_id"), ranking.get("qoda_b_id")) if x is not None]
        entries, _r, _v = self.frozen(ranking)
        tag_of = {e.get("stfc_id"): e["tag"] for e in entries if e.get("stfc_id") is not None}
        tag_of.update({i.get("stfc_id"): i["tag"] for i in initial or () if i.get("stfc_id") is not None})
        missing = [tag_of.get(x, str(x)) for x in hand_ids if tag_of.get(x) not in kept]
        return missing if len(hand_ids) == 2 and len(missing) == 1 else []

    async def restart_wait_for_qoda(self, guild: discord.Guild, old: dict, ranking: dict, new_did: int,
                                    missing: List[str]):
        """W9/F7/X3: Wartekarte „Change Qoda“ mit Frist, Erinnerungen nach 240/420 Min, öffentlicher Hinweis."""
        now = time.time()
        until = (await db.get_draft(new_did) or {}).get("begin_at") or rk.card_deadline(now)
        await db.update_ranking(ranking["id"], qoda_wait_until=until)
        fresh = await db.get_ranking(ranking["id"]) or ranking
        await self.post_qoda_card(guild, fresh, hint=t("rank_card_restart_hint", tags=", ".join(
            f"[{x}]" for x in missing), until=f"<t:{int(until)}:F>"))
        await db.create_reminder(guild.id, "qoda_card", "start", now, list(QODA_CARD_REMIND_STEPS), deadline=until,
                                 ref=str(ranking["id"]), draft_id=new_did)
        await self._admin(guild, t("draft_log_restart_waits_qoda", season=old["season"], tags=", ".join(
            f"[{x}]" for x in missing), until=f"<t:{int(until)}:F>"), ping=True)
        await self.say(guild, "draft_restart_pending_qoda", until=f"<t:{int(until)}:F>")

    async def restart_stfc(self, guild: discord.Guild, old: dict, now: Optional[float] = None
                           ) -> Tuple[Optional[dict], bool]:
        """Z42 [N]: vor dem Abgleich eines Senats-Neustarts stfc.pro prüfen. Antwortet es nicht, wartet der Neustart
        (alter Draft bleibt abgebrochen, restart_handled=2) und versucht es alle 30 Min erneut, höchstens 2 h lang;
        danach gleicht er mit dem gespeicherten stfc.pro-Stand ab (ohne Stand wie bisher ganz ohne Abgleich).
        -> (gespeicherter Stand oder None = live bzw. ohne Abgleich, True = jetzt noch warten)."""
        if await self.stfc_reachable():
            if old.get("restart_stfc_since"):
                await db.update_draft(old["id"], restart_stfc_next=None)
                await self._admin(guild, t("draft_log_restart_stfc_back", season=old["season"]))
            return None, False
        now = time.time() if now is None else now
        since = old.get("restart_stfc_since") or now
        until = since + RESTART_STFC_WAIT
        if now < until:
            await db.update_draft(old["id"], restart_stfc_since=since, restart_stfc_next=min(now + STFC_RETRY, until))
            if not old.get("restart_stfc_since"):
                await self._admin(guild, t("draft_log_restart_waits_stfc", season=old["season"],
                                           until=f"<t:{int(until)}:t>"))
            return None, True
        await db.update_draft(old["id"], restart_stfc_next=None)
        found, taken_at = await self.cached_server_page()
        if found:
            await self._admin(guild, t("draft_log_restart_cache", season=old["season"], when=f"<t:{int(taken_at)}:f>",
                                       age=int((now - taken_at) // 3600)), ping=True)
            return found, False
        await self._admin(guild, t("draft_log_restart_unchecked", season=old["season"]), ping=True)
        return None, False

    async def _edit_amend(self, guild: discord.Guild, amend: dict, slots: List[dict], state: str, note: str = ""):
        channel = _channel(guild, await db.get_config(guild.id), "territory")
        if channel is None or not amend["message_id"]:
            return
        view = None
        short, warnings = False, []
        if state == "pending":
            view = discord.ui.View(timeout=None)
            view.add_item(AmendButton("ok", amend["id"]))
            view.add_item(AmendButton("x", amend["id"]))
            short = await self.amend_shortfall(slots, json.loads(amend["new"]))
            warnings = await self.amend_warnings(guild, slots, json.loads(amend["new"]),
                                                 draft=await db.get_draft(amend["draft_id"]))
        try:
            await channel.get_partial_message(amend["message_id"]).edit(
                embed=self._amend_build(amend, slots, state, note, short=short, warnings=warnings)("en")[1], view=view)
        except discord.HTTPException as exc:
            log.warning("Änderungskarte %s nicht aktualisierbar: %s", amend["id"], exc)

    async def amend_agree(self, interaction: discord.Interaction, amend_id: int):
        guild, user = interaction.guild, interaction.user
        await interaction.response.defer(ephemeral=True, thinking=True)
        if self.map is None and await self.load_map() is None:
            await interaction.followup.send(tu(interaction, "draft_no_map"), ephemeral=True)
            return
        async with self.lock:
            amend = await db.get_amend(amend_id)
            draft = await db.get_draft(amend["draft_id"]) if amend else None
            if amend is None or amend["status"] != "pending" or draft is None or draft["status"] not in AMEND_STATUS:
                await interaction.followup.send(tu(interaction, "draft_amend_closed"), ephemeral=True)
                return
            affected = json.loads(amend["affected"])
            agreed = json.loads(amend["agreed"])
            mine = [tag for tag in affected if user.id in await self.contacts(guild, tag)]
            if not mine:
                await interaction.followup.send(tu(interaction, "draft_amend_not_yours"), ephemeral=True)
                return
            todo = [tag for tag in mine if tag not in agreed]
            already_full = set(agreed) >= set(affected)
            if not todo and not already_full:
                await interaction.followup.send(tu(interaction, "draft_amend_already", tag=mine[0]), ephemeral=True)
                return
            new_agreed = dict(agreed, **{tag: user.id for tag in todo})
            done = set(new_agreed) >= set(affected)
            if not done:
                await db.update_amend(amend_id, agreed=json.dumps(new_agreed))
                amend = await db.get_amend(amend_id)
                result = None
            else:
                result = await self._apply_amend(draft, amend, new_agreed)
        await interaction.followup.send(tu(interaction, "draft_amend_agreed", tag=", ".join(todo or mine)),
                                        ephemeral=True)
        slots = await db.draft_slots(amend["draft_id"])
        if not done:
            await self._edit_amend(guild, amend, slots, "pending")
            return
        if result:                                   # nicht mehr möglich: Fehlerliste
            await self._edit_amend(guild, await db.get_amend(amend_id), slots, "failed",
                                   t("draft_amend_invalid", errors="; ".join(result)))
            await self._admin(guild, t("draft_log_amend_failed", errors="; ".join(result)))
            return
        amend = await db.get_amend(amend_id)
        await self._edit_amend(guild, amend, slots, "applied")
        await self._admin(guild, t("draft_log_amend_applied", id=amend_id, changes="; ".join(json.loads(amend["diff"]))))
        await self.post(guild, self._amend_build(amend, slots, "applied"),
                        image=await self.image(slots, title=f"Season {draft['season']}"))
        await self.write_sheet(amend["draft_id"])

    async def _apply_amend(self, draft: dict, amend: dict, agreed: Optional[Dict[str, int]] = None) -> List[str]:
        """Unter self.lock: erneut prüfen (Stand kann sich geändert haben) und atomar übernehmen. -> Fehler ([] = übernommen)"""
        slots = await db.draft_slots(draft["id"])
        new = json.loads(amend["new"])
        entries = {s["tag"]: new.get(s["tag"], picks_of(s)) for s in slots}
        _changed, errors, _hints = amend_check(self.map, entries, slots, draft["season"],
                                               await self.draft_values(draft))
        final_agreed = agreed if agreed is not None else json.loads(amend["agreed"])
        if not errors and await db.shift_since(draft["id"], amend["created_at"]):
            # Paket 4.1 [A]: Rangfolge seit der Vorschau geändert (Wegfall) - Fehlbestand und Qoda erneut prüfen
            if await self.amend_shortfall(slots, new):
                errors.append(t("draft_amend_recheck_short"))
            if qoda_dropped(self.map, slots, new, draft=draft):
                errors.append(t("draft_amend_recheck_qoda"))
        if errors:
            await db.update_amend(amend["id"], only_if={"status": "pending"}, agreed=json.dumps(final_agreed),
                                  status="failed", closed_at=time.time())
            return errors
        slot_picks = {slot["rank"]: new[slot["tag"]] for slot in slots if slot["tag"] in new}
        if not await db.apply_amend(amend["id"], draft["id"], final_agreed, slot_picks):
            return [t("draft_amend_closed")]
        return []

    async def amend_cancel(self, interaction: discord.Interaction, amend_id: int):
        guild = interaction.guild
        if not is_admin(interaction.user, await db.get_config(guild.id)):
            await interaction.response.send_message(tu(interaction, "draft_amend_admins"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            amend = await db.get_amend(amend_id)
            if amend is None or not await db.update_amend(amend_id, only_if={"status": "pending"}, status="cancelled",
                                                          closed_at=time.time()):
                await interaction.followup.send(tu(interaction, "draft_amend_closed"), ephemeral=True)
                return
            fresh = await db.get_amend(amend_id)
            slots = await db.draft_slots(amend["draft_id"])
        await self._edit_amend(guild, fresh, slots, "cancelled",
                               t("draft_amend_cancelled", user=interaction.user.mention))
        await self._admin(guild, t("draft_log_amend_cancelled", id=amend_id, user=interaction.user.mention))
        await interaction.followup.send(tu(interaction, "draft_amend_cancel_done"), ephemeral=True)

    async def _admin(self, guild: discord.Guild, text: str, ping: bool = False,
                     view: Optional[discord.ui.View] = None):
        """Admin-Log; ping=True pingt zusätzlich die Admin-Rolle (laute Meldung). view: Knöpfe (z. B. U9)."""
        config = await db.get_config(guild.id)
        channel = admin_channel(guild, config)
        if channel is not None:
            role = _role(guild, config, "admin") if ping else None
            extra = {"view": view} if view is not None else {}
            try:
                await channel.send(content=role.mention if role is not None else None,
                                   embed=logs.embed(t("draft_log_title"), logs.ORANGE if ping else logs.BLUE, [],
                                                    description=_fit(text, 4096)),   # Review R16 L6: Embed-Grenze
                                   allowed_mentions=discord.AllowedMentions(roles=True) if role is not None
                                   else NONE_MENTIONS, **extra)
            except discord.HTTPException as exc:
                log.warning("Admin-Kanal nicht beschreibbar: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(DraftCog(bot))
