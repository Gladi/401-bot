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
import logging
import time
from typing import Dict, Iterable, Optional

import discord
from discord.ext import commands, tasks

from bot401 import access, db, logs, names, sheets, stfc
from bot401 import settings as st
from bot401.cogs.setup import _channel, _role, admin_channel
from bot401.cogs.verify import MatchView, Submission, is_admin, lookup
from bot401.panels import HANDLERS
from bot401.texts import lang_of, t, tl
from bot401.util import MAX_UPLOAD_BYTES, SafeView, guarded, loop_safe

log = logging.getLogger("bot401.rename")

NONE_MENTIONS = discord.AllowedMentions.none()
DAILY_AT = dt.time(4, 0, tzinfo=dt.timezone.utc)
PAUSE_SECONDS = 3                 # zwischen zwei Abrufen von stfc.pro
MISSING_HOURS = 20                # erst beim zweiten täglichen Lauf ohne Treffer gilt jemand als ausgetreten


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


class RenameCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.pro = stfc.StfcPro()

    async def cog_load(self):
        HANDLERS["name"] = self.open_form
        HANDLERS["name:pronouns"] = self.open_pronouns
        self.bot.add_dynamic_items(AdmiralButton, RemoveLeaderButton)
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
                await self.reconcile(guild)
                await self.check_admirals(guild)
            except Exception:  # noqa: BLE001 - morgen wieder
                log.exception("Täglicher Abgleich fehlgeschlagen")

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
