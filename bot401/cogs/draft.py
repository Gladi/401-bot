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
from typing import Dict, Iterable, List, Optional, Set, Tuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import access, db, locks, logs, sheets, stfc, suggest, territory as tt
from bot401.cogs.setup import _channel, admin_channel, forum_map
from bot401.cogs.verify import is_admin
from bot401.texts import lang_of, t, tl, tu
from bot401.util import SafeView, guarded, loop_safe

log = logging.getLogger("bot401.draft")

NONE_MENTIONS = discord.AllowedMentions.none()
AMEND_STATUS = ("qoda", "running", "paused")      # /draft amend nur während der Wahl (danach /draft correct)
DISCUSSION = (("territory_discuss_en", "en"), ("territory_discuss_de", "de"))   # Diskussionskanäle und ihre Sprache
NO_T1 = "no_t1"         # Slot-Status: automatisch übersprungen, weil kein freies T1 mehr da war
QODA_CARDS = ("qoda_rules_msg", "qoda_history_msg")      # Config-Schlüssel der Karten im Qoda-Kanal, in Reihenfolge
HOUR = 3600
MAX_MESSAGE = 2000      # Discord: längste Nachricht


def _fit(text: str, limit: int = MAX_MESSAGE) -> str:
    """Auf Discords Grenze kürzen (sonst lehnt Discord die ganze Antwort ab)."""
    return text if len(text) <= limit else text[:limit - 1] + "…"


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


def picks_of(slot: dict) -> List[str]:
    return json.loads(slot["picks"] or "[]")


def taken_by(slots: List[dict], except_rank: Optional[int] = None) -> set:
    return {tid for s in slots if s["status"] == "done" and s["rank"] != except_rank for tid in picks_of(s)}


def holders(draft: dict) -> List[str]:
    """Qoda-Allianzen, die zuerst wählen (nicht gepasst, Frist nicht verpasst)."""
    return [tag for tag, choice in ((draft["qoda_a"], draft["a_choice"]), (draft["qoda_b"], draft["b_choice"]))
            if tag and choice == "keep"]


def qoda_role(draft: dict, tag: str) -> Optional[str]:
    """Regel 3.5 gilt nur, wenn beide behalten; passt eine, wählt die andere ohne Vorgaben zuerst (3.4.4)."""
    if len(holders(draft)) == 2:
        return "A" if tag == draft["qoda_a"] else "B" if tag == draft["qoda_b"] else None
    return None


def next_slot(draft: dict, slots: List[dict]) -> Optional[dict]:
    waiting = [s for s in slots if s["status"] == "waiting"]
    for tag in holders(draft):
        hit = next((s for s in waiting if s["tag"] == tag), None)
        if hit:
            return hit
    return waiting[0] if waiting else None


def qoda_rows(history: List[Tuple[str, str, str, List[str]]], draft: Optional[dict] = None):
    """Blatt Qoda History plus die laufende Entscheidung, sobald A und B geantwortet haben (bis sie im Sheet steht)."""
    rows = list(history)
    if draft and (draft["qoda_a"] or draft["qoda_b"]) and draft["status"] != "cancelled" \
            and "pending" not in (draft["a_choice"], draft["b_choice"]) \
            and draft["season"] not in {season for season, *_ in rows}:
        passed = [tag for tag, c in ((draft["qoda_a"], draft["a_choice"]), (draft["qoda_b"], draft["b_choice"]))
                  if tag and c != "keep"]
        rows.append((draft["season"], draft["qoda_a"] or "", draft["qoda_b"] or "", passed))
    return rows


def qoda_history_lines(history: List[Tuple[str, str, str, List[str]]], draft: Optional[dict] = None) -> List[str]:
    """Qoda-Entscheidungen je Saison als Zeilen der Karte "Qoda history"."""
    def side(tag: str, passed: List[str]) -> str:
        if not tag:
            return "–"
        return t("qoda_history_passed", tag=f"[{tag}]") if tag in passed else f"**[{tag}]**"
    return [t("qoda_history_line", season=season, a=side(a, passed), b=side(b, passed))
            for season, a, b, passed in qoda_rows(history, draft)]


def correction(m: tt.TerritoryMap, entries: Dict[str, List[str]], slots: List[dict],
               season: str) -> Tuple[Dict[str, List[str]], List[str], List[str]]:
    """Korrigierte Karte (territory.lol-Link) nach Abschluss -> (neue Gebiete je Kürzel, Fehler, Hinweise).
    Meist geben Allianzen etwas ab, damit die letzten Ränge noch Gebiete bekommen. Die Gebietsregeln gelten weiter
    (Fehler): fremde/fehlende Allianzen, doppelte Gebiete, Tola, je geänderter Allianz T1 + zusammenhängend +
    höchstens die Zahl ihres Rangs, Qoda-Vorgaben 3.5. Weniger Gebiete sind erlaubt. Hinweis: freie Gebiete ab T2,
    die danach niemand mehr nehmen kann."""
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
        limit = tt.count_for_rank(slot["rank"])
        if len(tids) > limit:
            errors.append(t("draft_correct_count", tag=slot["tag"], n=len(tids), rank=slot["rank"], count=limit))
        others = set(seen) - set(tids)
        problems = m.validate(tids, len(tids), others, slot["qoda"], qoda_a, strict=False)[0]
        errors += [f"[{slot['tag']}] {e}" for e in problems]
    stranded = m.isolated(set(seen))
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


def reach_of(slots: List[dict]) -> int:
    """Regel 4.2 schützt nur Gebiete, die noch jemand nehmen kann: höchste Gebietszahl, die noch gewählt wird."""
    return max((s["count"] for s in slots if s["status"] in ("active", "waiting")), default=0)


def upcoming(draft: dict, slots: List[dict], rank: int) -> List[int]:
    """Gebietszahlen der Ränge, die nach diesem Zug noch wählen - in der Reihenfolge des Bots (Qoda zuerst)."""
    rest = [dict(s, status="done" if s["rank"] == rank else s["status"]) for s in slots]
    out = []
    while True:
        nxt = next_slot(draft, rest)
        if nxt is None:
            return out
        out.append(tt.count_for_rank(nxt["rank"]))
        nxt["status"] = "done"


SEASON_HOUR, DRAFT_HOUR = 20, 12   # feste Uhrzeiten in UTC (Nutzer 2026-12-12): Saisonbeginn 20:00, Wahlbeginn 12:00


def parse_day(text: str) -> dt.date:
    """Datum ohne Uhrzeit: "2026-12-24" oder "24.12.2026"."""
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(text)


RANKING_HOUR = 13                  # stfc.pro hat seinen Tagesstand gegen 12:20 UTC (2026-12-14) - danach ziehen
RANKING_RETRY = 1800               # stfc.pro nicht erreichbar: nach 30 Minuten erneut


def parse_when(text: str, now: Optional[dt.datetime] = None) -> dt.datetime:
    """Zeitpunkt für /draft ranking schedule: "2027-01-07 13:00", "07.01.2027 13:00" oder nur das Datum
    (dann RANKING_HOUR), immer UTC. ValueError("date") bei falschem Format, ("past") wenn er vorbei ist."""
    now = now or dt.datetime.now(dt.timezone.utc)
    parts = text.strip().split()
    try:
        day = parse_day(parts[0]) if parts else None
        if day is None or len(parts) > 2:
            raise ValueError
        hour, minute = (map(int, parts[1].split(":")) if len(parts) == 2 else (RANKING_HOUR, 0))
        when = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.timezone.utc)
    except ValueError:
        raise ValueError("date") from None
    if when <= now:
        raise ValueError("past")
    return when


def ranking_top(rows: List[List[str]]) -> str:
    return "\n".join(f"{r[0]}. [{r[2]}] - {r[1]}" for r in rows[:20]) or "–"


def at_hour(day: dt.date, hour: int) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, hour, tzinfo=dt.timezone.utc)


def start_plan(season_start: str, draft_start: str, lead_days: int, now: Optional[dt.datetime] = None) -> dict:
    """/draft start: Saisonbeginn (20:00 UTC) und optional geplanter Wahlbeginn (12:00 UTC).
    Regel 1.3.4: die Wahl beginnt lead_days Tage vor der Saison - ein früherer Start ("early") braucht "Start anyway".
    -> {"when": JJJJMMTTHHMM (territory.lol-Link), "begin_at": Zeitstempel oder None, "rule_day": Zeitstempel, "early"}
    ValueError("date") bei falschem Format, ("past") wenn draft_start vorbei ist, ("late") wenn draft_start nicht vor dem Tag des Saisonbeginns liegt."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        season_day = parse_day(season_start)
        draft_day = parse_day(draft_start) if draft_start.strip() else None
    except ValueError:
        raise ValueError("date") from None
    season_at = at_hour(season_day, SEASON_HOUR)
    begin = at_hour(draft_day, DRAFT_HOUR) if draft_day else None
    if begin and begin <= now:
        raise ValueError("past")
    if draft_day and draft_day >= season_day:
        raise ValueError("late")
    rule_day = season_day - dt.timedelta(days=lead_days)
    return {"when": season_at.strftime("%Y%m%d%H%M"), "season_at": season_at.timestamp(),
            "begin_at": begin.timestamp() if begin else None,
            "rule_day": at_hour(rule_day, DRAFT_HOUR).timestamp(), "early": (draft_day or now.date()) < rule_day}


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
                 isolates: List[str] = (), short: bool = False):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.draft_id, self.rank, self.picks = cog, user_id, draft_id, rank, picks
        self.isolates, self.short, self.asked = list(isolates), short, 0
        if self.isolates or short:             # isoliert ein T1 / nicht alle bekommen ihre Anzahl: bewusst bestätigen
            self.confirm.label, self.confirm.style = "Confirm anyway", discord.ButtonStyle.danger

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Confirm", emoji="✅", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.short and self.asked < 2:      # To-do 34: "Bist du sicher?" - ja - "Wirklich?" - ja
            self.asked += 1
            button.label = "Yes, I'm sure" if self.asked == 1 else "Yes, really"
            await interaction.response.edit_message(
                content=tu(interaction, "draft_short_sure" if self.asked == 1 else "draft_short_really"), view=self)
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
    Liegt der Start vor dem Termin aus Regel 1.3.4, heißt der Knopf "Start anyway" (rot)."""

    def __init__(self, cog: "DraftCog", user_id: int, plan: dict):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.plan = cog, user_id, plan
        if plan["early"]:
            self.go.label, self.go.style = "Start anyway", discord.ButtonStyle.danger

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Start", emoji="🗺️", style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.begin(interaction, self.plan)

    @discord.ui.button(label="Change Qoda", emoji="👑", style=discord.ButtonStyle.secondary)
    async def qoda(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(QodaModal(self))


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
        a, b = (x.value.strip("[] ").upper() or None for x in (self.a, self.b))
        tags = [tag for _rank, tag, _count in self.view.plan["slots"]]
        bad = [x for x in (a, b) if x and x not in tags]
        if bad or (a and a == b):
            await interaction.response.send_message(
                t("draft_qoda_bad", tag=bad[0]) if bad else t("draft_qoda_same"), ephemeral=True)
            return
        self.view.plan.update(a=a, b=b)
        await interaction.response.edit_message(content=self.view.cog.preview_text(self.view.plan), view=self.view)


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


class AmendView(SafeView):
    """Vorschau für /draft amend - erst nach "Post for agreement" kommt die Änderung in den Draft-Kanal."""

    def __init__(self, cog: "DraftCog", user_id: int, draft_id: int, new: Dict[str, List[str]],
                 isolates: List[str] = ()):
        super().__init__(timeout=900)
        self.cog, self.user_id, self.draft_id, self.new = cog, user_id, draft_id, new
        self.isolates = list(isolates)
        if self.isolates:                      # schließt ein T1 ein: bewusst bestätigen (Nutzer 2026-12-21)
            self.go.label, self.go.style = "Post anyway", discord.ButtonStyle.danger

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await still_admin(interaction, self.user_id)

    @discord.ui.button(label="Post for agreement", emoji="✏️", style=discord.ButtonStyle.primary)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.post_amend(interaction, self.draft_id, self.new, self.isolates)


def amend_check(m: tt.TerritoryMap, entries: Dict[str, List[str]], slots: List[dict],
                season: str) -> Tuple[Dict[str, List[str]], List[str], List[str]]:
    """Wie correction(), aber während der Wahl: nur bestätigte Wahlen dürfen sich ändern; wer noch nicht gewählt
    hat, bekommt über eine Änderung keine Gebiete. Eine Allianz darf alles abgeben (0 Gebiete) - das ist nur eine
    Warnung, siehe DraftCog.amend_warnings (Nutzer 2026-12-21). -> (neue Gebiete der geänderten Allianzen, Fehler,
    Hinweise)"""
    new, errors, hints = correction(m, entries, slots, season)
    for slot in slots:
        if slot["status"] != "done" and set(new.get(slot["tag"], [])) != set(picks_of(slot)):
            errors.append(t("draft_amend_not_picked", tag=slot["tag"]))
    changed = {s["tag"]: new.get(s["tag"], []) for s in slots if set(new.get(s["tag"], [])) != set(picks_of(s))}
    return changed, errors, hints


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
class DraftCog(commands.GroupCog, group_name="draft", group_description="Territory selection (admins)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.map: Optional[tt.TerritoryMap] = tt.load_cache()
        self.lock = asyncio.Lock()
        self.start_lock = asyncio.Lock()              # /draft start: Prüfen und Anlegen ohne zweiten Start dazwischen
        self.search = asyncio.Semaphore(2)            # Vorschläge rechnen höchstens zwei gleichzeitig
        self._fill_before: dict = {}                  # can_fill vor dem aktuellen Zug (To-do 34)
        self.launching: set = set()                   # Drafts, deren Start gerade in diesem Prozess läuft
        super().__init__()

    async def cog_load(self):
        self.bot.add_dynamic_items(SubmitButton, SuggestButton, QodaButton, AmendButton)
        self.deadlines.start()
        if self.map is None:
            self.map = tt.load_cache()
            if self.map is not None:
                asyncio.create_task(self._layouts(self.map))

    async def cog_unload(self):
        self.deadlines.cancel()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return False
        return True

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    def hours(self) -> int:
        return (self.sheet.settings if self.sheet else {}).get("draft_hours", 16)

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
        return {tid: (s["tag"], s["rank"] - 1) for s in slots if s["status"] == "done" for tid in picks_of(s)}

    def link(self, draft: dict, slots: List[dict], extra: Optional[Tuple[str, int, List[str]]] = None) -> str:
        entries = [(s["tag"], s["rank"] - 1, picks_of(s) if s["status"] == "done" else []) for s in slots]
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
        extra |= {"file": image} if image is not None else {}
        msg = await channel.send(content or None, embed=embed, **extra,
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
                if embed is not None:
                    first = (embed.description or "").strip().splitlines()[:1]
                    text = "\n".join([f"**{embed.title}**"] + first) if embed.title else "\n".join(first)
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
            return [], [], []
        present = lambda ids: [u for u in dict.fromkeys(ids) if guild.get_member(u)]       # noqa: E731
        territory = [g["user_id"] for g in await db.active_grants(guild.id, tag=tag, role="territory")]
        leads = []
        for uid in (alliance.admiral_id, alliance.deputy_id):
            ok = uid and access.leads(alliance, uid, await db.get_member(guild.id, uid))
            leads.append([uid] if ok else [])
        return present(territory), present(leads[0]), present(leads[1])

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

    # ---------- /draft ranking ----------
    @app_commands.command(name="ranking", description="Write a ranking proposal from stfc.pro into the sheet")
    @app_commands.describe(schedule="Later instead of now: date and time in UTC, e.g. 2027-01-07 13:00 "
                                    "(date only = 13:00 UTC) - or 'cancel'")
    async def ranking(self, interaction: discord.Interaction, schedule: str = ""):
        await interaction.response.defer(ephemeral=True, thinking=True)
        gid = interaction.guild_id
        if schedule.strip():
            await self._schedule_ranking(interaction, schedule)
            return
        if busy := await db.current_draft(gid):
            await interaction.followup.send(self.busy_text(busy), ephemeral=True)
            return
        rows = await self.write_ranking(interaction.guild)
        if rows is None:
            await interaction.followup.send(t("draft_stfc_down"), ephemeral=True)
            return
        await interaction.followup.send(t("draft_ranking_done", n=len(rows), top=ranking_top(rows)), ephemeral=True)

    async def _schedule_ranking(self, interaction: discord.Interaction, text: str):
        gid, config = interaction.guild_id, await db.get_config(interaction.guild_id)
        old = config.get("ranking_at")
        if text.strip().casefold() in ("cancel", "none", "off", "stop"):
            await db.set_config(gid, {"ranking_at": None, "ranking_by": None})
            await interaction.followup.send(t("draft_ranking_unscheduled") if old else t("draft_ranking_none"),
                                            ephemeral=True)
            if old:
                await self._admin(interaction.guild, t("draft_log_ranking_unscheduled", when=f"<t:{int(float(old))}:F>",
                                                       user=interaction.user.mention))
            return
        try:
            when = parse_when(text)
        except ValueError as exc:
            await interaction.followup.send(t("draft_ranking_past" if str(exc) == "past" else "draft_ranking_bad_date"),
                                            ephemeral=True)
            return
        stamp = int(when.timestamp())
        await db.set_config(gid, {"ranking_at": str(stamp), "ranking_by": str(interaction.user.id)})
        reply = t("draft_ranking_scheduled", when=f"<t:{stamp}:F>", rel=f"<t:{stamp}:R>")
        if old:
            reply += "\n" + t("draft_ranking_replaced", when=f"<t:{int(float(old))}:F>")
        await interaction.followup.send(reply, ephemeral=True)
        await self._admin(interaction.guild, t("draft_log_ranking_scheduled", when=f"<t:{stamp}:F>",
                                               user=interaction.user.mention))

    async def write_ranking(self, guild: discord.Guild) -> Optional[List[List[str]]]:
        """Rangliste nach Stärke auf stfc.pro (nur Allianzen mit RoE-Forum) ins Blatt Territory Draft. None: stfc.pro
        nicht erreichbar."""
        alliances = await self.bot.get_cog("RenameCog").pro.alliances()
        if alliances is None:
            return None
        eligible = set(forum_map(guild, await db.get_config(guild.id)))
        rows = []
        for info in sorted(alliances.values(), key=lambda a: -a.power):
            if info.tag in eligible:
                rank = len(rows) + 1
                rows.append([str(rank), str(tt.count_for_rank(rank) or "–"), info.tag, "", ""])
        await self.sheet.client.replace(sheets.TERRITORY, rows)
        return rows

    async def scheduled_ranking(self, guild: discord.Guild, now: Optional[float] = None):
        """Geplante Rangliste fällig? Dann schreiben und im Admin-Kanal zeigen. Läuft gerade eine Wahl, wird nichts
        überschrieben (Plan fällt weg, Hinweis); stfc.pro nicht erreichbar: in 30 Minuten erneut."""
        config = await db.get_config(guild.id)
        at = config.get("ranking_at")
        now = now or time.time()
        if not at or float(at) > now:
            return
        if await db.current_draft(guild.id):
            await db.set_config(guild.id, {"ranking_at": None, "ranking_by": None})
            await self._admin(guild, t("draft_log_ranking_busy"))
            return
        rows = await self.write_ranking(guild)
        if rows is None:
            await db.set_config(guild.id, {"ranking_at": str(int(now + RANKING_RETRY))})
            await self._admin(guild, t("draft_log_ranking_retry", when=f"<t:{int(now + RANKING_RETRY)}:t>"))
            return
        await db.set_config(guild.id, {"ranking_at": None, "ranking_by": None})
        by = config.get("ranking_by")
        await self._admin(guild, t("draft_log_ranking_done", n=len(rows), top=ranking_top(rows),
                                   user=f"<@{by}>" if by else "–"))

    # ---------- /draft start ----------
    @app_commands.command(name="start", description="Start the territory selection from the sheet ranking")
    @app_commands.describe(season="Season name, e.g. 14",
                           season_start="Season start date, e.g. 2026-12-24 (20:00 UTC)",
                           draft_start="Optional: start the selection later, e.g. 2026-12-14 (12:00 UTC)")
    async def start(self, interaction: discord.Interaction, season: str, season_start: str, draft_start: str = ""):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if busy := await db.current_draft(interaction.guild_id):
            await interaction.followup.send(self.busy_text(busy), ephemeral=True)
            return
        try:
            timing = start_plan(season_start, draft_start, self.lead_days())
        except ValueError as exc:
            key = {"past": "draft_start_past", "late": "draft_start_late"}.get(str(exc), "draft_bad_date")
            await interaction.followup.send(t(key), ephemeral=True)
            return
        try:
            ranking, errors = sheets.parse_ranking(await self.sheet.client.values(sheets.TERRITORY))
            history = sheets.parse_qoda_history(await self.sheet.client.values(sheets.QODA))
        except ValueError:
            await interaction.followup.send(t("draft_sheet_header"), ephemeral=True)
            return
        if errors or not ranking:
            await interaction.followup.send(_fit_errors("draft_sheet_errors", errors), ephemeral=True)
            return
        if await self.load_map(refresh=True) is None:
            await interaction.followup.send(t("draft_no_map"), ephemeral=True)
            return
        tags = [tag for _rank, tag in ranking]
        a, b = sheets.qoda_proposal(history, tags)
        slots = [(rank, tag, tt.count_for_rank(rank)) for rank, tag in ranking if tt.count_for_rank(rank)]
        picks = {tag for _rank, tag, _count in slots}
        plan = dict(timing, season=season, slots=slots, a=a if a in picks else None, b=b if b in picks else None)
        await interaction.followup.send(self.preview_text(plan), view=StartView(self, interaction.user.id, plan),
                                        ephemeral=True)

    def remind_hours(self) -> int:
        return (self.sheet.settings if self.sheet else {}).get("draft_remind_hours", 8)

    def remind_at(self) -> Optional[float]:
        """Erinnerung nach remind_hours - nur, wenn sie vor dem Ende des Zugs liegt."""
        return time.time() + self.remind_hours() * HOUR if self.remind_hours() < self.hours() else None

    def lead_days(self) -> int:
        return (self.sheet.settings if self.sheet else {}).get("draft_lead_days", 10)

    def preview_text(self, plan: dict) -> str:
        lines = "\n".join(f"{r}. [{tag}] - {c}" for r, tag, c in plan["slots"])
        go = t("draft_preview_later", when=f"<t:{int(plan['begin_at'])}:F>") if plan["begin_at"] \
            else t("draft_preview_now")
        early = t("draft_preview_early", days=self.lead_days(), day=f"<t:{int(plan['rule_day'])}:D>") \
            if plan["early"] else ""
        text = t("draft_preview", season=plan["season"], start=f"<t:{int(plan['season_at'])}:F>",
                 map=self.map.season if self.map else "?", lines=lines, a=plan["a"] or "–", b=plan["b"] or "–",
                 hours=self.hours(), go=go, early=early)
        return text[:1990]

    @staticmethod
    def busy_text(draft: dict) -> str:
        if draft["status"] == "scheduled":
            return t("draft_is_scheduled", season=draft["season"], when=f"<t:{int(draft['begin_at'])}:F>")
        return t("draft_running")

    async def begin(self, interaction: discord.Interaction, plan: dict):
        """Nach "Start": sofort loslegen oder für draft_start vormerken (der Minutentakt startet sie dann)."""
        guild, user = interaction.guild, interaction.user.mention
        async with self.start_lock:
            if busy := await db.current_draft(guild.id):
                await interaction.followup.send(self.busy_text(busy), ephemeral=True)
                return
            if plan["begin_at"]:
                did = await db.create_draft(guild.id, plan["season"], plan["when"], plan["slots"], plan["a"], plan["b"],
                                            begin_at=plan["begin_at"])
            else:
                cleared = await self.reset_channels(guild, await db.get_config(guild.id))
                did = await db.create_draft(guild.id, plan["season"], plan["when"], plan["slots"], plan["a"], plan["b"],
                                            launching=True)
                self.launching.add(did)
        if plan["begin_at"]:
            when = f"<t:{int(plan['begin_at'])}:F>"
            if plan["early"]:
                await self._admin(guild, t("draft_log_early", season=plan["season"], user=user,
                                           day=f"<t:{int(plan['rule_day'])}:D>"))
            await self._admin(guild, t("draft_log_scheduled", season=plan["season"], user=user, when=when))
            await interaction.followup.send(t("draft_scheduled", when=when), ephemeral=True)
            return
        try:
            if plan["early"]:
                await self._admin(guild, t("draft_log_early", season=plan["season"], user=user,
                                           day=f"<t:{int(plan['rule_day'])}:D>"))
            await self._admin(guild, t("draft_log_started", season=plan["season"], user=user))
            await self.kickoff(guild, did, cleared)
        except Exception as exc:  # noqa: BLE001
            await self.start_failed(guild, await db.get_draft(did), exc)
            await interaction.followup.send(t("draft_failed"), ephemeral=True)
            return
        finally:
            self.launching.discard(did)
        await interaction.followup.send(t("draft_started"), ephemeral=True)

    async def launch(self, guild: discord.Guild, draft: dict):
        """Geplante Wahl ist fällig: Status "launching" (nur einmal), Kanäle prüfen/leeren, dann wie ein sofortiger
        Start. Bricht der Prozess mittendrin ab, macht recover_after_restart daraus "failed" (laute Admin-Meldung)."""
        async with self.start_lock:
            if not await db.update_draft(draft["id"], only_if={"status": "scheduled"}, status="launching"):
                return
            self.launching.add(draft["id"])
        try:
            try:
                await self.load_map(refresh=True)
                cleared = await self.reset_channels(guild, await db.get_config(guild.id))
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

    async def start_failed(self, guild: discord.Guild, draft: dict, exc: Exception):
        """Start auf halbem Weg gescheitert: eigener Status "failed" (kein Weiterlaufen, /draft resume lehnt ab),
        Fristen und Erinnerungen aus, laute Meldung an die Admins. Weiter nur mit /draft cancel + /draft start."""
        log.error("Gebietswahl Saison %s: Start gescheitert", draft["season"], exc_info=exc)
        await db.update_draft(draft["id"], status="failed", qoda_remind_at=None)
        for s in await db.draft_slots(draft["id"]):
            if s["deadline"] or s["remind_at"]:
                await db.update_slot(draft["id"], s["rank"], deadline=None, remind_at=None)
        await self._admin(guild, t("draft_log_start_failed", season=draft["season"],
                                   reason=f"{type(exc).__name__}: {exc}"[:300]))

    async def kickoff(self, guild: discord.Guild, did: int, cleared: List[str]):
        config = await db.get_config(guild.id)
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

    async def reset_channels(self, guild: discord.Guild, config) -> List[str]:
        """Neue Saison: Draft-Kanal ganz leer, im Qoda-Kanal bleiben nur die beiden Karten. Die Diskussionskanäle
        bleiben unberührt (dort schreiben die Mitglieder)."""
        out = []
        cards = tuple(int(config.get(key) or 0) for key in QODA_CARDS)
        for key, keep in (("territory", ()), ("qoda", cards)):
            channel = _channel(guild, config, key)
            n = await self.clear_channel(channel, keep)
            if n is not None:
                out.append(f"{channel.mention} ({n})")
        return out

    async def refresh_qoda_history(self, guild: discord.Guild, draft: Optional[dict] = None):
        """Zwei Karten oben im Qoda-Kanal (Regel 3.3): Auslegung der Rotation mit aktuellem Stand und die Historie.
        Sie werden bearbeitet statt neu gepostet; fehlt eine, kommen beide neu (Reihenfolge bleibt)."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "qoda")
        if channel is None or not (self.sheet and self.sheet.client):
            return
        try:
            history = sheets.parse_qoda_history(await self.sheet.client.values(sheets.QODA))
        except Exception as exc:  # noqa: BLE001 - lieber alte Karten stehen lassen als leere posten
            log.warning("Qoda History nicht lesbar: %s", exc)
            return
        cards = [await self._qoda_rules_card(guild, history, draft), self._qoda_history_card(history, draft)]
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

    async def _qoda_rules_card(self, guild: discord.Guild, history, draft: Optional[dict]) -> discord.Embed:
        embed = discord.Embed(title=t("qoda_rules_title"), description=t("qoda_rules_text"),
                              color=discord.Color.dark_gold())
        base = draft or await db.latest_draft(guild.id)
        if base:
            ranking = [s["tag"] for s in sorted(await db.draft_slots(base["id"]), key=lambda s: s["rank"])]
            done, held, start = sheets.qoda_rotation(qoda_rows(history, draft), ranking)
            tags = lambda xs: " · ".join(f"[{x}]" for x in xs) or "–"        # noqa: E731
            embed.add_field(name=t("qoda_rules_state"), inline=False, value=t(
                "qoda_rules_state_text", season=base["season"], top6=tags(ranking[:6]),
                start=f"Season {start}" if start else "–", done=tags(done), held=tags(sorted(held))))
        return embed

    @staticmethod
    def _qoda_history_card(history, draft: Optional[dict]) -> discord.Embed:
        lines = qoda_history_lines(history, draft)
        text = "\n".join(lines[-40:]) or t("qoda_history_empty")
        embed = discord.Embed(title=t("qoda_history_title"), description=text[:4000], color=discord.Color.gold())
        embed.set_footer(text=t("qoda_history_footer"))
        return embed

    async def post_ranking(self, guild: discord.Guild, config, draft: dict):
        """Zum Start: Rangliste mit Gebietszahlen, Qoda A/B und Ablauf - wie bisher von Hand gepostet."""
        slots = await db.draft_slots(draft["id"])

        def build(lang):
            groups = []
            for low, high, count in tt.RANK_COUNTS:
                tags = [f"{s['rank']}. **[{s['tag']}]**" for s in slots if low <= s["rank"] <= high]
                if tags:
                    groups.append(tl(lang, "draft_ranking_group", low=low, high=high, count=count,
                                     tags=" · ".join(tags)))
            embed = discord.Embed(title=tl(lang, "draft_ranking_title", season=draft["season"]),
                                  color=discord.Color.blurple(), description="\n".join(groups))
            if draft["qoda_a"] or draft["qoda_b"]:
                embed.add_field(name="👑 Qoda", value=tl(lang, "draft_ranking_qoda", a=draft["qoda_a"] or "–",
                                                          b=draft["qoda_b"] or "–"), inline=False)
            embed.add_field(name=tl(lang, "draft_ranking_how_title"),
                            value=tl(lang, "draft_ranking_how", hours=self.hours(), remind=self.remind_hours()),
                            inline=False)
            embed.set_footer(text=tl(lang, "draft_footer", season=draft["season"]))
            embed.set_image(url="attachment://map.png")
            return None, embed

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
        msg = await channel.send(text, view=view,
                                 allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
        await db.update_draft(draft["id"], qoda_message_id=msg.id,
                              qoda_remind_at=time.time() + self.remind_hours() * HOUR)

    async def qoda_answer(self, interaction: discord.Interaction, draft_id: int, side: str, act: str):
        draft = await db.get_draft(draft_id)
        tag = draft and draft[f"qoda_{side}"]
        if not draft or draft["status"] != "qoda" or draft[f"{side}_choice"] != "pending":
            await interaction.response.send_message(tu(interaction, "draft_qoda_done"), ephemeral=True)
            return
        if not await self.may_act(interaction.user, tag):
            await interaction.response.send_message(tu(interaction, "draft_not_yours", tag=tag), ephemeral=True)
            return
        await interaction.response.defer()
        started = False
        async with self.lock:
            if not await db.update_draft(draft_id, only_if={"status": "qoda", f"{side}_choice": "pending"},
                                         **{f"{side}_choice": act}):
                await interaction.followup.send(tu(interaction, "draft_qoda_done"), ephemeral=True)
                return
            draft = await db.get_draft(draft_id)
            if "pending" not in (draft["a_choice"], draft["b_choice"]) and \
                    await db.update_draft(draft_id, only_if={"status": "qoda"}, status="running"):
                started = True
        await interaction.channel.send(t("draft_qoda_answer_keep" if act == "keep" else "draft_qoda_answer_pass",
                                         tag=tag, user=interaction.user.mention), allowed_mentions=NONE_MENTIONS)
        if started:
            try:
                await interaction.message.edit(view=None)
            except discord.HTTPException:
                pass
            await self.refresh_qoda_history(interaction.guild, await db.get_draft(draft_id))
            await self.next_turn(interaction.guild, draft_id)

    # ---------- Zug ----------
    async def next_turn(self, guild: discord.Guild, draft_id: int):
        """Nächsten Zug öffnen. Statuswechsel laufen unter self.lock + only_if - so öffnen Neustart, pause/undo und
        parallele Aktionen nie denselben Zug zweimal. Schleife statt Rekursion bei NO_T1."""
        while True:
            async with self.lock:
                draft = await db.get_draft(draft_id)
                if not draft or draft["status"] != "running":
                    return
                slots = await db.draft_slots(draft_id)
                if any(s["status"] == "active" for s in slots):
                    return
                slot = next_slot(draft, slots)
                if slot is None:
                    action = ("finish", None)
                else:
                    role = qoda_role(draft, slot["tag"])
                    rank_count = tt.count_for_rank(slot["rank"])
                    possible = self.map.max_possible(rank_count, taken_by(slots), reach=reach_of(slots))
                    unavoidable = not possible
                    if unavoidable:
                        possible = self.map.max_possible(rank_count, taken_by(slots), strict=False)
                    if not possible:
                        if not await db.update_slot(draft_id, slot["rank"], only_if={"status": "waiting"},
                                                    status=NO_T1, deadline=None, qoda=role):
                            return
                        action = ("no_t1", slot)
                    elif not any(s["status"] == "waiting" and s["rank"] != slot["rank"] for s in slots):
                        action = ("maybe_auto", (draft, slots, slot, role, rank_count, possible, unavoidable))
                    else:
                        deadline = time.time() + self.hours() * HOUR
                        if not await db.update_slot(draft_id, slot["rank"], only_if={"status": "waiting"},
                                                    status="active", deadline=deadline, qoda=role,
                                                    count=possible, remind_at=self.remind_at()):
                            return
                        action = ("turn", (draft, slot["rank"], await db.draft_slots(draft_id),
                                           possible < rank_count, unavoidable and bool(possible)))
            kind, payload = action
            if kind == "finish":
                await self.finish(guild, draft_id)
                return
            if kind == "no_t1":
                await self.say(guild, "draft_no_pick", tag=payload["tag"], rank=payload["rank"])
                await self._admin(guild, t("draft_log_no_pick", tag=payload["tag"], rank=payload["rank"]))
                await self.write_sheet(draft_id)
                continue
            if kind == "maybe_auto":
                draft, slots, slot, role, rank_count, possible, unavoidable = payload
                if await self.auto_assign(guild, draft, slots, slot, role, possible, strict=not unavoidable):
                    continue
                async with self.lock:
                    fresh_draft = await db.get_draft(draft_id)
                    fresh_slots = await db.draft_slots(draft_id)
                    if not fresh_draft or fresh_draft["status"] != "running" or \
                            any(s["status"] == "active" for s in fresh_slots):
                        return
                    deadline = time.time() + self.hours() * HOUR
                    if not await db.update_slot(draft_id, slot["rank"], only_if={"status": "waiting"},
                                                status="active", deadline=deadline, qoda=role,
                                                count=possible, remind_at=self.remind_at()):
                        return
                    fresh_slots = await db.draft_slots(draft_id)
                await self.post_turn(guild, fresh_draft, next(s for s in fresh_slots if s["rank"] == slot["rank"]),
                                     fresh_slots, reduced=possible < rank_count,
                                     note=("draft_turn_unavoidable", {}) if unavoidable and possible else None)
                await self.write_sheet(draft_id)
                return
            draft, rank, fresh_slots, reduced, is_unavoidable = payload
            await self.post_turn(guild, draft, next(s for s in fresh_slots if s["rank"] == rank), fresh_slots,
                                 reduced=reduced,
                                 note=("draft_turn_unavoidable", {}) if is_unavoidable else None)
            await self.write_sheet(draft_id)
            return

    async def auto_assign(self, guild: discord.Guild, draft: dict, slots: List[dict], slot: dict, role: Optional[str],
                          count: int, strict: bool) -> bool:
        """Letzte Allianz mit genau einer gültigen Auswahl: ohne Zug, Ping und Frist direkt zuteilen (To-do 38,
        Nutzer 2026-12-19: nur der letzte Rang). Gleiche Prüfung wie bei einer Abgabe (strict/reach, Qoda)."""
        if any(s["status"] == "waiting" and s["rank"] != slot["rank"] for s in slots):
            return False
        taken = taken_by(slots)
        qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
        options = await asyncio.to_thread(suggest.candidates, self.map, count, taken, role, qoda_taken,
                                          strict=strict, reach=reach_of(slots))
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
                                        qoda=role, count=count):
                return False
            slots = await db.draft_slots(draft["id"])
        names = self.map.names(picks)
        await self._admin(guild, t("draft_log_auto", tag=slot["tag"], rank=slot["rank"], names=names))

        def build(lang):
            lines = [tl(lang, "draft_auto_text", names=names), tl(lang, "draft_map_link", url=self.link(draft, slots))]
            embed = discord.Embed(title=tl(lang, "draft_auto_title", tag=slot["tag"], rank=slot["rank"]),
                                  description="\n".join(lines), color=discord.Color.green())
            embed.set_image(url="attachment://map.png")
            return None, embed

        await self.post(guild, build, image=await self.image(slots, picks, f"Season {draft['season']}"))
        await self.write_sheet(draft["id"])
        return True

    async def post_turn(self, guild: discord.Guild, draft: dict, slot: dict, slots: List[dict], reduced=False,
                        note: Optional[Tuple[str, dict]] = None):
        """note: (Textschlüssel, Werte) für einen Hinweis über dem Zug (in beiden Sprachen)."""
        ping = await self.first_ping(guild, slot["tag"])
        role = slot["qoda"]

        def build(lang):
            lines = [tl(lang, "draft_turn_text" + ("_one" if slot["count"] == 1 else ""), count=slot["count"], when=f"<t:{int(slot['deadline'])}:F>",
                        rel=f"<t:{int(slot['deadline'])}:R>")]
            if note:
                lines.insert(0, tl(lang, note[0], **note[1]))
            if reduced:
                lines.append(tl(lang, "draft_turn_reduced" + ("_one" if slot["count"] == 1 else ""), count=slot["count"], rank=slot["rank"]))
            if role == "A":
                lines.append(tl(lang, "draft_turn_qoda_a"))
            elif role == "B":
                lines.append(tl(lang, "draft_turn_qoda_b"))
            elif slot["tag"] in holders(draft):
                lines.append(tl(lang, "draft_turn_qoda_first"))
            lines.append(tl(lang, "draft_map_link", url=self.link(draft, slots)))
            embed = discord.Embed(title=tl(lang, "draft_turn_title", tag=slot["tag"], rank=slot["rank"]),
                                  description="\n".join(lines), color=discord.Color.blurple())
            embed.set_image(url="attachment://map.png")
            embed.set_footer(text=tl(lang, "draft_footer", season=draft["season"]))
            return " ".join(f"<@{u}>" for u in ping) or f"[{slot['tag']}]", embed

        view = discord.ui.View(timeout=None)
        view.add_item(SubmitButton(draft["id"], slot["rank"]))
        view.add_item(SuggestButton("community", draft["id"], slot["rank"]))
        view.add_item(SuggestButton("isogenite", draft["id"], slot["rank"]))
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
            await interaction.response.send_message(tu(interaction, "draft_not_active"), ephemeral=True)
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
            return next(iter(mine.values())), []
        tids, unknown = self.map.parse_names(text)
        return tids, ([tl(lang, "draft_unknown", names=", ".join(unknown))] if unknown else [])

    # ---------- Vorschlag per Klick ----------
    async def suggest(self, interaction: discord.Interaction, draft_id: int, rank: int, mode: str):
        draft = await db.get_draft(draft_id)
        slots = await db.draft_slots(draft_id) if draft else []
        slot = next((s for s in slots if s["rank"] == rank), None)
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await interaction.response.send_message(tu(interaction, "draft_not_active"), ephemeral=True)
            return
        if not await self.may_act(interaction.user, slot["tag"]):
            await interaction.response.send_message(tu(interaction, "draft_not_yours", tag=slot["tag"]), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
        async with self.search:
            picks = await asyncio.to_thread(suggest.suggest, self.map, mode, slot["count"], taken_by(slots),
                                            slot["qoda"], qoda_taken, upcoming(draft, slots, rank), reach_of(slots))
        if not picks:
            await interaction.followup.send(tu(interaction, "draft_suggest_none"), ephemeral=True)
            return
        await self.check_submission(interaction, draft_id, rank, ", ".join(self.map.territories[x].name for x in picks),
                                    intro=tu(interaction, f"draft_suggest_{mode}"))

    async def shortfall(self, draft: dict, slots: List[dict], rank: int, picks: Iterable[str]) -> bool:
        """To-do 34: True, wenn vor dieser Wahl noch alle folgenden Ränge ihre volle Anzahl bekommen konnten, danach
        aber nicht mehr. War es schon vorher unmöglich oder ist die Suche zu groß (None): keine Warnung."""
        sizes, taken = upcoming(draft, slots, rank), taken_by(slots)
        if not sizes:
            return False
        key = (draft["id"], rank, frozenset(taken), tuple(sizes))
        async with self.search:
            before = self._fill_before.get(key)
            if before is None:
                before = await asyncio.to_thread(self.map.can_fill, sizes, taken)
                self._fill_before = {key: before}             # nur den aktuellen Zug merken
            if before is not True:
                return False
            after = await asyncio.to_thread(self.map.can_fill, sizes, taken | set(picks))
        return after is False

    async def check_submission(self, interaction: discord.Interaction, draft_id: int, rank: int, text: str,
                               intro: str = ""):
        draft = await db.get_draft(draft_id)
        slots = await db.draft_slots(draft_id)
        slot = next((s for s in slots if s["rank"] == rank), None)
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await interaction.followup.send(tu(interaction, "draft_not_active"), ephemeral=True)
            return
        taken = taken_by(slots)
        picks, problems = self.parse(text, slot["tag"], taken, lang_of(interaction.locale))
        if problems:
            await interaction.followup.send(_fit("\n".join(problems)), ephemeral=True)
            return
        qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
        reach = reach_of(slots)
        strict = self.map.max_possible(slot["count"], taken, reach=reach) > 0
        errors, hints = self.map.validate(picks, slot["count"], taken, slot["qoda"], qoda_taken, strict=strict,
                                          reach=reach)
        if errors:
            await interaction.followup.send(_fit(tu(interaction, "draft_invalid", names=self.map.names(picks) or "–",
                                                   errors="\n".join(f"❌ {e}" for e in errors))), ephemeral=True)
            return
        lonely = self.map.lonely_t1(taken, set(picks))
        stranded = [] if strict else self.map.stranded(taken, set(picks), reach)
        short = await self.shortfall(draft, slots, rank, picks)
        embed = discord.Embed(title=tu(interaction, "draft_preview_title", tag=slot["tag"]),
                              description=(intro + "\n" if intro else "") +
                              tu(interaction, "draft_preview_text", names=self.map.names(picks)),
                              color=discord.Color.orange() if lonely or stranded or short else discord.Color.green())
        if short:
            embed.add_field(name=tu(interaction, "draft_short_title"), value=tu(interaction, "draft_short_warning"),
                            inline=False)
        if lonely:
            embed.add_field(name=tu(interaction, "draft_isolates_title"), value=tu(interaction, "draft_isolates_warning",
                                                                    names=self.map.names(lonely)), inline=False)
        if stranded:
            embed.add_field(name=tu(interaction, "draft_isolates_title"), value=tu(interaction, "draft_stranded_warning",
                                                                    names=self.map.names(stranded)), inline=False)
        if hints:
            embed.add_field(name=tu(interaction, "draft_hints"), value="\n".join(f"💡 {h}" for h in hints)[:1024], inline=False)
        embed.set_image(url="attachment://map.png")
        file = await self.image(slots, picks, extra=(slot["tag"], slot["rank"] - 1, picks))
        await interaction.followup.send(embed=embed, file=file, ephemeral=True,
                                        view=ConfirmView(self, interaction.user.id, draft_id, rank, picks,
                                                         lonely + stranded, short))

    async def confirm(self, interaction: discord.Interaction, draft_id: int, rank: int, picks: List[str],
                      isolates: List[str] = (), short_ok: bool = False):
        guild = interaction.guild
        async with self.lock:
            draft = await db.get_draft(draft_id)
            slots = await db.draft_slots(draft_id)
            slot = next((s for s in slots if s["rank"] == rank), None)
            if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
                await interaction.followup.send(tu(interaction, "draft_not_active"), ephemeral=True)
                return
            if slot["deadline"] and slot["deadline"] < time.time():     # Frist vorbei, Fristen-Takt kommt gleich
                await interaction.followup.send(tu(interaction, "draft_too_late"), ephemeral=True)
                return
            qoda_taken = [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in picks_of(s)]
            taken = taken_by(slots)
            reach = reach_of(slots)
            strict = self.map.max_possible(slot["count"], taken, reach=reach) > 0
            errors, _hints = self.map.validate(picks, slot["count"], taken, slot["qoda"], qoda_taken, strict=strict,
                                               reach=reach)
            warn = self.map.lonely_t1(taken, set(picks)) + ([] if strict else self.map.stranded(taken, set(picks),
                                                                                                 reach))
            if errors or not set(warn) <= set(isolates) or \
                    (not short_ok and await self.shortfall(draft, slots, rank, picks)):   # Stand hat sich geändert
                await interaction.followup.send("\n".join(f"❌ {e}" for e in errors) or tu(interaction, "draft_recheck"),
                                                ephemeral=True)
                return
            await db.update_slot(draft_id, rank, status="done", picks=json.dumps(picks), picked_at=time.time(),
                                 picked_by=interaction.user.id, deadline=None)
        slots = await db.draft_slots(draft_id)
        await self._close_turn_message(guild, slot)
        if isolates:
            await self._admin(guild, t("draft_log_isolates", tag=slot["tag"], names=self.map.names(isolates),
                                       user=interaction.user.mention))
        if short_ok:
            await self._admin(guild, t("draft_log_short", tag=slot["tag"], user=interaction.user.mention))

        def build(lang):
            lines = [tl(lang, "draft_picked_text", names=self.map.names(picks), user=interaction.user.mention)]
            if isolates:
                lines.append(tl(lang, "draft_isolates_public", names=self.map.names(isolates)))
            if short_ok:
                lines.append(tl(lang, "draft_short_public"))
            lines.append(tl(lang, "draft_map_link", url=self.link(draft, slots)))
            embed = discord.Embed(title=tl(lang, "draft_picked_title", tag=slot["tag"], rank=rank),
                                  description="\n".join(lines), color=discord.Color.green())
            embed.set_image(url="attachment://map.png")
            return None, embed

        await self.post(guild, build, image=await self.image(slots, picks, f"Season {draft['season']}"))
        await self.write_sheet(draft_id)
        await self.next_turn(guild, draft_id)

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
        for guild in self.bot.guilds:                             # geplante Rangliste (/draft ranking schedule)
            try:
                await self.scheduled_ranking(guild)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Geplante Rangliste nicht geschrieben")
        for draft in await db.due_drafts(time.time()):            # geplante Wahl (draft_start) ist fällig
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.launch(guild, draft)
                except Exception:  # noqa: BLE001 - Status ist schon gesetzt; Admins sehen es in /draft status
                    log.exception("Geplante Gebietswahl nicht gestartet")
        for draft in await db.qoda_reminders_due(time.time()):     # Qoda-Frage ohne Antwort
            guild = self.bot.get_guild(draft["guild_id"])
            if guild:
                try:
                    await self.remind_qoda(guild, draft)
                except Exception:  # noqa: BLE001 - nicht erneut versuchen (Zeitpunkt ist schon gelöscht)
                    log.exception("Qoda-Erinnerung nicht gesendet")
        for draft in await db.running_drafts():
            guild = self.bot.get_guild(draft["guild_id"])
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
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

    @deadlines.before_loop
    async def _before_deadlines(self):
        await self.bot.wait_until_ready()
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
            if draft["status"] == "launching":
                await self.start_failed(guild, draft, RuntimeError("the bot restarted during the start"))
            elif draft["status"] == "running" and self.map is not None and \
                    not any(s["status"] == "active" for s in await db.draft_slots(draft["id"])):
                await self.next_turn(guild, draft["id"])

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
            await self._close_turn_message(guild, slot)
            if slot["tag"] in holders(draft):                       # Qoda-Allianz: verliert nur das Vorrecht
                side = "a" if slot["tag"] == draft["qoda_a"] else "b"
                await db.update_draft(draft["id"], **{f"{side}_choice": "missed"})
                await db.update_slot(draft["id"], slot["rank"], status="waiting", deadline=None, qoda=None,
                                     misses=slot["misses"] + 1)
                await self.say(guild, "draft_missed_qoda", tag=slot["tag"])
                await self._admin(guild, t("draft_log_missed_qoda", tag=slot["tag"]))
                await self.refresh_qoda_history(guild, await db.get_draft(draft["id"]))
            else:
                below = next((s for s in slots if s["rank"] > slot["rank"] and s["status"] == "waiting"
                              and s["tag"] not in holders(draft)), None)
                if below is None:                                   # letzte Allianz: bleibt, neue Frist
                    deadline = time.time() + self.hours() * HOUR
                    await db.update_slot(draft["id"], slot["rank"], deadline=deadline, misses=slot["misses"] + 1,
                                         remind_at=self.remind_at())
                    slots = await db.draft_slots(draft["id"])
                    fresh = next(s for s in slots if s["rank"] == slot["rank"])
                    await self.post_turn(guild, draft, fresh, slots,
                                         note=("draft_missed_last", {"tag": slot["tag"], "rank": slot["rank"]}))
                    await self._admin(guild, t("draft_log_missed_last", tag=slot["tag"], rank=slot["rank"]))
                    await self.write_sheet(draft["id"])
                    return
                await db.update_slot(draft["id"], slot["rank"], status="waiting", deadline=None,
                                     misses=slot["misses"] + 1, count=tt.count_for_rank(slot["rank"]))
                await db.swap_slots(draft["id"], slot["rank"], below["rank"])
                await self.say(guild, "draft_missed", tag=slot["tag"], down=below["rank"],
                               down_count=tt.count_for_rank(below["rank"]), up=below["tag"],
                               up_rank=slot["rank"], up_count=tt.count_for_rank(slot["rank"]))
                await self._admin(guild, t("draft_log_missed", tag=slot["tag"], down=below["rank"], up=below["tag"]))
        await self.next_turn(guild, draft["id"])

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

    @app_commands.command(name="status", description="Show the current territory selection")
    async def status(self, interaction: discord.Interaction):
        draft = await self._current(interaction, failed_ok=True)
        if draft is None:
            return
        slots = await db.draft_slots(draft["id"])
        icons = {"done": "✅", "active": "⏳", "waiting": "·", "skipped": "⏭️", NO_T1: "⏭️"}
        lines = [f"{icons[s['status']]} {s['rank']}. [{s['tag']}] {s['count']}"
                 + (f" - {self.map.names(picks_of(s))}" if s["status"] == "done" else "")
                 + (f" (until <t:{int(s['deadline'])}:t>)" if s["status"] == "active" and s["deadline"] else "")
                 for s in slots]
        qoda = f"Qoda: A {draft['qoda_a'] or '–'} ({draft['a_choice']}) · B {draft['qoda_b'] or '–'} ({draft['b_choice']})"
        state = draft["status"] + (f" - starts <t:{int(draft['begin_at'])}:F>" if draft["status"] == "scheduled" else
                                   f"\n{t('draft_failed')}" if draft["status"] == "failed" else "")
        await interaction.response.send_message(f"**Season {draft['season']}** · {state}\n{qoda}\n"
                                                + "\n".join(lines)[:1800], ephemeral=True)

    @app_commands.command(name="pause", description="Pause the territory selection (stops the timer)")
    async def pause(self, interaction: discord.Interaction):
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None or draft["status"] != "running":
                if draft is not None:
                    await interaction.response.send_message(t("draft_not_running"), ephemeral=True)
                return
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            now = time.time()
            await db.update_draft(draft["id"], status="paused",
                                  paused_left=max(0, slot["deadline"] - now) if slot and slot["deadline"] else None,
                                  paused_remind=max(0, slot["remind_at"] - now) if slot and slot["remind_at"] else None)
        await self._announce(interaction, "draft_paused")

    @app_commands.command(name="resume", description="Resume the territory selection")
    async def resume(self, interaction: discord.Interaction):
        refresh_qoda = False
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            if draft["status"] == "qoda":                 # Qoda-Antworten fehlen: offene gelten als "behalten"
                fields = {f"{side}_choice": "keep" for side in ("a", "b") if draft[f"{side}_choice"] == "pending"}
                await db.update_draft(draft["id"], status="running", **fields)
                refresh_qoda = True
            elif draft["status"] == "paused":
                slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
                if slot and draft["paused_left"] is not None:
                    await db.update_slot(draft["id"], slot["rank"], deadline=time.time() + draft["paused_left"])
                if slot and draft["paused_remind"] is not None:              # Erinnerung läuft dort weiter, wo sie stand
                    await db.update_slot(draft["id"], slot["rank"], remind_at=time.time() + draft["paused_remind"])
                await db.update_draft(draft["id"], status="running", paused_left=None, paused_remind=None)
            else:
                await interaction.response.send_message(t("draft_not_paused"), ephemeral=True)
                return
            draft_id = draft["id"]
        if refresh_qoda:
            await self.refresh_qoda_history(interaction.guild, await db.get_draft(draft_id))
        await self._announce(interaction, "draft_resumed")
        await self.next_turn(interaction.guild, draft_id)

    @app_commands.command(name="skip", description="Skip the alliance whose turn it is")
    async def skip(self, interaction: discord.Interaction):
        refresh_qoda = False
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            if slot is None:
                await interaction.response.send_message(tu(interaction, "draft_not_active"), ephemeral=True)
                return
            await db.update_slot(draft["id"], slot["rank"], status="skipped", deadline=None)
            if slot["tag"] in holders(draft):            # Qoda-Allianz übersprungen: behält Qoda nicht, die andere wählt
                side = "a" if slot["tag"] == draft["qoda_a"] else "b"     # ohne Vorgaben (wie bei verpasster Frist)
                await db.update_draft(draft["id"], **{f"{side}_choice": "skipped"})
                refresh_qoda = True
            draft_id = draft["id"]
        if refresh_qoda:
            await self.refresh_qoda_history(interaction.guild, await db.get_draft(draft_id))
        await self._close_turn_message(interaction.guild, slot)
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
            if active:
                await db.update_slot(draft["id"], active["rank"], status="waiting", deadline=None,
                                     count=tt.count_for_rank(active["rank"]))
            await db.update_slot(draft["id"], last["rank"], status="waiting", picks="[]", picked_at=None, picked_by=None,
                                 count=tt.count_for_rank(last["rank"]))
            for s in slots:                                 # ohne T1 übersprungene bekommen ihren Zug zurück
                if s["status"] == NO_T1:
                    await db.update_slot(draft["id"], s["rank"], status="waiting", count=tt.count_for_rank(s["rank"]))
            closed_amends = await self._cancel_pending_amends(draft["id"])
        if reopen:
            await self._mark_reopened(interaction.guild, draft)
        if active:
            await self._close_turn_message(interaction.guild, active)
        await self._finish_cancelled_amends(interaction.guild, draft["id"], closed_amends, "draft_amend_reason_undo")
        await self._announce(interaction, "draft_undone", extra="draft_reopened" if reopen else "", tag=last["tag"])
        await self.write_sheet(draft["id"])
        await self.next_turn(interaction.guild, draft["id"])

    @app_commands.command(name="extend", description="Give the alliance whose turn it is more time")
    @app_commands.describe(hours="Extra hours")
    async def extend(self, interaction: discord.Interaction, hours: app_commands.Range[int, 1, 72]):
        async with self.lock:
            draft = await self._current(interaction)
            if draft is None:
                return
            if draft["status"] != "running":            # pausiert: kein Endzeitpunkt, /draft resume setzt die Restzeit
                await interaction.response.send_message(t("draft_not_running"), ephemeral=True)
                return
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            if slot is None or not slot["deadline"]:
                await interaction.response.send_message(tu(interaction, "draft_not_active"), ephemeral=True)
                return
            deadline = slot["deadline"] + hours * HOUR
            await db.update_slot(draft["id"], slot["rank"], deadline=deadline)
        await self._announce(interaction, "draft_extended", tag=slot["tag"], when=f"<t:{int(deadline)}:F>")

    @app_commands.command(name="cancel", description="Cancel the territory selection")
    async def cancel(self, interaction: discord.Interaction):
        async with self.lock:
            draft = await self._current(interaction, failed_ok=True)
            if draft is None:
                return
            if draft["status"] == "launching" and draft["id"] in self.launching:
                await interaction.response.send_message(t("draft_starting"), ephemeral=True)
                return
            if draft["status"] in ("scheduled", "failed", "launching"):  # nicht (richtig) gestartet: nur Admin-Log
                await db.update_draft(draft["id"], status="cancelled", finished_at=time.time())
                closed_amends = await self._cancel_pending_amends(draft["id"])
                early_key = "draft_log_unscheduled" if draft["status"] == "scheduled" else "draft_log_failed_cancelled"
                slot = None
            else:
                slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
                await db.update_draft(draft["id"], status="cancelled", finished_at=time.time())
                closed_amends = await self._cancel_pending_amends(draft["id"])
                early_key = None
        await self._finish_cancelled_amends(interaction.guild, draft["id"], closed_amends, "draft_amend_reason_cancel")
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
            draft = await db.get_draft(draft_id)
        await self._finish_cancelled_amends(guild, draft_id, closed_amends, "draft_amend_reason_finish")
        first = before["finished_at"] is None   # nach /draft undo: Qoda-Zeile nicht doppelt
        await self.post_final(guild, draft, await db.draft_slots(draft_id))
        if first and (draft["qoda_a"] or draft["qoda_b"]):
            passed = [tag for tag, c in ((draft["qoda_a"], draft["a_choice"]), (draft["qoda_b"], draft["b_choice"]))
                      if tag and c != "keep"]
            await self.sheet.queue(sheets.QODA, [draft["season"], draft["qoda_a"] or "", draft["qoda_b"] or "",
                                                 ", ".join(passed), "added by the bot"])
            await self.refresh_qoda_history(guild, draft)
        await self.write_sheet(draft_id)
        await self._admin(guild, t("draft_log_done", season=draft["season"]))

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
                         corrected: Optional[Tuple[discord.abc.User, List[str]]] = None) -> Optional[discord.Message]:
        """Ergebnis in #final-allocations (Karte + Link); merkt sich den Post für spätere Korrekturen."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "final_allocations") or _channel(guild, config, "territory")
        if channel is None:
            return None
        lines = [f"{s['rank']}. [{s['tag']}] ({len(picks_of(s))}): {self.map.names(picks_of(s)) or '–'}" for s in slots]
        if corrected:
            lines = [t("draft_corrected_by", user=corrected[0].mention)] + [f"✏️ {c}" for c in corrected[1]] + [""] + lines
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
        new, errors, hints = correction(self.map, entries, slots, draft["season"])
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
        await interaction.followup.send(f"✅ {msg.jump_url}" if msg else "✅", ephemeral=True)

    async def write_sheet(self, draft_id: int):
        """Blatt Territory Draft = aktueller Stand (Rang, Anzahl, Allianz, Gebiete, Status)."""
        if not (self.sheet and self.sheet.client and self.map):
            return
        rows = [[str(s["rank"]), str(s["count"]), s["tag"], self.map.names(picks_of(s)), s["status"]]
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
        sizes = [tt.count_for_rank(s["rank"]) for s in slots if s["status"] in ("active", "waiting")]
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

    async def amend_warnings(self, guild: discord.Guild, slots: List[dict], new: Dict[str, List[str]],
                             isolates: bool = True) -> List[str]:
        """Warnungen zu einer Änderung (Nutzer 2026-12-21: nur Warnungen, der Admin kann abbrechen, alle Betroffenen
        stimmen zu): Allianz gibt alles ab (Qoda A/B mit Hinweis auf Abbruch + Neustart), niemand kann zustimmen,
        T1 wird eingeschlossen."""
        out = []
        by_tag = {s["tag"]: s for s in slots}
        for tag, tids in new.items():
            slot = by_tag.get(tag)
            if slot is not None and not tids and picks_of(slot):
                out.append(t("draft_amend_empty_qoda" if slot["qoda"] in ("A", "B") else "draft_amend_empty",
                             tag=tag))
            if not await self.contacts(guild, tag):
                out.append(t("draft_amend_no_contact", tag=tag))
        lonely = amend_isolates(self.map, slots, new) if isolates and self.map is not None else []
        if lonely:                                  # in der Vorschau eigenes Feld (siehe amend)
            out.append(t("draft_amend_isolates_card", names=self.map.names(lonely)))
        return out

    async def _cancel_pending_amends(self, draft_id: int) -> List[dict]:
        """Unter self.lock: alle offenen Änderungen dieses Drafts auf 'cancelled' setzen."""
        closed = []
        for amend in await db.pending_amends(draft_id):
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
        new, errors, hints = amend_check(self.map, entries, slots, draft["season"])
        if errors:
            await interaction.followup.send(_fit_errors("draft_correct_errors", [f"❌ {e}" for e in errors]),
                                            ephemeral=True)
            return
        if not new:
            await interaction.followup.send(t("draft_correct_same"), ephemeral=True)
            return
        diff = changes(self.map, slots, new)
        short = await self.amend_shortfall(slots, new)
        isolates = amend_isolates(self.map, slots, new)
        warnings = await self.amend_warnings(interaction.guild, slots, new, isolates=False)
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
        await interaction.followup.send(embed=embed, ephemeral=True,
                                        file=await self.image(self._amended(slots, new), title=f"Season {draft['season']}"),
                                        view=AmendView(self, interaction.user.id, draft["id"], new, isolates))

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

    async def post_amend(self, interaction: discord.Interaction, draft_id: int, new: Dict[str, List[str]],
                         isolates: List[str] = ()):
        guild = interaction.guild
        if self.map is None and await self.load_map() is None:
            await interaction.followup.send(t("draft_no_map"), ephemeral=True)
            return
        pre_slots = await db.draft_slots(draft_id)
        pre_taken = taken_by(pre_slots)
        short = await self.amend_shortfall(pre_slots, new)
        async with self.lock:
            draft = await db.get_draft(draft_id)
            if draft is None or draft["status"] not in AMEND_STATUS or await db.pending_amends(draft_id):
                await interaction.followup.send(t("draft_amend_none"), ephemeral=True)
                return
            slots = await db.draft_slots(draft_id)
            entries = {s["tag"]: new.get(s["tag"], picks_of(s)) for s in slots}
            changed, errors, _hints = amend_check(self.map, entries, slots, draft["season"])
            if errors:
                await interaction.followup.send(_fit_errors("draft_correct_errors", [f"❌ {e}" for e in errors]),
                                                ephemeral=True)
                return
            if not changed:
                await interaction.followup.send(t("draft_correct_same"), ephemeral=True)
                return
            fresh = set(amend_isolates(self.map, slots, changed)) - set(isolates)
            if fresh:                                   # inzwischen schließt die Änderung ein T1 ein: neu bestätigen
                await interaction.followup.send(t("draft_amend_isolates_new", names=self.map.names(sorted(fresh))),
                                                ephemeral=True)
                return
            affected = [s["tag"] for s in slots if s["tag"] in changed]
            diff = changes(self.map, slots, changed)
            aid = await db.create_amend(draft_id, changed, affected, diff, interaction.user.id)
        amend = await db.get_amend(aid)
        if taken_by(slots) != pre_taken:
            short = await self.amend_shortfall(slots, changed)
        warnings = await self.amend_warnings(guild, slots, changed)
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
            await interaction.followup.send(t("draft_amend_post_failed"), ephemeral=True)
            return
        await db.update_amend(aid, message_id=msg.id)
        await self._admin(guild, t("draft_log_amend_posted", user=interaction.user.mention, changes="; ".join(diff)))
        await interaction.followup.send(t("draft_amend_posted", link=msg.jump_url), ephemeral=True)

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
            warnings = await self.amend_warnings(guild, slots, json.loads(amend["new"]))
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
        _changed, errors, _hints = amend_check(self.map, entries, slots, draft["season"])
        final_agreed = agreed if agreed is not None else json.loads(amend["agreed"])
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

    async def _admin(self, guild: discord.Guild, text: str):
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is not None:
            try:
                await channel.send(embed=logs.embed(t("draft_log_title"), logs.BLUE, [], description=text),
                                   allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("Admin-Kanal nicht beschreibbar: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(DraftCog(bot))
