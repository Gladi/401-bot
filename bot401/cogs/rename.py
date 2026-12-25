"""
401-Bot - Namensänderung und täglicher Abgleich mit stfc.pro (Paket 2c).

Button "Update name" (nur Verifizierte) -> Formular (Allianzkürzel optional, Spielname, Server nur für Gäste) ->
strenger Abgleich wie bei der Verifizierung (Kürzel muss existieren, Name in der Allianz; sonst Auswahl ähnlicher Namen;
ohne Kürzel Name frei) -> Nickname, Verknüpfung Discord-ID <-> Spieler-ID (nur aktueller Stand).
Täglich: Umbenennungen und Allianzwechsel verknüpfter Mitglieder nachziehen (abgerufen werden nur deren Allianzen und
die aus dem Sheet, mit Pausen; wer in keiner davon auftaucht, gilt nach zwei Läufen als ausgetreten);
bei Allianzwechsel oder Austritt die Rollen der alten Allianz entziehen. Zeigt stfc.pro einen anderen Admiral als das
Sheet, bekommen die Admins im Admin-Kanal einen Hinweis mit Button "Update sheet" (nie automatisch); ist ein
verknüpftes Mitglied Admiral einer Allianz, die noch nicht im Sheet steht, Hinweis mit "Register alliance". Beide
Buttons setzen auch die Discord-Rolle Admiral; leader_roles gleicht Admiral und Vice Admiral immer mit dem Sheet ab.
"""
import asyncio
import datetime as dt
import json
import logging
import re
import time
import unicodedata
from typing import Dict, Iterable, Optional

import discord
from discord.ext import commands, tasks

from bot401 import access, db, logs, names, reminders, sheets, stfc
from bot401 import settings as st
from bot401.cogs.setup import _channel, _role, admin_channel
from bot401.cogs.verify import MatchView, Submission, is_admin, lookup
from bot401.panels import HANDLERS
from bot401.texts import lang_of, t, tl
from bot401.util import MAX_UPLOAD_BYTES, SafeView, guarded, loop_safe

log = logging.getLogger("bot401.rename")

NONE_MENTIONS = discord.AllowedMentions.none()
PING_MENTIONS = discord.AllowedMentions(users=True, roles=True, everyone=False)
DAILY_AT = dt.time(4, 0, tzinfo=dt.timezone.utc)
PAUSE_SECONDS = 3                 # zwischen zwei Abrufen von stfc.pro
MISSING_HOURS = 20                # erst beim zweiten täglichen Lauf ohne Treffer gilt jemand als ausgetreten
LEADER_STABLE_MINUTES = 2880       # 5.2: Führungswechsel erst nach so langer Stabilität (Urlaubsvertretung)
LEADER_STABLE_AFTER = LEADER_STABLE_MINUTES * 60
ROE_LOOPHOLE_DAYS = 21             # 5.3: Name/Kürzel UND Führung innerhalb dieser Tage (beide Richtungen)
SIMILAR_MIN_LEN = 4                # 5.1: kürzester vereinheitlichter Name für „alter im neuen / neuer im alten“
C1_REMIND_STEPS = (2880, 4320)     # 5.1: Erinnerungen an die Karte „Request RoE / No RoE needed“ (Minuten) ...
C1_REMIND_EVERY = 1440             # ... danach täglich, immer mit Admin-Ping
LINK_PING_EVERY = 1440             # 5.2: Ping an die Commodores, solange der neue Admiral unverknüpft ist ...
LINK_PINGS_BEFORE_ADMIN = 7        # ... nach 7 Pings eine Admin-Note ...
LINK_PING_WEEKLY = 10080           # ... danach wöchentlich
ROE_REMIND_FIRST = 2880            # 5.3: RoE pending - erste Erinnerung (Minuten) ...
ROE_REMIND_EVERY = 1440            # ... dann täglich an Admiral + Commodores ...
ROE_ADMIN_FROM = 3                 # ... ab der 3. Erinnerung auch die Admins ...
ROE_ADMIN_EVERY = 4320             # ... aber Admin-Pings nur alle 4320 Min
ROE_REVOKE_CARD_AFTER = 10080      # 5.3: danach Admin-Karte „Revoke eligibility / Extend“
ROLES_SITE = "401.gladi.de"
# Schalter 2 (c1/c2/c3): aus = Umbenennungen verfolgter Allianzen, Führungswechsel und RoE-Vorbehalt nur erkennen und
# einmal melden. Seit Paket 5 an (umbenennen, Führung wechseln, RoE-Vorbehalt mit Erinnerungen und Admin-Karten).
AUTO_ALLIANCE_ACTIONS = True


def norm_name(text: Optional[str]) -> str:
    """5.1: Name vereinheitlichen - Akzente weg, Groß/klein egal, nur Buchstaben und Ziffern."""
    raw = unicodedata.normalize("NFKD", text or "")
    return re.sub(r"[^0-9a-z]", "", "".join(c for c in raw if not unicodedata.combining(c)).casefold())


def similar_rename(old_tag: str, new_tag: str, old_name: Optional[str], new_name: Optional[str]) -> bool:
    """5.1 [N/A]: ähnlich, wenn das Kürzel exakt gleich bleibt ODER der alte Name im neuen bzw. der neue im alten
    steht (nach Vereinheitlichen, der kürzere mit mindestens SIMILAR_MIN_LEN Zeichen)."""
    if (old_tag or "").upper() == (new_tag or "").upper():
        return True
    a, b = norm_name(old_name), norm_name(new_name)
    short, long_ = sorted((a, b), key=len)
    return len(short) >= SIMILAR_MIN_LEN and short in long_


def is_home(member_row: dict) -> bool:
    return member_row["tag"] is not None and member_row["server"] in (None, stfc.HOME_SERVER)


def server_of(player: stfc.Player) -> Optional[int]:
    """Server wie in der DB: None für 401 (oder unbekannt), sonst die Nummer."""
    return player.server if player.server and player.server != stfc.HOME_SERVER else None


def name_entry(kind: str, member: discord.abc.User, old: str, new: str, revoked=()) -> discord.Embed:
    """Eintrag im Verification-Log für Namens-/Allianzänderungen (gleicher Aufbau wie die Verifizierung).
    kind: button / ingame / moved / left"""
    title, color, source = {"button": ("nlog_t_updated", logs.BLUE, "nlog_s_button"),
                            "ingame": ("nlog_t_updated", logs.BLUE, "nlog_s_daily"),
                            "moved": ("nlog_t_moved", logs.ORANGE, "nlog_s_daily"),
                            "left": ("nlog_t_left", logs.GREY, "nlog_s_daily")}[kind]
    removed = ", ".join(f"{g['role'].title()} [{g['tag']}]" for g in revoked)
    return logs.embed(t(title), color, [
        (t("nlog_f_member"), member.mention, True), (t("nlog_f_old"), f"`{old}`", True), (t("nlog_f_new"), f"`{new}`", True),
        (t("nlog_f_source"), t(source), True), (t("nlog_f_removed"), removed, False)])


class NameModal(discord.ui.Modal):
    def __init__(self, cog: "RenameCog", draft: dict, lang: str = "en"):
        super().__init__(title=tl(lang, "rename_title"), timeout=900)
        self.cog, self.lang = cog, lang
        self.tag = discord.ui.TextInput(required=False, max_length=8, default=draft.get("tag"))
        self.name = discord.ui.TextInput(required=True, max_length=32, default=draft.get("name"))
        self.server = discord.ui.TextInput(required=False, max_length=6, default=draft.get("server"))
        lang = self.lang
        self.add_item(discord.ui.Label(text=tl(lang, "verify_tag"), description=tl(lang, "verify_tag_hint"),
                                       component=self.tag))
        self.add_item(discord.ui.Label(text=tl(lang, "verify_name"), description=tl(lang, "verify_name_hint"),
                                       component=self.name))
        self.add_item(discord.ui.Label(text=tl(lang, "verify_server"), description=tl(lang, "verify_server_hint"),
                                       component=self.server))

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.cog.is_verified(interaction):                   # beim Absenden erneut prüfen
            return
        try:
            tag, name = names.clean_tag(self.tag.value), names.clean_name(self.name.value)
            server = names.clean_server(self.server.value)
        except ValueError:
            await interaction.response.send_message(tl(self.lang, "verify_bad_input"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        sub = Submission(server, tag, name, b"", "", lang=self.lang)
        problem = await lookup(self.cog.pro, sub)
        if problem or sub.stfc == "unavailable":       # ohne Abgleich nur über eine manuelle Prüfung (Ticket)
            text = (problem or tl(self.lang, "rename_unavailable")) + "\n" + tl(self.lang, "rename_manual_hint")
            await interaction.followup.send(text, ephemeral=True, view=ProblemView(self.cog, interaction.user.id, sub))
            return
        await self.cog.apply(interaction, sub)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Namensänderung fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tl(self.lang, "error"), ephemeral=True)


class ProblemView(MatchView):
    """Name nicht (noch nicht) auf stfc.pro: ähnliche Namen zur Auswahl und/oder "Request manual check"."""

    def __init__(self, cog: "RenameCog", user_id: int, sub: Submission):
        super().__init__(user_id, sub, cog.apply)
        if not sub.hints:
            self.clear_items()
        self.cog = cog
        button = discord.ui.Button(label=tl(sub.lang, "btn_manual_check"), emoji="🔎",
                                   style=discord.ButtonStyle.secondary)
        button.callback = self.manual
        self.add_item(button)

    async def manual(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ShotModal(self.cog, self.sub))
        self.stop()


class ShotModal(discord.ui.Modal):
    """Screenshot für die manuelle Prüfung einer Namensänderung."""

    def __init__(self, cog: "RenameCog", sub: Submission):
        super().__init__(title=tl(sub.lang, "rename_manual_title"), timeout=900)
        self.cog, self.sub = cog, sub
        self.shot = discord.ui.FileUpload(required=True, min_values=1, max_values=1)
        self.add_item(discord.ui.Label(text=tl(sub.lang, "verify_shot"), description=tl(sub.lang, "rename_manual_shot_hint"),
                                       component=self.shot))

    async def on_submit(self, interaction: discord.Interaction):
        if not await self.cog.is_verified(interaction):
            return
        files = list(self.shot.values or [])
        if not files or not (files[0].content_type or "").startswith("image/"):
            await interaction.response.send_message(tl(self.sub.lang, "verify_no_shot"), ephemeral=True)
            return
        if files[0].size > MAX_UPLOAD_BYTES:
            await interaction.response.send_message(tl(self.sub.lang, "shot_too_big"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        verify = interaction.client.get_cog("VerifyCog")
        if await db.open_verification(interaction.guild_id, interaction.user.id):
            await interaction.followup.send(tl(self.sub.lang, "rename_ticket_pending"), ephemeral=True)
            return
        self.sub.shot, self.sub.shot_name = await files[0].read(), files[0].filename
        self.sub.player = None                       # nicht bestätigt - die Prüfung macht ein Mensch
        await verify.open_ticket(interaction, self.sub, kind="name")

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Manuelle Prüfung fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tl(self.sub.lang, "error"), ephemeral=True)


class PronounView(SafeView):
    """Pronomen hinter dem Namen (feste Liste, To-do 4) - nur für die Person, die geklickt hat."""

    def __init__(self, cog: "RenameCog", user_id: int, current: Optional[str], lang: str = "en"):
        super().__init__(timeout=300)
        self.cog, self.user_id, self.lang = cog, user_id, lang
        options = [discord.SelectOption(label=p, value=p, default=p == current) for p in names.PRONOUNS]
        options.append(discord.SelectOption(label=tl(lang, "pronouns_none"), value="none", default=current is None))
        select = discord.ui.Select(placeholder=tl(lang, "pronouns_placeholder"), options=options)
        select.callback = self.pick
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def pick(self, interaction: discord.Interaction):
        await self.cog.set_pronouns(interaction, interaction.data["values"][0], self.lang)
        self.stop()


class AdmiralButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"b401:admiral:(?P<act>update|register):(?P<tag>[^:]{1,6}):(?P<pid>\d+):(?P<uid>\d+)"):
    def __init__(self, act: str, tag: str, player_id: int, user_id: int):
        label = t("btn_update_sheet" if act == "update" else "btn_register_alliance")
        super().__init__(discord.ui.Button(label=label, emoji="📝", style=discord.ButtonStyle.primary,
                                           custom_id=f"b401:admiral:{act}:{tag}:{player_id}:{user_id}"))
        self.act, self.tag, self.player_id, self.user_id = act, tag, player_id, user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], match["tag"], int(match["pid"]), int(match["uid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("RenameCog").update_admiral(interaction, self.act, self.tag, self.player_id,
                                                                     self.user_id)


def _button_count(message) -> int:
    """Anzahl der Knöpfe/Komponenten einer Nachricht (Review R16 M1)."""
    try:
        return sum(len(getattr(row, "children", None) or ()) for row in message.components or ())
    except TypeError:
        return 0


class ApplyRenameButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:rename:apply:(?P<sid>\d+)"):
    """X19 [N]: Umbenennung bei Schalter 2 aus von Hand übernehmen - nur bei gleicher Führung (sonst wie Paket 5)."""

    def __init__(self, stfc_id: int, label: str = ""):
        super().__init__(discord.ui.Button(label=(label or t("btn_apply_rename"))[:80], emoji="✏️",
                                           style=discord.ButtonStyle.primary,
                                           custom_id=f"b401:rename:apply:{stfc_id}"))
        self.stfc_id = stfc_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["sid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("RenameCog").apply_rename_click(interaction, self.stfc_id)


class RemoveLeaderButton(discord.ui.DynamicItem[discord.ui.Button],
                         template=r"b401:sheetrm:(?P<tag>[^:]{1,6}):(?P<uid>\d+)"):
    def __init__(self, tag: str, user_id: int):
        super().__init__(discord.ui.Button(label=t("btn_remove_leader"), emoji="🗑️", style=discord.ButtonStyle.danger,
                                           custom_id=f"b401:sheetrm:{tag}:{user_id}"))
        self.tag, self.user_id = tag, user_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["tag"], int(match["uid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("RenameCog").remove_leader(interaction, self.tag, self.user_id)


class RoeCardButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"b401:roecard:(?P<act>request|none|revoke|extend):(?P<cid>\d+)"):
    """5.1 „Request RoE / No RoE needed“ und 5.3 „Revoke eligibility / Extend“ (Admin-Karten im Register)."""
    LABELS = {"request": ("roe_btn_request", discord.ButtonStyle.primary),
              "none": ("roe_btn_none", discord.ButtonStyle.secondary),
              "revoke": ("roe_btn_revoke", discord.ButtonStyle.danger),
              "extend": ("roe_btn_extend", discord.ButtonStyle.secondary)}

    def __init__(self, act: str, card_id: int):
        key, style = self.LABELS[act]
        super().__init__(discord.ui.Button(label=t(key)[:80], style=style, custom_id=f"b401:roecard:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("RenameCog").roe_card_click(interaction, self.card_id, self.act)


def _reminder_target(bot, rem: dict):
    cog, guild = bot.get_cog("RenameCog"), bot.get_guild(rem["guild_id"])
    return (cog, guild) if cog is not None and guild is not None else (None, None)


@reminders.register("roe_pending")
async def _roe_pending_reminder(bot, rem: dict, step: int):
    cog, guild = _reminder_target(bot, rem)
    if cog is not None:
        await cog.roe_pending_reminder(guild, rem, step)


@reminders.register("roe_revoke_card")
async def _roe_revoke_card_reminder(bot, rem: dict, step: int):
    cog, guild = _reminder_target(bot, rem)
    if cog is not None:
        await cog.open_revoke_card(guild, rem["ref"])


@reminders.register("roe_rename_card")
async def _roe_rename_card_reminder(bot, rem: dict, step: int):
    cog, guild = _reminder_target(bot, rem)
    if cog is not None:
        await cog.rename_card_reminder(guild, rem, step)


@reminders.register("admiral_link")
async def _admiral_link_reminder(bot, rem: dict, step: int):
    cog, guild = _reminder_target(bot, rem)
    if cog is not None:
        await cog.link_reminder(guild, rem, step)


class RenameCog(commands.Cog):
    # Offene Produktentscheidung (Nutzer R50):
    # True  = alter Admiral verliert sofort Admiral & allianzgebundene Rollen, auch wenn der neue noch unverknüpft ist
    # False = alter Admiral bleibt vorerst im Amt, bis der neue Admiral auf Discord verknüpft ist (Einzeiler-Umschaltung)
    STRIP_OLD_ADMIRAL_IF_UNLINKED = True

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.pro = stfc.StfcPro()

    async def cog_load(self):
        HANDLERS["name"] = self.open_form
        HANDLERS["name:pronouns"] = self.open_pronouns
        self.bot.add_dynamic_items(AdmiralButton, RemoveLeaderButton, ApplyRenameButton, RoeCardButton)
        self.daily.start()

    async def cog_unload(self):
        HANDLERS.pop("name", None)
        HANDLERS.pop("name:pronouns", None)
        self.daily.cancel()
        await self.pro.close()

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    @property
    def roles(self):
        return self.bot.get_cog("RolesCog")

    # ---------- Formular ----------
    async def is_verified(self, interaction: discord.Interaction) -> bool:
        """Nur Verifizierte - sonst Hinweis auf die Verifizierung."""
        config = await db.get_config(interaction.guild_id)
        verified = _role(interaction.guild, config, "verified")
        if verified is not None and verified in interaction.user.roles:
            return True
        channel = _channel(interaction.guild, config, "verification")
        await interaction.response.send_message(
            tl(lang_of(interaction.locale), "rename_verify_first", channel=channel.mention if channel else "#verification"),
            ephemeral=True)
        return False

    async def open_form(self, interaction: discord.Interaction):
        if not await self.is_verified(interaction):
            return
        row = await db.get_member(interaction.guild_id, interaction.user.id) or {}
        draft = {"tag": row.get("tag") or "", "name": row.get("name") or "",
                 "server": str(row["server"]) if row.get("server") else ""}
        await interaction.response.send_modal(NameModal(self, draft, lang_of(interaction.locale)))

    async def apply(self, interaction: discord.Interaction, sub: Submission):
        """Nickname setzen, Verknüpfung speichern, bei Allianzwechsel Rollen der alten Allianz entziehen."""
        guild, member = interaction.guild, interaction.user
        config = await db.get_config(guild.id)
        linked = await db.get_member(guild.id, member.id) or {}
        nick = names.nickname(sub.server, sub.tag, sub.game_name, linked.get("pronouns"))
        before = member.display_name
        try:
            if member.display_name != nick:
                await member.edit(nick=nick, reason="401-Bot: name update")
        except discord.Forbidden:
            await interaction.followup.send(tl(sub.lang, "approved_nick_failed", nick=nick), ephemeral=True)
            return
        await db.save_member(guild.id, member.id, sub.server, sub.tag, sub.game_name,
                             sub.player.player_id if sub.player else None)
        keep = sub.tag if not sub.guest else None
        revoked = await self.roles.revoke_except(guild, member.id, keep, "alliance change") if self.roles else []
        if self.roles is not None:                        # anderer Server <-> 401: Guest/Member tauschen
            await self.roles.set_guest(guild, member.id, sub.guest, sub.tag, member)
        await self._log(guild, config, "log_verification", name_entry("button", member, before, nick, revoked))
        await self.leader_left(guild, member, keep)       # gleicht auch Admiral/Vice Admiral mit dem Sheet ab
        await self.resolve_pending_admiral_links(guild)
        reply = tl(sub.lang, "rename_done", nick=nick)
        if revoked:
            reply += "\n" + tl(sub.lang, "rename_revoked", tags=", ".join(sorted({g["tag"] for g in revoked})))
        await interaction.followup.send(reply, ephemeral=True)

    # ---------- Pronomen (To-do 4) ----------
    async def open_pronouns(self, interaction: discord.Interaction):
        if not await self.is_verified(interaction):
            return
        lang = lang_of(interaction.locale)
        row = await db.get_member(interaction.guild_id, interaction.user.id)
        if row is None:
            await interaction.response.send_message(tl(lang, "pronouns_not_linked"), ephemeral=True)
            return
        await interaction.response.send_message(tl(lang, "pronouns_pick"), ephemeral=True,
                                                view=PronounView(self, interaction.user.id, row.get("pronouns"), lang))

    async def set_pronouns(self, interaction: discord.Interaction, value: str, lang: str = "en"):
        """Speichern und den Nickname sofort anpassen; passt er mit Pronomen nicht in 32 Zeichen, bleiben sie
        gespeichert (sie erscheinen, sobald der Name kurz genug ist) und die Person bekommt einen Hinweis."""
        await interaction.response.defer()
        guild, member = interaction.guild, interaction.user
        pronouns = value if value in names.PRONOUNS else None
        row = await db.get_member(guild.id, member.id)
        if row is None or not await db.set_pronouns(guild.id, member.id, pronouns):
            await interaction.edit_original_response(content=tl(lang, "pronouns_not_linked"), view=None)
            return
        nick, before = names.nickname(row["server"], row["tag"], row["name"], pronouns), member.display_name
        if before != nick:
            try:
                await member.edit(nick=nick, reason="401-Bot: pronouns")
            except discord.Forbidden:
                await interaction.edit_original_response(content=tl(lang, "approved_nick_failed", nick=nick), view=None)
                return
            await self._log(guild, await db.get_config(guild.id), "log_verification",
                            name_entry("button", member, before, nick))
        text = tl(lang, "rename_done", nick=nick)
        if pronouns and not names.pronouns_fit(row["server"], row["tag"], row["name"], pronouns):
            text += "\n" + tl(lang, "pronouns_too_long")
        await interaction.edit_original_response(content=text, view=None)

    # ---------- täglicher Abgleich ----------
    @tasks.loop(time=DAILY_AT)
    @loop_safe
    async def daily(self):
        for guild in self.bot.guilds:
            try:
                await self.check_alliance_changes(guild)
                await self.reconcile(guild)
                await self.check_leadership_changes(guild)
                await self.resolve_pending_admiral_links(guild)
                await self.check_admirals(guild)
            except Exception:  # noqa: BLE001 - morgen wieder
                log.exception("Täglicher Abgleich fehlgeschlagen")

    # ---------- botweite Allianz-Umbenennung (Paketserie c1) ----------
    async def _report_rename_conflict(self, guild: discord.Guild, stfc_id: Optional[int], old_tag: str, new_tag: str,
                                      new_name: str, ring_swap: bool = False):
        """Meldet ein belegtes Ziel-Kürzel / Ringtausch genau EINMAL je Konflikt an die Admins (kein täglicher Spam)."""
        key = f"rename_conflict:{stfc_id if stfc_id is not None else old_tag}"
        sig = f"{old_tag}->{new_tag}"
        state = await db.get_state()
        if state.get(key) == sig:
            return
        await db.set_state(**{key: sig})
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return
        kind_note = " (possible ring swap between two alliances)" if ring_swap else ""
        card = logs.embed(t("rename_conflict_t"), logs.ORANGE, [
            (t("rlog_f_alliance"), f"[{old_tag}] → [{new_tag}]", True),
        ], description=t("rename_conflict_log", old=old_tag, new=new_tag, name=new_name or new_tag,
                       kind_note=kind_note))
        try:
            await channel.send(embed=card, allowed_mentions=NONE_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Admin-Log für Rename-Konflikt nicht beschreibbar: %s", exc)

    async def _report_once(self, guild: discord.Guild, key: str, sig: str, title_key: str, text_key: str,
                           view: Optional[discord.ui.View] = None, **kw):
        """Meldung bei ausgeschaltetem Schalter 2: genau einmal je Signatur ins Admin-Log (kein täglicher Spam)."""
        state = await db.get_state()
        if state.get(key) == sig:
            return
        await db.set_state(**{key: sig})
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return
        card = logs.embed(t(title_key), logs.ORANGE, [], description=t(text_key, **kw))
        extra = {"view": view} if view is not None else {}
        try:
            await channel.send(embed=card, allowed_mentions=NONE_MENTIONS, **extra)
        except discord.HTTPException as exc:
            log.warning("Admin-Log (Schalter 2) nicht beschreibbar: %s", exc)

    async def rename_alliance(self, guild: discord.Guild, stfc_id: Optional[int], old_tag: str, new_tag: str,
                              new_name: str, reason: str = "rename", ring_swap: bool = False) -> bool:
        """Allianz botweit umbenennen (Kürzel- oder reine Namensänderung): atomarer DB-Rewrite, SheetCog.alliances
        im Speicher, Discord-Nicknames (Pronomen bleiben erhalten), RoE-Forum umbenennen & sortieren, Admin-Log."""
        res = await db.rename_alliance(guild.id, stfc_id, old_tag, new_tag, new_name, reason=reason)
        if not res.get("ok"):
            log.warning("Allianz-Umbenennung [%s] -> [%s] übersprungen: %s", old_tag, new_tag, res.get("error"))
            if res.get("error") == "target_exists":
                await self._report_rename_conflict(guild, stfc_id, old_tag, new_tag, new_name, ring_swap=ring_swap)
            return False
        if self.sheet is not None and old_tag in self.sheet.alliances:
            old_entry = self.sheet.alliances.pop(old_tag)
            self.sheet.alliances[new_tag] = sheets.Alliance(
                new_name or old_entry.name, new_tag,
                old_entry.admiral_name, old_entry.admiral_id,
                old_entry.deputy_name, old_entry.deputy_id,
            )
        config = await db.get_config(guild.id)
        if old_tag == new_tag:
            if reason == "rename":
                channel = admin_channel(guild, config)
                if channel is not None:
                    card = logs.embed(t("rename_alliance_t"), logs.BLUE, [
                        (t("rlog_f_alliance"), f"[{new_tag}]", True),
                    ], description=t("rename_name_only_log", tag=new_tag, name=new_name or new_tag))
                    try:
                        await channel.send(embed=card, allowed_mentions=NONE_MENTIONS)
                    except discord.HTTPException as exc:
                        log.warning("Admin-Log für Namensänderung nicht beschreibbar: %s", exc)
            return True
        updated_nicks = 0
        for row in await db.list_members(guild.id):
            if row.get("tag") != new_tag:
                continue
            member = guild.get_member(row["user_id"])
            if member is None:
                continue
            nick = names.nickname(row["server"], new_tag, row["name"], row.get("pronouns"))
            if member.display_name != nick:
                try:
                    await member.edit(nick=nick, reason=f"401-Bot: alliance renamed [{old_tag}] -> [{new_tag}]")
                    updated_nicks += 1
                except discord.HTTPException as exc:
                    log.warning("Nickname von %s nach Allianz-Umbenennung nicht änderbar: %s", member.id, exc)
        forum_note = ""
        if reason != "rename_and_leader" and old_tag != new_tag:
            from bot401.cogs import roe as roe_mod
            conf = await db.get_confirmation(guild.id, new_tag)
            forum = guild.get_channel(conf["forum_id"]) if conf and conf.get("forum_id") else None
            if forum is None:
                forum = roe_mod.forum_map(guild, config).get(old_tag)
            if forum is not None:
                target_name = roe_mod.forum_name(new_tag)
                try:
                    if forum.name != target_name:
                        await forum.edit(name=target_name,
                                         reason=f"401-Bot: alliance renamed [{old_tag}] -> [{new_tag}]")
                    forums = roe_mod.forum_map(guild, config)
                    forums.pop(new_tag, None)
                    await roe_mod.place_forum(forum, new_tag, forums)
                except discord.HTTPException as exc:
                    log.warning("RoE-Forum von [%s] nicht umbenennbar: %s", old_tag, exc)
                    forum_note = t("rename_forum_failed", reason=f"{type(exc).__name__}: {exc}"[:120])
        if reason == "rename":
            channel = admin_channel(guild, config)
            if channel is not None:
                roe_note = "; RoE confirmation remains valid" if res.get("had_roe") else ""
                sheet_note = ", sheet queued" if res.get("in_sheet") else ""
                card = logs.embed(t("rename_alliance_t"), logs.BLUE, [
                    (t("rlog_f_alliance"), f"[{old_tag}] → [{new_tag}]", True),
                ], description=t("rename_alliance_log", old=old_tag, new=new_tag, name=new_name or new_tag,
                               roe_note=roe_note, members=updated_nicks, sheet_note=sheet_note, forum_note=forum_note))
                try:
                    await channel.send(embed=card, allowed_mentions=NONE_MENTIONS)
                except discord.HTTPException as exc:
                    log.warning("Admin-Log für Allianz-Umbenennung nicht beschreibbar: %s", exc)
        return True

    async def apply_rename_now(self, guild: discord.Guild, stfc_id: int, now: Optional[float] = None) -> dict:
        """X19 [N]: eine gemeldete Umbenennung (Schalter 2 aus) sofort botweit übernehmen - wie der automatische Weg
        mit reason „rename“, aber nur bei gleicher Führung (Admiral gleich, kein Führungswechsel in 30 Tagen); sonst
        bleibt es beim Melden (Paket 5). -> {"key": Textschlüssel, "old": ..., "new": ...}."""
        now = now if now is not None else time.time()
        live = await self.pro.alliances(stale_ok=False)
        if live is None:
            return {"key": "rename_now_down"}
        live_by_id = {i.alliance_id: i for i in live.values() if i.alliance_id}
        info = live_by_id.get(stfc_id)
        stored = {row["stfc_id"]: row for row in await db.all_alliance_identities()}
        prev = stored.get(stfc_id)
        if info is None or prev is None:
            return {"key": "rename_now_gone"}
        old_tag = prev.get("applied_tag") or prev["tag"]
        old_name = prev.get("applied_name") or prev["name"]
        res = {"old": old_tag, "new": info.tag}
        if info.tag == old_tag and (not info.name or info.name == old_name):
            draft_cog = self.bot.get_cog("DraftCog")       # schon übernommen (z. B. über die Meldung): Karte prüfen
            if draft_cog is not None:
                await draft_cog.recheck_tag_conflicts(guild)
            return dict(res, key="rename_now_same")
        players = await self.pro.players(stfc_id, max_age=3600, stale_ok=False)
        if players is None:
            return dict(res, key="rename_now_down")
        admiral = next((p for p in players.values() if p.rank.casefold() == "admiral"), None)
        same_leader = (prev.get("admiral_player_id") is None or admiral is None
                       or prev["admiral_player_id"] == admiral.player_id)
        # Review R16 N1 (Opus): Admiral nicht vergleichbar (unbekannt oder auf stfc.pro nicht zu sehen) - wie der
        # automatische Weg übernehmen, aber im Ergebnis und im Admin-Log sagen, dass die Führung nicht geprüft ist
        res["leader_unknown"] = prev.get("admiral_player_id") is None or admiral is None
        last_lc = prev.get("last_leader_change_at")
        if not same_leader or (last_lc is not None and now - last_lc < ROE_LOOPHOLE_DAYS * 86400):
            return dict(res, key="rename_now_leader")
        ring_swap = any(oid != stfc_id and (o.get("applied_tag") or o["tag"]) == info.tag
                        and oid in live_by_id and live_by_id[oid].tag != info.tag for oid, o in stored.items())
        ok = await self.rename_alliance(guild, stfc_id, old_tag, info.tag, info.name, reason="rename",
                                        ring_swap=ring_swap)
        if ok:
            draft_cog = self.bot.get_cog("DraftCog")       # Y7b: angehaltener Start prüft das Kürzel erneut
            if draft_cog is not None:
                await draft_cog.recheck_tag_conflicts(guild)
        return dict(res, key="rename_now_done" if ok else "rename_now_failed")

    async def apply_rename_click(self, interaction: discord.Interaction, stfc_id: int):
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        res = await self.apply_rename_now(interaction.guild, stfc_id)
        unknown = t("rename_now_leader_unknown") if res["key"] == "rename_now_done" and res.get("leader_unknown") else ""
        await interaction.followup.send(t(res["key"], old=res.get("old", "?"), new=res.get("new", "?")) + unknown,
                                        ephemeral=True)
        # Review R16 M1 (Sonnet): nur eine Meldung mit genau diesem Knopf verliert ihn - Konflikt-Karte und
        # Überwachungsmeldung behalten ihre übrigen Knöpfe (die Karte schließt recheck_tag_conflicts)
        if res["key"] in ("rename_now_done", "rename_now_same") and interaction.message is not None \
                and _button_count(interaction.message) <= 1:
            try:
                await interaction.message.edit(view=None)
            except discord.HTTPException:
                pass
        if res["key"] == "rename_now_done":
            channel = admin_channel(interaction.guild, await db.get_config(interaction.guild_id))
            if channel is not None:
                try:
                    await channel.send(embed=logs.embed(t("rename_alliance_t"), logs.BLUE, [], description=t(
                        "rename_now_log", user=interaction.user.mention, old=res["old"], new=res["new"]) + unknown),
                        allowed_mentions=NONE_MENTIONS)
                except discord.HTTPException as exc:
                    log.warning("Admin-Log (Apply rename now) nicht beschreibbar: %s", exc)

    async def _tracked_tags(self, guild: discord.Guild, sheet_tags: set) -> set:
        """Alle Kürzel, für die der Bot zuständig ist: Sheet, verknüpfte Mitglieder, RoE, Rollenvergaben, laufender Draft."""
        tracked = set(sheet_tags)
        tracked |= {r["tag"] for r in await db.list_members(guild.id) if r.get("tag")}
        tracked |= set(await db.confirmed_tags(guild.id))
        tracked |= set(await db.pending_roe_tags(guild.id))
        tracked |= {g["tag"] for g in await db.active_grants(guild.id)}
        cur_draft = await db.current_draft(guild.id)
        if cur_draft is not None:
            tracked |= {s["tag"] for s in await db.draft_slots(cur_draft["id"])}
            for k in ("qoda_a", "qoda_b"):
                if cur_draft.get(k):
                    tracked.add(cur_draft[k])
        return tracked

    async def check_alliance_changes(self, guild: discord.Guild, now: Optional[float] = None) -> int:
        """Vergleicht stfc.pro-Allianz-IDs mit dem zuletzt umgesetzten Stand (applied_tag/applied_name in
        alliance_identities). Nur verfolgte Allianzen (Sheet/Discord/RoE/Grants/Draft) lösen volle Umbenennung und
        stfc.pro-Spielerabrufe aus; fremde Allianzen werden still nachgezogen (außer bei Konflikt mit einem Sheet-Kürzel)."""
        now = now if now is not None else time.time()
        live = await self.pro.alliances(stale_ok=False)
        if live is None:
            return 0
        live_by_id = {info.alliance_id: info for info in live.values() if info.alliance_id}
        stored = {row["stfc_id"]: row for row in await db.all_alliance_identities()}
        sheet_tags = set(self.sheet.alliances) if self.sheet else {r[0] for r in await db.load_alliances()}
        tracked = await self._tracked_tags(guild, sheet_tags)
        renamed = 0
        for stfc_id, prev in stored.items():
            info = live_by_id.get(stfc_id)
            if info is None:
                continue
            applied_tag = prev.get("applied_tag") or prev["tag"]
            applied_name = prev.get("applied_name") or prev["name"]
            if applied_tag not in tracked:
                if info.tag != applied_tag:
                    if info.tag in sheet_tags:
                        await self._report_rename_conflict(guild, stfc_id, applied_tag, info.tag, info.name,
                                                           ring_swap=False)
                    else:
                        await db.sync_identity_applied(stfc_id, info.tag, info.name)
                continue
            if not AUTO_ALLIANCE_ACTIONS:
                if info.tag != applied_tag or (info.name and info.name != applied_name and applied_tag in sheet_tags):
                    view = discord.ui.View(timeout=None)              # X19 [N]: von Hand übernehmen
                    view.add_item(ApplyRenameButton(stfc_id))
                    await self._report_once(guild, f"rename_seen:{stfc_id}", f"{info.tag}|{info.name}",
                                            "rename_seen_t", "rename_seen_log", view=view, old=applied_tag,
                                            new=info.tag, name=info.name or info.tag,
                                            old_name=applied_name or applied_tag)
                continue
            if info.tag == applied_tag:
                if info.name and info.name != applied_name and applied_tag in sheet_tags:
                    if await self.rename_alliance(guild, stfc_id, applied_tag, info.tag, info.name, reason="rename"):
                        renamed += 1
                        await self.after_rename(guild, stfc_id, prev, applied_tag, applied_name, info.tag, info.name,
                                                now)
                continue
            ring_swap = any(
                oid != stfc_id and (o.get("applied_tag") or o["tag"]) == info.tag
                and oid in live_by_id and live_by_id[oid].tag != info.tag
                for oid, o in stored.items()
            )
            # 5.1-5.3: erst umbenennen (RoE bleibt vorerst); ein gleichzeitiger Führungswechsel wird erst nach der
            # Stabilität wirksam (check_leadership_changes) und führt dann wegen der frischen Umbenennung zu 5.3
            if await self.rename_alliance(guild, stfc_id, applied_tag, info.tag, info.name, reason="rename",
                                          ring_swap=ring_swap):
                renamed += 1
                await self.after_rename(guild, stfc_id, prev, applied_tag, applied_name, info.tag, info.name, now)
        await db.upsert_alliance_identities([(i.alliance_id, i.tag, i.name) for i in live.values() if i.alliance_id])
        return renamed

    # ---------- RoE-Neubestätigung unter Vorbehalt (Paketserie c3) ----------
    @staticmethod
    def _roe_reach_out_channel(guild: discord.Guild, config: Dict[str, str]):
        return _channel(guild, config, "staff_reach_out") or admin_channel(guild, config)

    async def _roe_pending_pings(self, guild: discord.Guild, config: Dict[str, str], tag: str,
                                 include_admins: bool = False) -> str:
        """Pingt Admiral + Commodores der Allianz (AUSDRÜCKLICH NICHT Vice Admiral!). Bei Eskalation + Admins."""
        parts = []
        entry = self.sheet.alliances.get(tag) if self.sheet else None
        if entry and entry.admiral_id:
            adm = guild.get_member(entry.admiral_id)
            if adm is not None:
                parts.append(adm.mention)
        for g in await db.active_grants(guild.id, tag=tag, role="commodore"):
            m = guild.get_member(g["user_id"])
            if m is not None:
                parts.append(m.mention)
        if include_admins:
            admin_role = _role(guild, config, "admin")
            if admin_role is not None:
                parts.append(admin_role.mention)
        return " ".join(dict.fromkeys(parts))

    async def _post_in(self, channel, content: Optional[str], card: discord.Embed, what: str,
                       ping: bool = True) -> Optional[discord.Message]:
        if channel is None:
            return None
        try:
            return await channel.send(content=content or None, embed=card,
                                      allowed_mentions=PING_MENTIONS if ping else NONE_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("%s nicht sendbar: %s", what, exc)
            return None

    async def _admin_note(self, guild: discord.Guild, title_key: str, text: str, ping: bool = False,
                          color=logs.ORANGE) -> Optional[discord.Message]:
        config = await db.get_config(guild.id)
        role = _role(guild, config, "admin") if ping else None
        return await self._post_in(admin_channel(guild, config), role.mention if role is not None else None,
                                   logs.embed(t(title_key), color, [], description=text), "Admin-Note", ping=ping)

    async def trigger_roe_pending(self, guild: discord.Guild, tag: str, stfc_id: Optional[int], reason: str,
                                  old_tag: Optional[str] = None, now: Optional[float] = None):
        """RoE-Vorbehalt (5.1 Request RoE, 5.3): vorläufig berechtigt, Erinnerungen nach 2880 und dann alle 1440 Min,
        nach 10080 Min Admin-Karte „Revoke eligibility / Extend“ (Erinnerungshelfer 5.4).
        Die bisherige Bestätigung entfällt (5.1: „RoE gültig bis zum Klick“), sonst könnte die Allianz nicht neu
        bestätigen und der Vorbehalt bliebe bis zum Revoke stehen."""
        now = now if now is not None else time.time()
        await db.delete_confirmation(guild.id, tag)
        await db.add_roe_pending(guild.id, tag, stfc_id, reason, requested_at=now)
        for kind in ("roe_pending", "roe_revoke_card"):
            await db.cancel_reminders(guild_id=guild.id, kind=kind, ref=tag)
        await db.create_reminder(guild.id, "roe_pending", "start", now, [ROE_REMIND_FIRST], every=ROE_REMIND_EVERY,
                                 ref=tag, now=now)
        await db.create_reminder(guild.id, "roe_revoke_card", "start", now, [ROE_REVOKE_CARD_AFTER], ref=tag, now=now)
        config = await db.get_config(guild.id)
        detail = f" (previously [{old_tag}])" if old_tag and old_tag != tag else ""
        pings = await self._roe_pending_pings(guild, config, tag, include_admins=False)
        card = logs.embed(t("roe_pending_t"), logs.ORANGE, [
            (t("rlog_f_alliance"), f"[{tag}]", True),
        ], description=t("roe_pending_log", tag=tag, detail=detail, why=t(f"roe_pending_why_{reason}")))
        await self._post_in(self._roe_reach_out_channel(guild, config), pings, card, f"RoE-Pending-Hinweis [{tag}]")

    async def roe_pending_reminder(self, guild: discord.Guild, rem: dict, step: int):
        """Erinnerung n (ab 1): Admiral + Commodores, ab der 3. auch Admins - Admin-Pings nur alle 4320 Min."""
        tag = rem["ref"]
        row = await db.get_roe_pending(guild.id, tag)
        if row is None:                                   # bestätigt oder entzogen - Erinnerung endet
            await db.cancel_reminders(guild_id=guild.id, kind="roe_pending", ref=tag)
            return
        n = step + 1
        admins = n >= ROE_ADMIN_FROM and (n - ROE_ADMIN_FROM) % max(1, ROE_ADMIN_EVERY // ROE_REMIND_EVERY) == 0
        fields = {"reminders": n, "last_reminded_at": time.time()}
        if admins and row.get("escalated_at") is None:
            fields["escalated_at"] = time.time()
        await db.update_roe_pending(guild.id, tag, **fields)
        config = await db.get_config(guild.id)
        pings = await self._roe_pending_pings(guild, config, tag, include_admins=admins)
        card = logs.embed(t("roe_pending_remind_t", n=n), logs.RED if admins else logs.ORANGE, [
            (t("rlog_f_alliance"), f"[{tag}]", True),
        ], description=t("roe_pending_remind", tag=tag, n=n,
                         since=f"<t:{int(row['requested_at'])}:R>"))
        await self._post_in(self._roe_reach_out_channel(guild, config), pings, card, f"RoE-Erinnerung [{tag}]")

    # ---------- Admin-Karten 5.1 / 5.3 (Kartenregister, ohne Draft) ----------
    async def _post_card(self, guild: discord.Guild, card_id: int):
        """Karte posten; scheitert das, postet der Minutentakt des Drafts sie nach (Register ohne message_id)."""
        card = await db.get_card(card_id)
        if card is None:
            return
        try:
            draft_cog = self.bot.get_cog("DraftCog")
            if draft_cog is not None:
                await draft_cog.post_registered_card(guild, card)
                return
            message = await self.render_card(guild, card)
            if message is not None:
                await db.update_card(card_id, channel_id=message.channel.id, message_id=message.id)
        except Exception:  # noqa: BLE001 - die Umbenennung selbst ist schon umgesetzt
            log.exception("RoE-Karte #%s nicht gepostet", card_id)

    async def render_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        config = await db.get_config(guild.id)
        channel = admin_channel(guild, config)
        if channel is None:
            return None
        data = card["data"] if isinstance(card["data"], dict) else json.loads(card["data"] or "{}")
        view = discord.ui.View(timeout=None)
        if card["kind"] == "roe_rename":
            title, text = t("roe_rename_card_t"), t("roe_rename_card", old=data.get("old_tag", "?"),
                                                    new=data.get("tag", "?"), old_name=data.get("old_name") or "–",
                                                    name=data.get("name") or "–")
            acts = ("request", "none")
        else:
            title, text = t("roe_revoke_card_t"), t("roe_revoke_card", tag=data.get("tag", "?"),
                                                    since=f"<t:{int(data.get('since') or time.time())}:R>")
            acts = ("revoke", "extend")
        for act in acts:
            view.add_item(RoeCardButton(act, card["id"]))
        role = _role(guild, config, "admin")
        try:
            return await channel.send(content=role.mention if role is not None else None,
                                      embed=logs.embed(title, logs.ORANGE, [], description=text), view=view,
                                      allowed_mentions=discord.AllowedMentions(roles=True))
        except discord.HTTPException as exc:
            log.warning("RoE-Karte nicht postbar: %s", exc)
            return None

    async def _close_cards(self, guild: discord.Guild, kind: str, ref: str, reason: str):
        """Offene Karten `kind` mit diesem Bezug schließen und ihre Knöpfe entfernen (überholt)."""
        for card in await db.open_cards(guild.id, kind=kind):
            if card["ref"] != ref or card.get("draft_id") is not None or not await db.close_card(card["id"], reason):
                continue
            await db.cancel_reminders(guild_id=guild.id, kind="roe_rename_card", ref=str(card["id"]))
            channel = guild.get_channel(card["channel_id"]) if card.get("channel_id") else None
            if channel is not None and card.get("message_id"):
                try:
                    await channel.get_partial_message(card["message_id"]).edit(view=None)
                except discord.HTTPException:
                    pass

    async def open_rename_card(self, guild: discord.Guild, stfc_id: Optional[int], tag: str, old_tag: str,
                               old_name: Optional[str], name: Optional[str], now: Optional[float] = None):
        """5.1: Umbenennung bei gleicher Führung, Namen nicht ähnlich - Karte „Request RoE / No RoE needed“ mit
        Admin-Ping; Erinnerungen nach 2880 und 4320 Min, danach täglich (immer mit Admin-Ping)."""
        now = now if now is not None else time.time()
        ref = str(stfc_id if stfc_id is not None else old_tag)
        await self._close_cards(guild, "roe_rename", ref, "superseded")
        cid = await db.open_card(guild.id, None, "roe_rename", ref=ref,
                                 data={"tag": tag, "old_tag": old_tag, "old_name": old_name or "", "name": name or "",
                                       "stfc_id": stfc_id})
        await self._post_card(guild, cid)
        await db.create_reminder(guild.id, "roe_rename_card", "start", now, list(C1_REMIND_STEPS),
                                 every=C1_REMIND_EVERY, ref=str(cid), now=now)

    async def rename_card_reminder(self, guild: discord.Guild, rem: dict, step: int):
        card = await db.get_card(int(rem["ref"])) if str(rem["ref"]).isdigit() else None
        if card is None or card["status"] != "open":
            await db.cancel_reminders(guild_id=guild.id, kind="roe_rename_card", ref=rem["ref"])
            return
        data = json.loads(card["data"] or "{}")
        link = ""
        if card.get("channel_id") and card.get("message_id"):
            link = f"https://discord.com/channels/{guild.id}/{card['channel_id']}/{card['message_id']}"
        await self._admin_note(guild, "roe_rename_card_t", t("roe_rename_card_remind", old=data.get("old_tag", "?"),
                                                             new=data.get("tag", "?"), link=link or "–"), ping=True)

    async def open_revoke_card(self, guild: discord.Guild, tag: str):
        """5.3: RoE pending seit 10080 Min offen - Admin-Karte „Revoke eligibility / Extend“ (eine je Allianz)."""
        row = await db.get_roe_pending(guild.id, tag)
        if row is None or any(c["ref"] == tag and c.get("draft_id") is None
                              for c in await db.open_cards(guild.id, kind="roe_revoke")):
            return
        cid = await db.open_card(guild.id, None, "roe_revoke", ref=tag,
                                 data={"tag": tag, "since": row["requested_at"], "stfc_id": row.get("stfc_id")})
        await self._post_card(guild, cid)

    async def roe_card_click(self, interaction: discord.Interaction, card_id: int, act: str):
        guild = interaction.guild
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        want = "roe_rename" if act in ("request", "none") else "roe_revoke"
        if card is None or card["status"] != "open" or card["kind"] != want:
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        data = json.loads(card["data"] or "{}")
        tag = data.get("tag", "?")
        if want == "roe_revoke" and await db.get_roe_pending(guild.id, tag) is None:
            await db.close_card(card_id, "resolved")
            await interaction.response.edit_message(view=None)
            await interaction.followup.send(t("roe_card_resolved", tag=tag), ephemeral=True)
            return
        if not await db.close_card(card_id, act):
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        await db.cancel_reminders(guild_id=guild.id, kind="roe_rename_card", ref=str(card_id))
        user = interaction.user.mention
        if act == "request":
            await self.trigger_roe_pending(guild, tag, data.get("stfc_id"), "rename_unlike", old_tag=data.get("old_tag"))
            await self._admin_note(guild, "roe_rename_card_t", t("roe_log_request", user=user, tag=tag))
        elif act == "none":
            await self._admin_note(guild, "roe_rename_card_t", t("roe_log_none", user=user, tag=tag), color=logs.GREEN)
        elif act == "extend":
            await db.cancel_reminders(guild_id=guild.id, kind="roe_revoke_card", ref=tag)
            await db.create_reminder(guild.id, "roe_revoke_card", "start", time.time(), [ROE_REVOKE_CARD_AFTER], ref=tag)
            await self._admin_note(guild, "roe_revoke_card_t", t("roe_log_extend", user=user, tag=tag,
                                                                 days=ROE_REVOKE_CARD_AFTER // 1440))
        else:
            await self.revoke_eligibility(guild, tag, interaction.user)

    async def revoke_eligibility(self, guild: discord.Guild, tag: str, user: discord.abc.User) -> dict:
        """5.3 Revoke [N, U3]: vorläufiger RoE-Status weg (keine Senatssitze mehr; laufende Abstimmungen behalten den
        Stand vom Start), Ausschluss aus dem Draft wie eine Auflösung bzw. Überspringen zwischen Ranking und Start;
        ohne Draft nur Statusverlust + Hinweis. Danach Ping an den Admiral wie 5.2."""
        await db.delete_roe_pending(guild.id, tag)
        await db.delete_confirmation(guild.id, tag)
        await db.add_revoked(guild.id, tag, (await db.alliance_id_map(applied=True)).get(tag.upper()))   # R17-5
        for kind in ("roe_pending", "roe_revoke_card"):
            await db.cancel_reminders(guild_id=guild.id, kind=kind, ref=tag)
        draft_cog = self.bot.get_cog("DraftCog")
        res = {}
        if draft_cog is not None:
            res = await draft_cog.exclude_alliance(guild, tag, "eligibility revoked", "revoked", user)
        if res.get("dropped"):
            where = t("roe_revoked_where_draft", season=res.get("season"))
        elif res.get("season"):
            where = t("roe_revoked_where_start", season=res.get("season"))
        else:
            where = t("roe_revoked_where_none")
        await self._admin_note(guild, "roe_revoked_t", t("roe_revoked_log", user=user.mention, tag=tag, where=where),
                               ping=not res.get("season"))
        await self.ping_roles_check(guild, tag)
        return res

    async def ping_roles_check(self, guild: discord.Guild, tag: str, user_id: Optional[int] = None):
        """5.2: Ping an den (neuen) Admiral in staff-reach-out - „check your roles on 401.gladi.de“."""
        if user_id is None:
            entry = self.sheet.alliances.get(tag) if self.sheet else None
            user_id = entry.admiral_id if entry else None
        member = guild.get_member(user_id) if user_id else None
        if member is None:
            return
        channel = _channel(guild, await db.get_config(guild.id), "staff_reach_out")
        await self._post_in(channel, member.mention, logs.embed(t("leader_roles_check_t"), logs.BLUE, [
            (t("rlog_f_alliance"), f"[{tag}]", True)], description=t("leader_roles_check", tag=tag, site=ROLES_SITE)),
            f"Rollen-Hinweis [{tag}]")

    # ---------- nach einer Umbenennung: 5.1 ähnlich / Karte, 5.3 Fenster ----------
    async def after_rename(self, guild: discord.Guild, stfc_id: Optional[int], prev: dict, old_tag: str,
                           old_name: Optional[str], tag: str, name: Optional[str], now: float):
        if stfc_id is not None:
            await db.update_alliance_identity(stfc_id, last_rename_at=now)
        last_lc = prev.get("last_leader_change_at")
        if last_lc is not None and now - last_lc < ROE_LOOPHOLE_DAYS * 86400:     # 5.3: Führung kurz davor gewechselt
            await self.apply_c3(guild, stfc_id, tag, old_tag=old_tag, now=now, reason="loophole")
            return
        if similar_rename(old_tag, tag, old_name, name):
            return                                       # die Info steht schon im Admin-Log (rename_alliance)
        await self.open_rename_card(guild, stfc_id, tag, old_tag, old_name, name, now)

    async def apply_c3(self, guild: discord.Guild, stfc_id: Optional[int], tag: str, old_tag: Optional[str],
                       now: float, reason: str, players: Optional[Dict[int, stfc.Player]] = None):
        """5.3: Name/Kürzel und Führung innerhalb von ROE_LOOPHOLE_DAYS - RoE-Bestätigung entfällt (RoE pending), der
        vorige Admiral verliert alle Allianzrollen inkl. Diplomat (Rangrolle laut stfc.pro bleibt), eine offene
        5.1-Karte ist überholt. Verliert die Allianz am Zug alle Ansprechpartner: Admin-Karte (draft_alliance)."""
        await db.delete_confirmation(guild.id, tag)
        ident = await db.get_alliance_identity(stfc_id) if stfc_id is not None else None
        old_pid = (ident or {}).get("prev_admiral_player_id")
        old_link = await db.member_by_player(guild.id, old_pid) if old_pid else None
        entry = self.sheet.alliances.get(tag) if self.sheet else None
        old_uid = old_link["user_id"] if old_link else None
        if old_uid and (entry is None or entry.admiral_id != old_uid):
            await self._revoke_old_admiral_grants(guild, tag, old_uid)
            await self._grant_rank_role(guild, tag, old_uid, old_pid, players, stfc_id)
        await self._close_cards(guild, "roe_rename", str(stfc_id if stfc_id is not None else old_tag), "superseded")
        await self.trigger_roe_pending(guild, tag, stfc_id, reason=reason, old_tag=old_tag, now=now)
        await self._check_contacts(guild, tag)

    async def _grant_rank_role(self, guild: discord.Guild, tag: str, user_id: int, player_id: Optional[int],
                               players: Optional[Dict[int, stfc.Player]], stfc_id: Optional[int]):
        """Rang laut stfc.pro: wer im Spiel Commodore ist, behält bzw. bekommt die Commodore-Vergabe."""
        member = guild.get_member(user_id)
        if self.roles is None or member is None or not player_id:
            return
        if players is None and stfc_id is not None:
            players = await self.pro.players(stfc_id, max_age=3600, stale_ok=True)
        player = (players or {}).get(player_id)
        if player is not None and player.rank.casefold() == "commodore":
            await self.roles.grant(guild, guild.me, member, tag, "commodore")

    async def _check_contacts(self, guild: discord.Guild, tag: str):
        draft_cog = self.bot.get_cog("DraftCog")
        if draft_cog is not None:
            try:
                await draft_cog.check_contacts_lost(guild, tag)
            except Exception:  # noqa: BLE001 - Hinweis darf den Wechsel nicht abbrechen
                log.exception("Ansprechpartner-Prüfung für [%s] fehlgeschlagen", tag)

    # ---------- Führungswechsel nach Stabilität (5.2, mit Umbenennung im Fenster 5.3) ----------
    def should_strip_old_admiral(self, new_member: Optional[discord.Member]) -> bool:
        """5.2 [N]: der alte Admiral verliert die Admiral-Rolle sofort - auch bei unverknüpftem neuem Admiral
        (Schalter bleibt für Tests der alten Variante)."""
        return new_member is not None or self.STRIP_OLD_ADMIRAL_IF_UNLINKED

    async def _revoke_old_admiral_grants(self, guild: discord.Guild, tag: str, old_id: Optional[int]):
        if not old_id:
            return
        for g in await db.active_grants(guild.id, tag=tag, user_id=old_id):
            if self.roles is not None:
                await self.roles.revoke(guild, g, guild.me, "admiral changed")
            else:
                await db.revoke_grant(g["id"], guild.me.id, "admiral changed")

    async def _commodore_pings(self, guild: discord.Guild, tag: str) -> str:
        """Mentions der Commodores der Allianz (ausdrücklich kein Vice Admiral)."""
        parts = []
        for g in await db.active_grants(guild.id, tag=tag, role="commodore"):
            m = guild.get_member(g["user_id"])
            if m is not None:
                parts.append(m.mention)
        return " ".join(dict.fromkeys(parts))

    async def link_ping(self, guild: discord.Guild, tag: str, name: str, n: int, admin_note: bool = False):
        """5.2: unverknüpfter neuer Admiral - Ping an die Commodores in staff-reach-out (fehlt der Kanal: Admin-Note
        im Log-Kanal); admin_note: nach 7 Pings zusätzlich eine Admin-Note mit Ping."""
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "staff_reach_out")
        text = t("leader_unlinked_log", tag=tag, name=name)
        if channel is not None:
            card = logs.embed(t("leader_unlinked_t"), logs.ORANGE, [
                (t("rlog_f_alliance"), f"[{tag}]", True), (t("admiral_f_stfc"), name, True)], description=text)
            await self._post_in(channel, await self._commodore_pings(guild, tag), card, f"Link-Ping [{tag}]")
        else:
            await self._admin_note(guild, "leader_unlinked_t", text + "\n" + t("leader_unlinked_no_channel"))
        if admin_note:
            await self._admin_note(guild, "leader_unlinked_t", t("leader_unlinked_admin", tag=tag, name=name, n=n),
                                   ping=True)

    async def link_reminder(self, guild: discord.Guild, rem: dict, step: int):
        tag = rem["ref"]
        row = next((r for r in await db.pending_admiral_links(guild.id) if r["tag"] == tag), None)
        if row is None:
            await db.cancel_reminders(guild_id=guild.id, kind="admiral_link", ref=tag)
            return
        n = step + 2                                     # Ping 1 kam beim Wechsel
        await db.touch_pending_admiral_ping(guild.id, tag, time.time())
        await self.link_ping(guild, tag, row["player_name"], n, admin_note=n == LINK_PINGS_BEFORE_ADMIN + 1)

    async def apply_leadership_change(self, guild: discord.Guild, stfc_id: Optional[int], tag: str,
                                      new_admiral: stfc.Player, players: Optional[Dict[int, stfc.Player]] = None,
                                      now: Optional[float] = None, keep_roe: bool = True, strip: str = "admiral") -> bool:
        """Führungswechsel für [tag] (nach der Stabilität):
        - strip "admiral" (5.2): der alte Admiral verliert nur die Admiral-Rolle (Sheet), Rang laut stfc.pro.
        - strip "all" (5.3): zusätzlich alle Allianzrollen (Vergaben inkl. Diplomat).
        - Neuer Admiral verknüpft: Sheet + Rollen sofort, Ping „check your roles“. Unverknüpft: Ping an die Commodores
          (1440 Min, nach 7 Pings Admin-Note, dann wöchentlich), Übergabe beim Verknüpfen."""
        now = now if now is not None else time.time()
        config = await db.get_config(guild.id)
        current = self.sheet.alliances.get(tag) if self.sheet else None
        old_id = current.admiral_id if current else None
        old_name = (current.admiral_name if current else "") or t("ticket_none")
        link = await db.member_by_player(guild.id, new_admiral.player_id)
        new_member = guild.get_member(link["user_id"]) if link else None
        new_uid = new_member.id if new_member is not None else None
        strip_old = self.should_strip_old_admiral(new_member)
        ident = await db.get_alliance_identity(stfc_id) if stfc_id is not None else None

        if strip_old:
            if strip == "all":
                await self._revoke_old_admiral_grants(guild, tag, old_id)
            if self.sheet is not None and current is not None:
                cols = sheets.HEADERS[sheets.ALLIANCES]
                dep_gone = current.deputy_id in (old_id, new_uid) and current.deputy_id is not None
                dep_name = "" if dep_gone else current.deputy_name
                dep_id = None if dep_gone else current.deputy_id
                adm_name = link["name"] if new_member is not None else new_admiral.name
                updated = sheets.Alliance(current.name, tag, adm_name, new_uid, dep_name, dep_id)
                values = {cols[2]: adm_name, cols[3]: str(new_uid or "")}
                if dep_gone:
                    values |= {cols[4]: "", cols[5]: ""}
                await self.sheet.replace_alliance(updated)
                await self.sheet.queue_alliance_cells(tag, values)
            await self.leader_roles(guild, config, tag, [new_uid, old_id], guild.me)
            if old_id:
                old_link = await db.get_member(guild.id, old_id)
                await self._grant_rank_role(guild, tag, old_id, (old_link or {}).get("player_id"), players or {},
                                            None)

        if stfc_id is not None:
            await db.update_alliance_identity(
                stfc_id,
                admiral_player_id=new_admiral.player_id,
                admiral_name=new_admiral.name,
                prev_admiral_player_id=(ident or {}).get("admiral_player_id"),
                pending_admiral_id=None,
                pending_admiral_name="",
                pending_admiral_since=None,
                last_leader_change_at=now,
            )

        await db.cancel_reminders(guild_id=guild.id, kind="admiral_link", ref=tag)
        if new_member is not None:
            await db.delete_pending_admiral_link(guild.id, tag)
            if keep_roe:
                await self._admin_note(guild, "leader_auto_t", t("leader_auto_log", tag=tag, old=old_name,
                                                                  new=new_admiral.name, discord=new_member.mention),
                                       color=logs.BLUE)
            await self.ping_roles_check(guild, tag, new_member.id)
        else:
            await db.upsert_pending_admiral_link(guild.id, tag, stfc_id, new_admiral.player_id,
                                                 new_admiral.name, created_at=now, last_ping_at=now)
            await self.link_ping(guild, tag, new_admiral.name, 1)
            steps = [LINK_PING_EVERY * i for i in range(1, LINK_PINGS_BEFORE_ADMIN)] + [LINK_PING_WEEKLY]
            await db.create_reminder(guild.id, "admiral_link", "start", now, steps, every=LINK_PING_WEEKLY, ref=tag,
                                     now=now)
        if strip_old:
            await self._check_contacts(guild, tag)
        return True

    async def check_leadership_changes(self, guild: discord.Guild, now: Optional[float] = None) -> int:
        """Führungswechsel bei gleichem Kürzel nach LEADER_STABLE_MINUTES Stabilität (Urlaubsvertretung
        ausgeschlossen); mit einer Umbenennung in den letzten ROE_LOOPHOLE_DAYS Tagen gilt 5.3."""
        now = now if now is not None else time.time()
        alliances = self.sheet.alliances if self.sheet else {}
        if not alliances:
            return 0
        live = await self.pro.alliances(stale_ok=False)
        if live is None:
            return 0
        applied = 0
        for tag, entry in sorted(alliances.items()):
            info = live.get(tag)
            if info is None or not info.alliance_id:
                continue
            players = await self.pro.players(info.alliance_id, max_age=3600, stale_ok=False)
            await asyncio.sleep(PAUSE_SECONDS)
            if players is None:
                continue
            admiral = next((p for p in players.values() if p.rank.casefold() == "admiral"), None)
            if admiral is None:
                continue
            ident = await db.get_alliance_identity(info.alliance_id)
            if ident is None:
                await db.upsert_alliance_identities([(info.alliance_id, info.tag, info.name)])
                ident = await db.get_alliance_identity(info.alliance_id)
            known_pid = ident.get("admiral_player_id") if ident else None
            if known_pid is None and entry.admiral_id:
                slink = await db.get_member(guild.id, entry.admiral_id)
                if slink and slink.get("player_id"):
                    known_pid = slink["player_id"]
            if known_pid is None:
                await db.update_alliance_identity(info.alliance_id, admiral_player_id=admiral.player_id,
                                                  admiral_name=admiral.name)
                continue
            if admiral.player_id == known_pid:
                if ident.get("pending_admiral_id") is not None:
                    await db.update_alliance_identity(info.alliance_id, pending_admiral_id=None,
                                                      pending_admiral_name="", pending_admiral_since=None)
                continue
            if ident.get("pending_admiral_id") != admiral.player_id:
                await db.update_alliance_identity(info.alliance_id, pending_admiral_id=admiral.player_id,
                                                  pending_admiral_name=admiral.name, pending_admiral_since=now)
                continue
            since = ident.get("pending_admiral_since") or now
            if now - since >= LEADER_STABLE_AFTER and not AUTO_ALLIANCE_ACTIONS:
                await self._report_once(guild, f"leader_seen:{info.alliance_id}", str(admiral.player_id),
                                        "leader_seen_t", "leader_seen_log", tag=tag, name=admiral.name)
                continue
            if now - since >= LEADER_STABLE_AFTER:
                last_rename = ident.get("last_rename_at")
                c3 = last_rename is not None and now - last_rename < ROE_LOOPHOLE_DAYS * 86400
                if await self.apply_leadership_change(guild, info.alliance_id, tag, admiral, players, now=now,
                                                      keep_roe=not c3, strip="all" if c3 else "admiral"):
                    applied += 1
                    if c3:
                        await self.apply_c3(guild, info.alliance_id, tag, old_tag=None, now=now, reason="leader",
                                            players=players)
        return applied

    async def resolve_pending_admiral_links(self, guild: discord.Guild, now: Optional[float] = None) -> int:
        """Löst offene unverknüpfte neue Admirale auf, sobald sie auf Discord verknüpft sind (inkl. Entbindung eines
        ggf. noch amtierenden alten Admirals bei STRIP_OLD_ADMIRAL_IF_UNLINKED=False) und pingt sie in staff-reach-out
        („check your roles“). Die Commodore-Pings laufen über den Erinnerungshelfer (admiral_link)."""
        now = now if now is not None else time.time()
        if not AUTO_ALLIANCE_ACTIONS:
            return 0
        rows = await db.pending_admiral_links(guild.id)
        if not rows:
            return 0
        config = await db.get_config(guild.id)
        resolved = 0
        for row in rows:
            tag = row["tag"]
            link = await db.member_by_player(guild.id, row["player_id"])
            member = guild.get_member(link["user_id"]) if link else None
            if member is None:
                continue
            current = self.sheet.alliances.get(tag) if self.sheet else None
            prev_old_id = current.admiral_id if current and current.admiral_id != member.id else None
            if self.sheet is not None and current is not None:
                cols = sheets.HEADERS[sheets.ALLIANCES]
                dep_gone = current.deputy_id in (prev_old_id, member.id) and current.deputy_id is not None
                updated = sheets.Alliance(current.name, tag, link["name"], member.id,
                                          "" if dep_gone else current.deputy_name,
                                          None if dep_gone else current.deputy_id)
                values = {cols[2]: link["name"], cols[3]: str(member.id)}
                if dep_gone:
                    values |= {cols[4]: "", cols[5]: ""}
                await self.sheet.replace_alliance(updated)
                await self.sheet.queue_alliance_cells(tag, values)
            await self.leader_roles(guild, config, tag, [member.id, prev_old_id], guild.me)
            await db.delete_pending_admiral_link(guild.id, tag)
            await db.cancel_reminders(guild_id=guild.id, kind="admiral_link", ref=tag)
            await self._admin_note(guild, "leader_linked_resolved_t", t(
                "leader_linked_resolved_log", name=link["name"], discord=member.mention, tag=tag), color=logs.GREEN)
            await self.ping_roles_check(guild, tag, member.id)
            resolved += 1
        return resolved

    @daily.before_loop
    async def _before_daily(self):
        await self.bot.wait_until_ready()

    async def _roster(self, tags) -> Optional[Dict[str, Optional[Dict[int, stfc.Player]]]]:
        """Kürzel -> Spieler (None = Abruf fehlgeschlagen). None, wenn die Server-Übersicht nicht erreichbar ist."""
        alliances = await self.pro.alliances(stale_ok=False)
        if alliances is None:
            return None
        out = {}
        for tag in sorted(set(tags)):
            info = alliances.get(tag)
            if info is None:
                out[tag] = {}                           # Allianz gibt es auf stfc.pro nicht (mehr)
                continue
            out[tag] = await self.pro.players(info.alliance_id, max_age=3600, stale_ok=False)
            await asyncio.sleep(PAUSE_SECONDS)
        return out

    async def reconcile(self, guild: discord.Guild, now: Optional[float] = None) -> Dict[str, int]:
        """Verknüpfte Mitglieder abgleichen. Liefert Zähler (für Log und Tests).
        Mitglieder in Allianzen von 401 über die Mitgliederlisten; wer dort fehlt oder keine Allianz hat oder von
        einem anderen Server kommt, einzeln über seine Spielerseite (nur mit gespeicherter Spieler-ID)."""
        now = now or time.time()
        config = await db.get_config(guild.id)
        linked = [r for r in await db.list_members(guild.id) if r["player_id"]]
        rows = [r for r in linked if is_home(r)]
        others = [r for r in linked if not is_home(r)]
        counts = {"renamed": 0, "moved": 0, "left": 0, "gone": 0, "checked": 0}
        # Allianzen der Mitglieder und alle aus dem Sheet - so fällt auch ein Wechsel in eine eingetragene Allianz auf
        roster = await self._roster([r["tag"] for r in rows] + list(self.sheet.alliances if self.sheet else []))
        if roster is None:
            log.warning("Abgleich übersprungen: stfc.pro nicht erreichbar")
            return counts
        where: Dict[int, tuple] = {}
        for tag, players in roster.items():
            for p in (players or {}).values():
                where[p.player_id] = (tag, p)
        for row in rows:
            member = guild.get_member(row["user_id"])
            if member is None:
                await db.delete_member(guild.id, row["user_id"])
                counts["gone"] += 1
                continue
            if roster.get(row["tag"]) is None:            # Abruf der Allianz fehlgeschlagen: nichts ändern
                continue
            counts["checked"] += 1
            hit = where.get(row["player_id"])
            if hit is None:
                if row["missing_since"] is None:
                    await db.set_missing(guild.id, member.id, now)
                elif now - row["missing_since"] >= MISSING_HOURS * 3600:
                    kind = await self._missing(guild, config, member, row)
                    if kind:
                        counts[kind] += 1
                continue
            tag, player = hit
            if tag == row["tag"] and player.name == row["name"]:
                if row["missing_since"] is not None:
                    await db.set_missing(guild.id, member.id, None)
                continue
            counts[await self._update(guild, config, member, row, tag, player.name, row["server"])] += 1
        for row in others:
            member = guild.get_member(row["user_id"])
            if member is None:
                await db.delete_member(guild.id, row["user_id"])
                counts["gone"] += 1
                continue
            player = await self._profile(row["player_id"])
            if player is None:                            # nicht erreichbar oder Seite weg: nichts ändern
                continue
            counts["checked"] += 1
            tag, server = player.tag or None, server_of(player)
            if (tag, player.name, server) != (row["tag"], row["name"], row["server"]):
                counts[await self._update(guild, config, member, row, tag, player.name, server)] += 1
        log.info("Täglicher Abgleich: %s", counts)
        return counts

    async def _profile(self, player_id: int) -> Optional[stfc.Player]:
        player = await self.pro.profile(player_id, max_age=3600, stale_ok=False)
        await asyncio.sleep(PAUSE_SECONDS)
        return player

    async def _missing(self, guild: discord.Guild, config: Dict[str, str], member: discord.Member,
                       row: dict) -> Optional[str]:
        """Zwei Läufe nicht in der eigenen Allianz: die Spielerseite entscheidet - andere Allianz (auch außerhalb des
        Sheets) oder anderer Server = Wechsel, keine Allianz = ausgetreten. Ist die Seite nicht abrufbar: ausgetreten
        wie bisher."""
        player = await self._profile(row["player_id"])
        if player is not None and (player.tag or server_of(player) is not None):
            tag, server = player.tag or None, server_of(player)
            if (tag, server) == (row["tag"], row["server"]) and player.name == row["name"]:
                await db.set_missing(guild.id, member.id, None)      # stfc.pro-Listen hinken nach: noch dabei
                return None
            return await self._update(guild, config, member, row, tag, player.name, server)
        await self._left(guild, config, member, row)
        return "left"

    async def _update(self, guild: discord.Guild, config: Dict[str, str], member: discord.Member, row: dict,
                      tag: Optional[str], name: str, server: Optional[int]) -> str:
        """Neuen Stand von stfc.pro übernehmen: Nickname, Verknüpfung; bei Allianz-/Serverwechsel Rollen der alten
        Allianz weg, Guest/Member passend. Liefert den Zähler (renamed/moved/left)."""
        nick, old_nick = names.nickname(server, tag, name, row.get("pronouns")), member.display_name
        try:
            if member.display_name != nick:
                await member.edit(nick=nick, reason="401-Bot: daily stfc.pro check")
        except discord.HTTPException as exc:
            log.warning("Nickname von %s nicht änderbar: %s", member.id, exc)
        await db.save_member(guild.id, member.id, server, tag, name, row["player_id"])
        if (tag, server) == (row["tag"], row["server"]):
            await self._log(guild, config, "log_verification", name_entry("ingame", member, old_nick, nick))
            return "renamed"
        guest = names.is_guest(server)
        keep = tag if not guest else None
        revoked = await self.roles.revoke_except(guild, member.id, keep, "alliance change") if self.roles else []
        if self.roles is not None and guest != names.is_guest(row["server"]):
            await self.roles.set_guest(guild, member.id, guest, tag)
        kind = "left" if tag is None and row["tag"] is not None and not guest else "moved"
        await self._log(guild, config, "log_verification", name_entry(kind, member, old_nick, nick, revoked))
        await self.leader_left(guild, member, keep)
        return kind

    async def _left(self, guild: discord.Guild, config: Dict[str, str], member: discord.Member, row: dict):
        """Nicht mehr in der Allianz (zwei Läufe ohne Treffer): Kürzel aus dem Nickname, Rollen der Allianz entziehen."""
        nick, old_nick = names.nickname(None, None, row["name"], row.get("pronouns")), member.display_name
        try:
            if member.display_name != nick:
                await member.edit(nick=nick, reason="401-Bot: no longer in the alliance on stfc.pro")
        except discord.HTTPException as exc:
            log.warning("Nickname von %s nicht änderbar: %s", member.id, exc)
        await db.save_member(guild.id, member.id, row["server"], None, row["name"], row["player_id"])
        revoked = await self.roles.revoke_except(guild, member.id, None, "left alliance") if self.roles else []
        await self._log(guild, config, "log_verification", name_entry("left", member, old_nick, nick, revoked))
        await self.leader_left(guild, member, None)

    # ---------- Admiral-Wechsel ----------
    async def check_admirals(self, guild: discord.Guild) -> int:
        """Admiral laut stfc.pro mit dem Sheet vergleichen; dazu verknüpfte Mitglieder, die Admiral einer noch nicht
        eingetragenen Allianz sind. Ein Hinweis je Allianz und neuem Admiral. Liefert die Anzahl der Hinweise."""
        alliances = self.sheet.alliances if self.sheet else {}
        linked = [r for r in await db.list_members(guild.id) if is_home(r) and r["player_id"]]
        roster = await self._roster(list(alliances) + [r["tag"] for r in linked])
        if roster is None:
            return 0
        state = await db.get_state()
        posted = 0
        for tag, players in roster.items():
            admiral = next((p for p in (players or {}).values() if p.rank.casefold() == "admiral"), None)
            if admiral is None or state.get(f"admiral_notice:{tag}") == str(admiral.player_id):
                continue
            entry = alliances.get(tag)
            if entry is not None:            # ist der Admiral aus dem Sheet verknüpft, zählt die Spieler-ID, sonst der Name
                sheet_link = await db.get_member(guild.id, entry.admiral_id) if entry.admiral_id else None
                if sheet_link and sheet_link.get("player_id"):
                    same = sheet_link["player_id"] == admiral.player_id
                else:
                    same = stfc.normalize(admiral.name) == stfc.normalize(entry.admiral_name)
                if same:
                    continue
            link = await db.member_by_player(guild.id, admiral.player_id)
            member = guild.get_member(link["user_id"]) if link else None
            linked = member.mention if member else t("admiral_not_linked")
            if entry is None:
                if member is None:                     # unbekannte Allianz ohne verknüpften Admiral: Verifizierung
                    continue
                card = logs.embed(t("admiral_t_new_alliance"), logs.ORANGE, [
                    (t("rlog_f_alliance"), f"[{tag}]", True), (t("admiral_f_stfc"), admiral.name, True),
                    (t("admiral_f_discord"), linked, True)], description=t("admiral_register"))
                act = "register"
            else:
                card = logs.embed(t("admiral_t_changed"), logs.ORANGE, [
                    (t("rlog_f_alliance"), f"[{tag}]", True), (t("admiral_f_stfc"), admiral.name, True),
                    (t("admiral_f_sheet"), entry.admiral_name or t("ticket_none"), True),
                    (t("admiral_f_discord"), linked, True)],
                    description=t("admiral_linked") if member else t("admiral_unlinked"))
                act = "update"
            view = None
            if member is not None:
                view = discord.ui.View(timeout=None)
                view.add_item(AdmiralButton(act, tag, admiral.player_id, member.id))
            channel = admin_channel(guild, await db.get_config(guild.id))
            if channel is not None:
                await channel.send(embed=card, allowed_mentions=NONE_MENTIONS, **({"view": view} if view else {}))
                posted += 1
            await db.set_state(**{f"admiral_notice:{tag}": str(admiral.player_id)})
        return posted

    async def update_admiral(self, interaction: discord.Interaction, act: str, tag: str, player_id: int, user_id: int):
        config = await db.get_config(interaction.guild_id)
        if not is_admin(interaction.user, config):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        link = await db.member_by_player(interaction.guild_id, player_id)
        current = self.sheet.alliances.get(tag) if self.sheet else None
        if link is None or link["user_id"] != user_id or (current is None) != (act == "register"):
            await interaction.response.send_message(t("admiral_outdated"), ephemeral=True)
            return
        await interaction.response.defer()
        guild, cols = interaction.guild, sheets.HEADERS[sheets.ALLIANCES]
        if act == "register":
            info = (await self.pro.alliances() or {}).get(tag)
            await self.sheet.add_alliance(sheets.Alliance(info.name if info else tag, tag, link["name"], user_id))
            old_id = None
        else:
            deputy_gone = current.deputy_id == user_id
            new = sheets.Alliance(current.name, tag, link["name"], user_id,
                                  "" if deputy_gone else current.deputy_name, None if deputy_gone else current.deputy_id)
            values = {cols[2]: new.admiral_name, cols[3]: str(user_id)}
            if deputy_gone:
                values |= {cols[4]: "", cols[5]: ""}
            await self.sheet.replace_alliance(new)
            await self.sheet.queue_alliance_cells(tag, values)
            old_id = current.admiral_id
        note = await self.leader_roles(guild, config, tag, [user_id, old_id], interaction.user)
        await self._done(interaction.message, t("admiral_updated", user=interaction.user.mention), note)

    async def _done(self, message: discord.Message, text: str, note: str = ""):
        """Hinweis-Karte nach dem Klick: Status ergänzen, Button entfernen."""
        card = message.embeds[0] if message.embeds else logs.embed(t("admiral_t_changed"), logs.ORANGE, [])
        card.color = logs.GREEN
        logs.add_status(card, text + (f"\n{note}" if note else ""))
        await message.edit(embed=card, view=None, allowed_mentions=NONE_MENTIONS)

    async def leader_roles(self, guild: discord.Guild, config: Dict[str, str], tag: str,
                           user_ids: Iterable[Optional[int]], actor: discord.abc.User) -> str:
        """Discord-Rollen Admiral und Vice Admiral dieser Personen an das Sheet angleichen (access.leader_roles):
        geben, wem sie zustehen, nehmen, wem nicht mehr. Je Änderung ein Eintrag im Rollen-Log. Liefert einen
        Hinweis, falls Discord nicht mitspielt."""
        roles = {k: r for k in st.LEADER_ROLES if (r := _role(guild, config, k))}
        alliances = self.sheet.alliances if self.sheet else {}
        failed, changes, seen = [], [], []
        for uid in dict.fromkeys(u for u in user_ids if u):
            member = guild.get_member(uid)
            if member is None or not roles:
                continue
            seen.append(uid)
            want = access.leader_roles(alliances, uid, await db.get_member(guild.id, uid))
            give = [r for k, r in roles.items() if k in want and r not in member.roles]
            take = [r for k, r in roles.items() if k not in want and r in member.roles]
            reason = f"401-Bot: [{tag}] leadership per sheet (by {actor})"
            try:
                if give:
                    await member.add_roles(*give, reason=reason)
                if take:
                    await member.remove_roles(*take, reason=reason)
            except discord.HTTPException as exc:
                log.warning("Führungsrolle nicht änderbar: %s", exc)
                failed += [r.name for r in give + take]
                continue
            changes += [(member, give, take)] if give or take else []
        channel = _channel(guild, config, "log_roles")
        for member, give, take in changes if channel is not None else []:
            card = logs.embed(t("rolelog_t_leader"), logs.BLUE, [
                (t("rlog_f_alliance"), f"[{tag}]", True), (t("rolelog_f_member"), member.mention, True),
                (t("rolelog_f_by"), actor.mention, True),
                (t("rolelog_f_role"), "\n".join([f"+ {r.mention}" for r in give] + [f"− {r.mention}" for r in take]),
                 False)])
            try:
                await channel.send(embed=card, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException:
                pass
        if self.roles is not None:                      # Admiral ersetzt Member (Hauptrolle), nach dem Rollen-Log
            for uid in seen:
                await self.roles.sync_member_role(guild, uid, tag, actor)
        return t("admiral_role_failed", role=", ".join(dict.fromkeys(failed))) if failed else ""

    # ---------- Admiral/Vize verlässt die Allianz ----------
    async def leader_left(self, guild: discord.Guild, member: discord.abc.User, new_tag: Optional[str]):
        """Ist die Person laut Sheet Admiral/Vize einer anderen Allianz als new_tag, Hinweis an die Admins mit
        "Remove from sheet". Die Bot-Rechte ruhen schon jetzt (access.leads prüft die Verknüpfung), die Rollen Admiral/
        Vice Admiral gleicht der Bot sofort ab (auch die der neuen Allianz, falls die Person dort im Sheet steht)."""
        alliances = self.sheet.alliances if self.sheet else {}
        state = await db.get_state()
        config = await db.get_config(guild.id)
        await self.leader_roles(guild, config, new_tag or "-", [member.id], guild.me)
        channel = admin_channel(guild, config)
        for tag, a in sorted(alliances.items()):
            if tag == new_tag or member.id not in (a.admiral_id, a.deputy_id):
                continue
            key = f"leader_notice:{tag}:{member.id}"
            if state.get(key) == str(new_tag):
                continue
            position = t("pos_admiral") if a.admiral_id == member.id else t("pos_deputy")
            where = f"[{new_tag}]" if new_tag else t("leader_no_alliance")
            view = discord.ui.View(timeout=None)
            view.add_item(RemoveLeaderButton(tag, member.id))
            card = logs.embed(t("leader_t_left"), logs.ORANGE, [
                (t("nlog_f_member"), member.mention, True), (t("leader_f_position"), f"{position} [{tag}]", True),
                (t("leader_f_now"), where, True)], description=t("leader_left", tag=tag))
            if channel is not None:
                await channel.send(embed=card, view=view, allowed_mentions=NONE_MENTIONS)
            await db.set_state(**{key: str(new_tag)})

    async def set_deputy(self, guild: discord.Guild, tag: str, user_id: Optional[int], actor: discord.abc.User) -> str:
        """Vize der Allianz setzen oder entfernen (Webseite, nur Admiral/Admins): Sheet + Discord-Rollen von altem und
        neuem Vize. Name im Sheet = verknüpfter Spielername. Liefert einen Hinweis, falls Discord nicht mitspielt."""
        current = self.sheet.alliances[tag]
        link = await db.get_member(guild.id, user_id) if user_id else None
        name = link["name"] if link else ""
        cols = sheets.HEADERS[sheets.ALLIANCES]
        await self.sheet.replace_alliance(sheets.Alliance(current.name, tag, current.admiral_name, current.admiral_id,
                                                          name, user_id or None))
        await self.sheet.queue_alliance_cells(tag, {cols[4]: name, cols[5]: str(user_id or "")})
        return await self.leader_roles(guild, await db.get_config(guild.id), tag, [user_id, current.deputy_id], actor)

    async def remove_leader(self, interaction: discord.Interaction, tag: str, user_id: int):
        config = await db.get_config(interaction.guild_id)
        if not is_admin(interaction.user, config):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        current = self.sheet.alliances.get(tag) if self.sheet else None
        if current is None or user_id not in (current.admiral_id, current.deputy_id):
            await interaction.response.send_message(t("admiral_outdated"), ephemeral=True)
            return
        await interaction.response.defer()
        cols = sheets.HEADERS[sheets.ALLIANCES]
        was_admiral = current.admiral_id == user_id
        if was_admiral:
            new = sheets.Alliance(current.name, tag, "", None, current.deputy_name, current.deputy_id)
            values = {cols[2]: "", cols[3]: ""}
        else:
            new = sheets.Alliance(current.name, tag, current.admiral_name, current.admiral_id, "", None)
            values = {cols[4]: "", cols[5]: ""}
        await self.sheet.replace_alliance(new)
        await self.sheet.queue_alliance_cells(tag, values)
        await db.set_state(**{f"admiral_notice:{tag}": ""})       # neuer Admiral laut stfc.pro wird wieder gemeldet
        note = await self.leader_roles(interaction.guild, config, tag, [user_id], interaction.user)
        await self._done(interaction.message, t("leader_removed", user=interaction.user.mention), note)

    async def _log(self, guild: discord.Guild, config: Dict[str, str], key: str, entry: discord.Embed):
        channel = _channel(guild, config, key)
        if channel is not None:
            try:
                await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("Log nicht beschreibbar: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(RenameCog(bot))
