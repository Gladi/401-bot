"""
401-Bot - RoE-Meldungen (Paket 4).

Button "Report an issue" (nur Diplomaten, die ein Admiral eingetragen hat, sowie Admiral/Vize laut Sheet; bei mehreren
Allianzen erst Auswahl) -> Formular: Kürzel und Spielername des Verursachers, Art (Blatt Config), Beschreibung, bis zu
5 Screenshots. Meldungen gegen die eigene Allianz werden abgelehnt; unbekanntes Kürzel oder Spieler nicht auf
stfc.pro -> Hinweis mit ähnlichen Namen, Meldung trotzdem möglich.
Beitrag im Forum der Allianz ("✅〢<kürzel>", Tag "New Report", Ping nur an die eingetragenen Diplomaten der Allianz,
ohne solche an Admiral/Vize, deren Rechte nicht ruhen). Ohne Forum - oder ohne irgendwen, der zuständig ist (dann gilt
die Allianz als nicht RoE-konform) - im unrepresented-Forum (ohne Ping, nach N Tagen gelöscht - Config
"Unrepresented: delete after days"). Jede Meldung steht in Blatt "RoE Reports" (ID ROE-0001 …) und im Log.

Abschluss (Paket 5, nur Allianz-Foren): Buttons unter der Meldung - "Under investigation" (nur die gemeldete Seite,
Tag "Under Investigation") und "Mark as resolved" (beide Seiten). Danach fragt der Bot die andere Seite im Thread
(Ping ihrer Diplomaten) mit "Agree"/"Decline"; erst mit Zustimmung ist die Meldung gelöst: Tag "Resolved", Blatt
"RoE Reports" Status/Datum, Thread archiviert und gesperrt. Decline (Grund optional) verwirft die Anfrage.
Wer "Mark as resolved" drückt, wählt einen Grund (RESOLUTIONS, bei "Other" mit eigenem Text, To-do 35); er steht in der
Anfrage, im Thread, im Log und in Spalte "Resolution" - automatische Abschlüsse: "No answer" / "Inactive".

Fristen (Paket 6, Blatt Config): ohne Antwort auf "Mark as resolved" nach 7 Tagen gelöst (3 Tage vorher Erinnerung);
14 Tage ohne Aktivität (Nachricht eines Menschen oder Button) -> als "unsolved" geschlossen (3 Tage vorher Warnung an
beide Seiten); gelöste und ungelöst geschlossene Beiträge 21 Tage nach dem Abschluss gelöscht (Sheet und Log bleiben).
"""
import asyncio
import datetime as dt
import difflib
import io
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import discord
from discord.ext import commands, tasks

from bot401 import access, db, logs, names, settings as st, sheets, stfc
from bot401.cogs.setup import _channel, forum_map
from bot401.panels import HANDLERS
from bot401.texts import lang_of, t, tl, tu
from bot401.util import MAX_UPLOAD_BYTES, SafeView, fit_lines, guarded, loop_safe, plain

log = logging.getLogger("bot401.reports")

NONE_MENTIONS = discord.AllowedMentions.none()
REPORT_ROLES = ["diplomat"]          # neben Admiral/Vize: die vom Admiral eingetragenen Diplomaten
MAX_FILES = 5
MAX_BYTES = MAX_UPLOAD_BYTES
NOTICE_DAYS = 3                      # so viele Tage vor Ablauf einer Frist warnt/erinnert der Bot
DAY = 86400
RESOLUTIONS = {                      # Wert (Sheet/Log, Englisch) -> Textschlüssel der Auswahl
    "Apology Sent": "res_apology", "False Report/Unrelated": "res_false", "Player Kicked/Left Alliance": "res_kicked",
    "Proven 0-Node": "res_zero", "Other": "res_other"}
OTHER_MAX = 200


@dataclass
class Draft:
    reporter_tag: str
    target_tag: str
    player: str
    rule: str
    description: str
    files: List[tuple] = field(default_factory=list)     # (Dateiname, Bytes)


def tag_hints(tag: str, known) -> List[str]:
    return difflib.get_close_matches(tag, sorted(set(known)), n=5, cutoff=0.5)


def thread_title(report_id: int, draft: Draft, when: dt.datetime) -> str:
    return f"[{db.public_id(report_id)}] {draft.rule} – {draft.player} – {when:%Y-%m-%d}"[:100]


def find_tag(forum: discord.ForumChannel, key: str) -> Optional[discord.ForumTag]:
    """Forum-Tag nach Namen (Groß/Klein egal) - die vorhandenen Tags des Forums, keine neuen."""
    name = st.REPORT_TAGS[key].casefold()
    return next((x for x in forum.available_tags if x.name.casefold() == name), None)


class ReportModal(discord.ui.Modal):
    def __init__(self, cog: "ReportsCog", reporter_tag: str, types: List[str], lang: str = "en"):
        super().__init__(title=tl(lang, "report_title", tag=reporter_tag)[:45], timeout=1200)
        self.cog, self.reporter_tag = cog, reporter_tag
        self.target = discord.ui.TextInput(required=True, max_length=8)
        self.player = discord.ui.TextInput(required=True, max_length=32)
        self.rule = discord.ui.Select(options=[discord.SelectOption(label=x[:100], value=x[:100]) for x in types[:25]],
                                      min_values=1, max_values=1)
        self.description = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=True, max_length=1000)
        self.shots = discord.ui.FileUpload(required=False, min_values=0, max_values=MAX_FILES)
        self.add_item(discord.ui.Label(text=tl(lang, "report_target"), description=tl(lang, "report_target_hint"),
                                       component=self.target))
        self.add_item(discord.ui.Label(text=tl(lang, "report_player"), description=tl(lang, "report_player_hint"),
                                       component=self.player))
        self.add_item(discord.ui.Label(text=tl(lang, "report_rule"), component=self.rule))
        self.add_item(discord.ui.Label(text=tl(lang, "report_description"), component=self.description))
        self.add_item(discord.ui.Label(text=tl(lang, "report_shots"), description=tl(lang, "report_shots_hint"), component=self.shots))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            target, player = names.clean_tag(self.target.value), names.clean_name(self.player.value)
        except ValueError:
            target = player = None
        if not target or not player:
            await interaction.response.send_message(tu(interaction, "report_bad_input"), ephemeral=True)
            return
        if target == self.reporter_tag:
            await interaction.response.send_message(tu(interaction, "report_own"), ephemeral=True)
            return
        uploads = [f for f in (self.shots.values or []) if (f.content_type or "").startswith("image/")]
        if sum(f.size for f in uploads) > MAX_BYTES:
            await interaction.response.send_message(tu(interaction, "report_too_big"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = Draft(self.reporter_tag, target, player, self.rule.values[0], self.description.value.strip(),
                      [(f.filename, await f.read()) for f in uploads])
        warnings = await self.cog.check(draft, lang_of(interaction.locale))
        if warnings:
            await interaction.followup.send(fit_lines(warnings), view=ConfirmView(self.cog, interaction.user.id, draft),
                                            ephemeral=True)
            return
        await self.cog.create(interaction, draft)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Meldung fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class ConfirmView(SafeView):
    """Hinweise (unbekanntes Kürzel, Spieler nicht gefunden) - Meldung trotzdem abschicken."""

    def __init__(self, cog: "ReportsCog", user_id: int, draft: Draft):
        super().__init__(timeout=600)
        self.cog, self.user_id, self.draft = cog, user_id, draft

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Report anyway", emoji="🚨", style=discord.ButtonStyle.danger)
    async def anyway(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(view=None)
        self.stop()
        await self.cog.create(interaction, self.draft)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content=tu(interaction, "report_cancelled"), view=None)
        self.stop()


class PickView(SafeView):
    """Mehrere Allianzen: erst auswählen, für welche gemeldet wird."""

    def __init__(self, cog: "ReportsCog", user_id: int, tags: List[str], lang: str = "en"):
        super().__init__(timeout=300)
        self.cog, self.user_id = cog, user_id
        select = discord.ui.Select(placeholder=tl(lang, "report_pick"),
                                   options=[discord.SelectOption(label=f"[{tag}]", value=tag) for tag in tags[:25]])
        select.callback = self.pick
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def pick(self, interaction: discord.Interaction):
        await self.cog.start(interaction, interaction.data["values"][0])


class ReportButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"b401:report:(?P<act>progress|resolve):(?P<id>\d+)"):
    STYLES = {"progress": ("btn_progress", "🔎", discord.ButtonStyle.secondary),
              "resolve": ("btn_resolve", "✅", discord.ButtonStyle.success)}

    def __init__(self, act: str, report_id: int):
        label, emoji, style = self.STYLES[act]
        super().__init__(discord.ui.Button(label=t(label), emoji=emoji, style=style,
                                           custom_id=f"b401:report:{act}:{report_id}"))
        self.act, self.report_id = act, report_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["id"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("ReportsCog")
        await (cog.progress if self.act == "progress" else cog.request_close)(interaction, self.report_id)


class CloseButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r"b401:close:(?P<act>agree|decline):(?P<id>\d+)"):
    STYLES = {"agree": ("btn_agree", "✅", discord.ButtonStyle.success),
              "decline": ("btn_decline", "✖️", discord.ButtonStyle.danger)}

    def __init__(self, act: str, request_id: int):
        label, emoji, style = self.STYLES[act]
        super().__init__(discord.ui.Button(label=t(label), emoji=emoji, style=style,
                                           custom_id=f"b401:close:{act}:{request_id}"))
        self.act, self.request_id = act, request_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["id"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("ReportsCog").answer_close(interaction, self.act, self.request_id)


class DeclineModal(discord.ui.Modal):
    def __init__(self, cog: "ReportsCog", request_id: int, lang: str = "en"):
        super().__init__(title=tl(lang, "decline_title"), timeout=600)
        self.cog, self.request_id = cog, request_id
        self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=300)
        self.add_item(discord.ui.Label(text=tl(lang, "decline_reason"), component=self.reason))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.decline(interaction, self.request_id, " ".join((self.reason.value or "").split()))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Ablehnen fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class ResolveModal(discord.ui.Modal):
    """Grund für "Mark as resolved" - Pflicht; bei "Other" auch ein eigener Text."""

    def __init__(self, cog: "ReportsCog", report_id: int, lang: str = "en"):
        super().__init__(title=tl(lang, "resolve_title"), timeout=600)
        self.cog, self.report_id, self.lang = cog, report_id, lang
        self.reason = discord.ui.Select(required=True, min_values=1, max_values=1, options=[
            discord.SelectOption(label=tl(lang, key), value=value) for value, key in RESOLUTIONS.items()])
        self.details = discord.ui.TextInput(style=discord.TextStyle.short, required=False, max_length=OTHER_MAX)
        self.add_item(discord.ui.Label(text=tl(lang, "resolve_reason"), component=self.reason))
        self.add_item(discord.ui.Label(text=tl(lang, "resolve_details"), description=tl(lang, "resolve_details_hint"),
                                       component=self.details))

    async def on_submit(self, interaction: discord.Interaction):
        details = " ".join((self.details.value or "").split())
        reason = self.reason.values[0] if self.reason.values else ""
        if reason not in RESOLUTIONS or (reason == "Other" and not details):
            await interaction.response.send_message(tu(interaction, "resolve_other_missing"), ephemeral=True)
            return
        await interaction.response.defer()
        await self.cog.create_close(interaction, self.report_id, resolution_text(reason, details))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Abschluss-Anfrage fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


def resolution_text(reason: str, details: str = "") -> str:
    """Gespeicherter Grund: fester Wert, bei "Other" der eigene Text ("Other: …"); Zusatztext sonst angehängt."""
    details = plain(details)[:OTHER_MAX]
    if reason == "Other":
        return f"Other: {details}"
    return f"{reason} - {details}" if details else reason


def other(side: str) -> str:
    return "target" if side == "reporter" else "reporter"


class ReportsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        HANDLERS["report"] = self.open_form
        self.bot.add_dynamic_items(ReportButton, CloseButton)
        self.cleanup.start()

    async def cog_unload(self):
        HANDLERS.pop("report", None)
        self.cleanup.cancel()

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    @property
    def pro(self) -> Optional[stfc.StfcPro]:
        cog = self.bot.get_cog("RenameCog")
        return cog.pro if cog else None

    async def reporter_tags(self, guild_id: int, user_id: int) -> List[str]:
        alliances = self.sheet.alliances if self.sheet else {}
        grants = await db.active_grants(guild_id, user_id=user_id)
        return access.acting_tags(alliances, user_id, grants, REPORT_ROLES, await db.get_member(guild_id, user_id))

    # ---------- Formular ----------
    async def open_form(self, interaction: discord.Interaction):
        config = await db.get_config(interaction.guild_id)
        if _channel(interaction.guild, config, "unrepresented") is None or not (self.sheet and self.sheet.report_types):
            await interaction.response.send_message(tu(interaction, "report_not_configured"), ephemeral=True)
            return
        tags = await self.reporter_tags(interaction.guild_id, interaction.user.id)
        if not tags:
            await interaction.response.send_message(tu(interaction, "report_denied"), ephemeral=True)
            return
        if len(tags) > 1:
            await interaction.response.send_message(tu(interaction, "report_pick"), view=PickView(self, interaction.user.id, tags, lang_of(interaction.locale)),
                                                    ephemeral=True)
            return
        await self.start(interaction, tags[0])

    async def start(self, interaction: discord.Interaction, reporter_tag: str):
        await interaction.response.send_modal(ReportModal(self, reporter_tag, self.sheet.report_types, lang_of(interaction.locale)))

    async def check(self, draft: Draft, lang: str = "en") -> List[str]:
        """Hinweise für den Melder (leer = alles bekannt). Ohne stfc.pro nur der Abgleich mit dem Sheet."""
        out = []
        known = set(self.sheet.alliances if self.sheet else [])
        server = await self.pro.alliances() if self.pro else None
        if draft.target_tag not in known and (server is None or draft.target_tag not in server):
            hints = tag_hints(draft.target_tag, known | set(server or {}))
            out.append(tl(lang, "report_unknown_tag", tag=draft.target_tag,
                         hints=", ".join(f"[{h}]" for h in hints) if hints else tl(lang, "ticket_none")))
            return out
        info = (server or {}).get(draft.target_tag)
        players = await self.pro.players(info.alliance_id) if info else None
        if players and stfc.find(players, draft.player) is None:
            hints = [p.name for p in stfc.suggestions(players, draft.player)]
            out.append(tl(lang, "report_unknown_player", player=draft.player, tag=draft.target_tag,
                         hints=", ".join(hints) if hints else tl(lang, "ticket_none")))
        return out

    # ---------- Meldung anlegen ----------
    async def pings(self, guild: discord.Guild, tag: str, grants: List[dict]) -> List[int]:
        """Diplomaten der Allianz laut Rollenvergaben; ohne solche Admiral und Vize laut Sheet - aber nur, wenn ihre
        Rechte nicht ruhen (mit einer anderen Allianz verknüpft). Leer = niemand zuständig."""
        ids = [g["user_id"] for g in grants if g["role"] == "diplomat" and guild.get_member(g["user_id"])]
        if not ids and self.sheet and tag in self.sheet.alliances:
            a = self.sheet.alliances[tag]
            for uid in (a.admiral_id, a.deputy_id):
                if uid and guild.get_member(uid) and access.leads(a, uid, await db.get_member(guild.id, uid)):
                    ids.append(uid)
        return list(dict.fromkeys(ids))

    def starter_embed(self, report: dict, reporter: discord.abc.User) -> discord.Embed:
        alliances = self.sheet.alliances if self.sheet else {}
        target, source = alliances.get(report["target_tag"]), alliances.get(report["reporter_tag"])
        e = discord.Embed(title=t("report_embed_title", id=db.public_id(report["id"]), rule=report["rule"]),
                          description=plain(report["description"])[:4000], color=discord.Color.red(),
                          timestamp=dt.datetime.fromtimestamp(report["created_at"], dt.timezone.utc))
        e.add_field(name=t("report_f_target_player"), value=plain(report["player"]))
        e.add_field(name=t("report_f_target"),
                    value=f"[{report['target_tag']}] {target.name if target else ''}".strip())
        e.add_field(name=t("report_f_reporting"),
                    value=f"[{report['reporter_tag']}] {source.name if source else ''}".strip())
        e.add_field(name=t("report_f_by"), value=reporter.mention)
        e.set_footer(text=db.public_id(report["id"]))
        return e

    async def create(self, interaction: discord.Interaction, draft: Draft):
        guild, reporter = interaction.guild, interaction.user
        if draft.reporter_tag not in await self.reporter_tags(guild.id, reporter.id):
            await interaction.followup.send(tu(interaction, "report_denied"), ephemeral=True)
            return
        config = await db.get_config(guild.id)
        forum = forum_map(guild, config).get(draft.target_tag)
        grants = await db.active_grants(guild.id, tag=draft.target_tag)
        ping = await self.pings(guild, draft.target_tag, grants) if forum else []
        nobody = forum is not None and not ping          # Forum, aber niemand zuständig: nicht RoE-konform
        unrepresented = forum is None or nobody
        if unrepresented:
            forum, ping = _channel(guild, config, "unrepresented"), []
        rid = await db.create_report(guild.id, reporter.id, draft.reporter_tag, draft.target_tag, draft.player,
                                     draft.rule, draft.description)
        report = await db.get_report(rid)
        now = dt.datetime.now(dt.timezone.utc)
        content = " ".join(f"<@{u}>" for u in ping) or None
        applied = [x for x in (find_tag(forum, "new"),) if x]
        files = [discord.File(io.BytesIO(data), filename=name) for name, data in draft.files]
        view = self.report_view(report, unrepresented)
        try:
            created = await forum.create_thread(
                name=thread_title(rid, draft, now), content=content, embed=self.starter_embed(report, reporter),
                files=files, applied_tags=applied, allowed_mentions=discord.AllowedMentions(
                    users=[discord.Object(u) for u in ping]), reason=f"401-Bot: {db.public_id(rid)}",
                **({"view": view} if view else {}))
        except discord.HTTPException as exc:
            log.warning("Meldung %s nicht postbar: %s", rid, exc)
            await db.set_report_status(rid, "failed", from_status=("open",))
            await interaction.followup.send(tu(interaction, "report_failed"), ephemeral=True)
            return
        thread = created.thread
        await db.update_report(rid, forum_id=forum.id, thread_id=thread.id, starter_id=created.message.id,
                               unrepresented=int(unrepresented))
        if self.sheet:
            await self.sheet.queue(sheets.REPORTS, [
                db.public_id(rid), now.strftime("%Y-%m-%d %H:%M"), draft.reporter_tag, f"{reporter.display_name} ({reporter.id})",
                draft.target_tag, draft.player, "no" if unrepresented else "yes", draft.rule, "open", ""])
        await self._log(guild, config, logs.embed(t("rlog_t_report"), logs.RED, [
            (t("rlog_f_id"), db.public_id(rid), True), (t("report_rule"), draft.rule, True),
            (t("rlog_f_where"), t("rlog_unrep_nobody") if nobody else t("rlog_unrepresented") if unrepresented
             else t("rlog_forum"), True),
            (t("report_f_player"), f"[{draft.target_tag}] {plain(draft.player)}", True),
            (t("report_f_by"), f"{reporter.mention} · [{draft.reporter_tag}]", True),
            (t("rlog_f_thread"), thread.mention, True)]))
        key = "report_done_nobody" if nobody else "report_done_unrep" if unrepresented else "report_done"
        reply = tu(interaction, key, id=db.public_id(rid), thread=thread.mention, days=self.unrepresented_days, tag=draft.target_tag)
        await interaction.followup.send(reply, ephemeral=True)

    def report_view(self, report: dict, unrepresented: bool) -> Optional[discord.ui.View]:
        """Buttons unter der Meldung (unrepresented: keine - dort gibt es keinen Abschluss)."""
        if unrepresented:
            return None
        view = discord.ui.View(timeout=None)
        view.add_item(ReportButton("progress", report["id"]))
        view.add_item(ReportButton("resolve", report["id"]))
        return view

    # ---------- Abschluss mit Zustimmung beider Seiten (Paket 5) ----------
    async def side_of(self, guild_id: int, user_id: int, report: dict) -> Optional[str]:
        """"reporter" oder "target", wenn die Person für diese Seite handeln darf (Diplomat/Admiral/Vize)."""
        tags = await self.reporter_tags(guild_id, user_id)
        if report["reporter_tag"] in tags:
            return "reporter"
        if report["target_tag"] in tags:
            return "target"
        return None

    def side_tag(self, report: dict, side: str) -> str:
        return report["reporter_tag"] if side == "reporter" else report["target_tag"]

    async def _usable(self, interaction: discord.Interaction, report_id: int) -> Optional[dict]:
        report = await db.get_report(report_id)
        if report is None or report["status"] not in ("open", "progress"):
            await interaction.response.send_message(tu(interaction, "report_closed"), ephemeral=True)
            return None
        return report

    async def _set_status_tag(self, thread: discord.Thread, key: str):
        forum = thread.parent
        if not isinstance(forum, discord.ForumChannel):
            return
        status_names = {n.casefold() for k, n in st.REPORT_TAGS.items() if k != "info"}
        tags = [x for x in thread.applied_tags if x.name.casefold() not in status_names]
        new = find_tag(forum, key)
        try:
            await thread.edit(applied_tags=(tags + [new] if new else tags)[:5])
        except discord.HTTPException as exc:
            log.warning("Tags von %s nicht änderbar: %s", thread.id, exc)

    async def _thread(self, guild: discord.Guild, report: dict) -> Optional[discord.Thread]:
        thread = guild.get_thread(report["thread_id"])
        if thread is None:
            try:
                thread = await guild.fetch_channel(report["thread_id"])
            except discord.HTTPException:
                return None
        return thread

    async def progress(self, interaction: discord.Interaction, report_id: int):
        report = await self._usable(interaction, report_id)
        if report is None:
            return
        if report["target_tag"] not in await self.reporter_tags(interaction.guild_id, interaction.user.id):
            await interaction.response.send_message(tu(interaction, "progress_denied", tag=report["target_tag"]), ephemeral=True)
            return
        if not await db.set_report_status(report_id, "progress", from_status=("open",)):
            await interaction.response.send_message(tu(interaction, "progress_already"), ephemeral=True)
            return
        await interaction.response.defer()
        await db.update_report(report_id, last_activity=time.time())
        thread = await self._thread(interaction.guild, report)
        if thread is not None:
            await self._set_status_tag(thread, "progress")
            await thread.send(t("progress_posted", tag=report["target_tag"], user=interaction.user.mention),
                              allowed_mentions=NONE_MENTIONS)
        if self.sheet:
            await self.sheet.queue_cells(sheets.REPORTS, db.public_id(report_id), {"Status": "under investigation"})

    async def request_close(self, interaction: discord.Interaction, report_id: int):
        report = await self._usable(interaction, report_id)
        if report is None:
            return
        side = await self.side_of(interaction.guild_id, interaction.user.id, report)
        if side is None:
            await interaction.response.send_message(
                tu(interaction, "resolve_denied", a=report["reporter_tag"], b=report["target_tag"]), ephemeral=True)
            return
        if await db.open_close_request(report_id):
            await interaction.response.send_message(tu(interaction, "resolve_pending"), ephemeral=True)
            return
        await interaction.response.send_modal(ResolveModal(self, report_id, lang_of(interaction.locale)))

    async def create_close(self, interaction: discord.Interaction, report_id: int, resolution: str):
        """Nach dem Formular: Rechte und Status erneut prüfen, dann die andere Seite fragen."""
        report = await db.get_report(report_id)
        if report is None or report["status"] not in ("open", "progress"):
            await interaction.followup.send(tu(interaction, "report_closed"), ephemeral=True)
            return
        side = await self.side_of(interaction.guild_id, interaction.user.id, report)
        if side is None:
            await interaction.followup.send(
                tu(interaction, "resolve_denied", a=report["reporter_tag"], b=report["target_tag"]), ephemeral=True)
            return
        request_id = await db.create_close_request(report_id, side, interaction.user.id, resolution)
        if request_id is None:
            await interaction.followup.send(tu(interaction, "resolve_pending"), ephemeral=True)
            return
        await db.update_report(report_id, last_activity=time.time())
        guild = interaction.guild
        other_tag = self.side_tag(report, other(side))
        ping = await self.pings(guild, other_tag, await db.active_grants(guild.id, tag=other_tag))
        view = discord.ui.View(timeout=None)
        view.add_item(CloseButton("agree", request_id))
        view.add_item(CloseButton("decline", request_id))
        thread = await self._thread(guild, report)
        message = await thread.send(
            t("resolve_asked", user=interaction.user.mention, tag=self.side_tag(report, side), other=other_tag,
              ping=" ".join(f"<@{u}>" for u in ping) or f"[{other_tag}]", reason=resolution),
            view=view, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
        await db.set_close_message(request_id, message.id)

    async def answer_close(self, interaction: discord.Interaction, act: str, request_id: int):
        request = await db.get_close_request(request_id)
        if request is None or request["state"] != "open":
            await interaction.response.send_message(tu(interaction, "resolve_answered"), ephemeral=True)
            return
        report = await self._usable(interaction, request["report_id"])
        if report is None:
            return
        denied = await self._answer_denied(interaction, request, report)
        if denied:
            await interaction.response.send_message(denied, ephemeral=True)
            return
        if act == "decline":
            await interaction.response.send_modal(DeclineModal(self, request_id, lang_of(interaction.locale)))
            return
        await interaction.response.defer()
        if not await db.decide_close_request(request_id, "agreed", interaction.user.id):
            await interaction.followup.send(tu(interaction, "resolve_answered"), ephemeral=True)
            return
        await self.resolve(interaction.guild, report, request, interaction.user, interaction.message)

    async def _answer_denied(self, interaction: discord.Interaction, request: dict, report: dict) -> Optional[str]:
        """Antworten darf nur die andere Seite - und nie die Person, die den Abschluss angefragt hat (auch wenn sie für
        beide Allianzen handeln darf)."""
        wanted = other(request["side"])
        if self.side_tag(report, wanted) not in await self.reporter_tags(interaction.guild_id, interaction.user.id):
            return tu(interaction, "resolve_other_side", tag=self.side_tag(report, wanted))
        if interaction.user.id == request["requested_by"]:
            return tu(interaction, "resolve_self")
        return None

    async def decline(self, interaction: discord.Interaction, request_id: int, reason: str):
        request = await db.get_close_request(request_id)          # Rechte beim Absenden erneut prüfen
        report = await db.get_report(request["report_id"]) if request else None
        if request is None or request["state"] != "open" or report is None or \
                report["status"] not in ("open", "progress"):
            await interaction.followup.send(tu(interaction, "resolve_answered"), ephemeral=True)
            return
        denied = await self._answer_denied(interaction, request, report)
        if denied:
            await interaction.followup.send(denied, ephemeral=True)
            return
        if not await db.decide_close_request(request_id, "declined", interaction.user.id, reason):
            await interaction.followup.send(tu(interaction, "resolve_answered"), ephemeral=True)
            return
        request = await db.get_close_request(request_id)
        await db.update_report(request["report_id"], last_activity=time.time())
        text = t("resolve_declined", user=interaction.user.mention) + (f" {plain(reason)}" if reason else "")
        if interaction.message is not None:
            try:
                await interaction.message.edit(content=interaction.message.content + "\n" + text, view=None,
                                               allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException:
                pass

    async def resolve(self, guild: discord.Guild, report: dict, request: dict, user: Optional[discord.abc.User],
                      message: Optional[discord.Message]):
        """Gelöst - mit Zustimmung (user) oder ohne Antwort der anderen Seite innerhalb der Frist (user None)."""
        if not await db.set_report_status(report["id"], "resolved", resolved_at=time.time()):
            return
        now = dt.datetime.now(dt.timezone.utc)
        silent = user is None
        other_tag = self.side_tag(report, other(request["side"]))
        days = self.setting("answer_days")
        proposed = request.get("resolution") or "not given"
        resolution = f"No answer (proposed: {proposed})" if silent else proposed
        if message is not None:
            note = t("resolve_no_answer") if silent else t("resolve_agreed", user=user.mention)
            try:
                await message.edit(content=message.content + "\n" + note, view=None, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException:
                pass
        thread = await self._thread(guild, report)
        if thread is not None:
            try:
                await thread.get_partial_message(report["starter_id"]).edit(view=None)
            except discord.HTTPException:
                pass
            text = t("resolved_silent", other=other_tag, days=days) if silent else \
                t("resolved_posted", a=report["reporter_tag"], b=report["target_tag"])
            await thread.send(text + "\n" + t("resolution_line", reason=resolution), allowed_mentions=NONE_MENTIONS)
            await self._set_status_tag(thread, "resolved")
            try:
                await thread.edit(archived=True, locked=True, reason=f"401-Bot: {db.public_id(report['id'])} resolved")
            except discord.HTTPException as exc:
                log.warning("Thread %s nicht archivierbar: %s", thread.id, exc)
        if self.sheet:
            await self.sheet.queue_cells(sheets.REPORTS, db.public_id(report["id"]), {
                "Status": "resolved (no answer)" if silent else "resolved", "Resolved on": now.strftime("%Y-%m-%d"),
                "Resolution": resolution})
        how = t("rlog_how_silent", other=other_tag, days=days) if silent else t("rlog_how_agreed")
        await self._log(guild, await db.get_config(guild.id), logs.embed(t("rlog_t_resolved"), logs.GREEN, [
            (t("rlog_f_id"), db.public_id(report["id"]), True),
            (t("rlog_f_sides"), f"[{report['reporter_tag']}] ↔ [{report['target_tag']}]", True),
            (t("rlog_f_thread"), thread.mention if thread else None, True), (t("rlog_f_how"), how, False),
            (t("rlog_f_resolution"), resolution, False)]))

    @property
    def unrepresented_days(self) -> int:
        return self.setting("unrepresented_days")

    def setting(self, key: str) -> int:
        """Frist aus dem Blatt Config (sonst Standardwert)."""
        default = next(d for k, d, *_ in sheets.SETTINGS.values() if k == key)
        return (self.sheet.settings if self.sheet else {}).get(key, default)

    async def _log(self, guild: discord.Guild, config: Dict[str, str], entry: discord.Embed):
        channel = _channel(guild, config, "log_reports")
        if channel is not None:
            try:
                await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("RoE-Log nicht beschreibbar: %s", exc)

    # ---------- Fristen und Aufräumen (stündlich) ----------
    @tasks.loop(hours=1)
    @loop_safe
    async def cleanup(self):
        try:
            await self.housekeeping()
        except Exception:  # noqa: BLE001 - nächste Stunde wieder
            log.exception("Aufräumen fehlgeschlagen")

    async def housekeeping(self, now: Optional[float] = None) -> Dict[str, int]:
        now = now or time.time()
        counts = {"unrepresented": await self.delete_expired(now)}
        counts |= await self.expire_requests(now)
        counts |= await self.close_inactive(now)
        counts["deleted"] = await self.delete_closed(now)
        return counts

    async def expire_requests(self, now: float) -> Dict[str, int]:
        """Abschluss-Anfragen ohne Antwort: Erinnerung NOTICE_DAYS vor der Frist, danach gelöst."""
        days, out = self.setting("answer_days"), {"reminded": 0, "silent": 0}
        for request in await db.open_close_requests():
            report = await db.get_report(request["report_id"])
            guild = self.bot.get_guild(report["guild_id"]) if report else None
            if guild is None or report["status"] not in ("open", "progress"):
                continue
            age = now - request["created_at"]
            thread = await self._thread(guild, report)
            if age >= days * DAY:
                if not await db.decide_close_request(request["id"], "no answer", self.bot.user.id):
                    continue
                message = None
                if thread is not None and request["message_id"]:
                    try:
                        message = await thread.fetch_message(request["message_id"])
                    except discord.HTTPException:
                        message = None
                await self.resolve(guild, report, request, None, message)
                out["silent"] += 1
            elif age >= max(days - NOTICE_DAYS, 1) * DAY and not request["reminded_at"] and thread is not None:
                other_tag = self.side_tag(report, other(request["side"]))
                ping = await self.pings(guild, other_tag, await db.active_grants(guild.id, tag=other_tag))
                left = max(1, round((days * DAY - age) / DAY))
                await thread.send(t("resolve_reminder", ping=" ".join(f"<@{u}>" for u in ping) or f"[{other_tag}]",
                                    other=other_tag, left=left),
                                  allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
                await db.set_reminded(request["id"], now)
                out["reminded"] += 1
        return out

    async def last_activity(self, thread: discord.Thread, report: dict) -> float:
        """Letzte Aktivität: Nachricht eines Menschen im Thread, Button-Klick oder Erstellung (Bot-Nachrichten zählen
        nicht, sonst würde die eigene Warnung die Frist verlängern)."""
        last = max(report["created_at"], report["last_activity"] or 0)
        try:
            async for message in thread.history(limit=30):
                if not message.author.bot:
                    return max(last, message.created_at.timestamp())
        except discord.HTTPException as exc:
            log.warning("Verlauf von %s nicht lesbar: %s", thread.id, exc)
        return last

    async def close_inactive(self, now: float) -> Dict[str, int]:
        days, out = self.setting("inactive_days"), {"warned": 0, "unsolved": 0}
        for report in await db.active_reports():
            guild = self.bot.get_guild(report["guild_id"])
            if guild is None or await db.open_close_request(report["id"]):
                continue                                   # offene Anfrage: dafür gilt die eigene Frist
            thread = await self._thread(guild, report)
            if thread is None:                             # Beitrag von Hand gelöscht
                await db.set_report_status(report["id"], "deleted", deleted_at=now)
                continue
            idle = now - await self.last_activity(thread, report)
            if idle >= days * DAY:
                await self.close_unsolved(guild, report, thread, days)
                out["unsolved"] += 1
            elif idle >= (days - NOTICE_DAYS) * DAY and (report["warned_at"] or 0) < now - idle:
                tags = (report["reporter_tag"], report["target_tag"])
                ping = []
                for tag in tags:
                    ping += await self.pings(guild, tag, await db.active_grants(guild.id, tag=tag))
                await thread.send(t("inactive_warning", days=round(idle / DAY), left=max(1, round(days - idle / DAY)),
                                    ping=" ".join(f"<@{u}>" for u in dict.fromkeys(ping))),
                                  allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
                await db.update_report(report["id"], warned_at=now)
                out["warned"] += 1
        return out

    async def close_unsolved(self, guild: discord.Guild, report: dict, thread: discord.Thread, days: int):
        if not await db.set_report_status(report["id"], "unsolved", resolved_at=time.time()):
            return
        request = await db.open_close_request(report["id"])
        if request is not None:
            await db.decide_close_request(request["id"], "closed", self.bot.user.id)
        try:
            await thread.get_partial_message(report["starter_id"]).edit(view=None)
        except discord.HTTPException:
            pass
        await thread.send(t("inactive_closed", days=days), allowed_mentions=NONE_MENTIONS)
        try:
            await thread.edit(archived=True, locked=True, reason=f"401-Bot: {db.public_id(report['id'])} inactive")
        except discord.HTTPException as exc:
            log.warning("Thread %s nicht archivierbar: %s", thread.id, exc)
        if self.sheet:
            await self.sheet.queue_cells(sheets.REPORTS, db.public_id(report["id"]),
                                         {"Status": f"unsolved (no activity for {days} days)",
                                          "Resolution": "Inactive"})
        await self._log(guild, await db.get_config(guild.id), logs.embed(t("rlog_t_unsolved"), logs.GREY, [
            (t("rlog_f_id"), db.public_id(report["id"]), True),
            (t("rlog_f_sides"), f"[{report['reporter_tag']}] ↔ [{report['target_tag']}]", True),
            (t("rlog_f_thread"), thread.mention, True), (t("vlog_f_reason"), t("rlog_why_inactive", days=days), False),
            (t("rlog_f_resolution"), "Inactive", False)]))

    async def delete_closed(self, now: float) -> int:
        """Gelöste/ungelöste Beiträge nach der Frist löschen - Sheet und Log behalten die Meldung."""
        days, count = self.setting("closed_delete_days"), 0
        for report in await db.closed_reports(now - days * DAY):
            guild = self.bot.get_guild(report["guild_id"])
            if guild is None:
                continue
            thread = await self._thread(guild, report)
            if thread is not None:
                try:
                    await thread.delete(reason=f"401-Bot: {db.public_id(report['id'])} closed {days} days ago")
                except discord.HTTPException as exc:
                    log.warning("Beitrag %s nicht löschbar: %s", report["id"], exc)
                    continue
                await self._log(guild, await db.get_config(guild.id), logs.embed(t("rlog_t_deleted"), logs.GREY, [
                    (t("rlog_f_id"), db.public_id(report["id"]), True),
                    (t("vlog_f_reason"), t("rlog_why_deleted", days=days), False)]))
            await db.update_report(report["id"], deleted_at=now)
            count += 1
            await asyncio.sleep(1)
        return count

    @cleanup.before_loop
    async def _before_cleanup(self):
        await self.bot.wait_until_ready()

    async def delete_expired(self, now: Optional[float] = None) -> int:
        now = now or time.time()
        count = 0
        for report in await db.expired_unrepresented(now - self.unrepresented_days * DAY):
            guild = self.bot.get_guild(report["guild_id"])
            if guild is None:
                continue
            thread = guild.get_thread(report["thread_id"]) if report["thread_id"] else None
            try:
                if thread is None and report["thread_id"]:
                    thread = await guild.fetch_channel(report["thread_id"])
                if thread is not None:
                    await thread.delete(reason=f"401-Bot: unrepresented report older than {self.unrepresented_days} days")
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                log.warning("Meldung %s nicht löschbar: %s", report["id"], exc)
                continue
            await db.set_report_status(report["id"], "deleted", from_status=("open",))
            if self.sheet:
                await self.sheet.queue_cells(sheets.REPORTS, db.public_id(report["id"]),
                                             {"Status": f"deleted after {self.unrepresented_days} days"})
            count += 1
            await asyncio.sleep(1)
        return count


async def setup(bot: commands.Bot):
    await bot.add_cog(ReportsCog(bot))
