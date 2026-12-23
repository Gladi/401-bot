"""
401-Bot - Verifizierung neuer Mitglieder und Gäste (Paket 2a).

Button "Verify" -> Formular (Allianzkürzel, Spielname, Server nur für Gäste, Profil-Screenshot) -> strenger Abgleich
mit stfc.pro (Server 401 bzw. der angegebene Server) -> Ticket als privater Thread im Kanal "tickets" mit Screenshot und
stfc.pro-Daten. Im Thread: der Nutzer, Admiral und Vize der Allianz (laut Sheet, mit Ping) und die Mitglieder der
Admin-Rolle (still aufgenommen, damit das Ticket in ihrer Seitenleiste erscheint).
Approve (Admins, Admiral/Vize; Gäste und noch nicht eingetragene Allianzen nur Admins): Nickname, Verified + Member
bzw. Guest, Unverified weg, Verknüpfung speichern, Ticket löschen, Log + Sheet. "Approve + register as Admiral"
trägt zusätzlich eine neue Allianz ins Sheet ein. Reject mit Grund; einmal neu einreichen, sonst nach 48 Stunden zu.
"""
from __future__ import annotations   # Typangaben erst bei Bedarf auswerten (Feld "stfc" überdeckt sonst das Modul)

import io
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import access, db, logs, names, sheets, stfc
from bot401.cogs.setup import _channel, _role, admin_channel
from bot401.panels import HANDLERS, PanelButton
from bot401.texts import lang_of, t, tl, tu
from bot401.util import MAX_UPLOAD_BYTES, SafeView, fit_lines, guarded, loop_safe, plain

log = logging.getLogger("bot401.verify")

REJECT_HOURS = 48
NONE_MENTIONS = discord.AllowedMentions.none()


@dataclass
class Submission:
    server: Optional[int]
    tag: Optional[str]
    name: str
    shot: bytes
    shot_name: str
    stfc: str = "no_check"                       # found / unavailable / no_check
    alliance: Optional[stfc.AllianceInfo] = None
    player: Optional[stfc.Player] = None
    hints: List[stfc.Player] = field(default_factory=list)
    lang: str = "en"                             # Discord-Sprache der Person (Formulare, Hinweise, Ticket-Einleitung)

    @property
    def guest(self) -> bool:
        return names.is_guest(self.server, self.tag)

    @property
    def game_name(self) -> str:
        return self.player.name if self.player else self.name


def is_admin(member: discord.Member, config: Dict[str, str]) -> bool:
    role = _role(member.guild, config, "admin")
    return member.guild_permissions.administrator or (role is not None and role in member.roles)


def admin_ids(guild: discord.Guild, config: Dict[str, str], exclude=()) -> List[int]:
    """Mitglieder der Admin-Rolle (ohne Bots) - werden still in jedes Ticket aufgenommen, damit sie es sehen."""
    role = _role(guild, config, "admin")
    return [m.id for m in (role.members if role else []) if not m.bot and m.id not in exclude]


async def lookup(pro: stfc.StfcPro, sub: Submission) -> Optional[str]:
    """Abgleich mit stfc.pro; füllt sub. Liefert einen Fehlertext (Eingabe zurückweisen) oder None (Ticket möglich)."""
    if not sub.tag:
        return None                                              # ohne Allianz kein Abgleich (stfc.pro kennt nur Allianzen)
    server = sub.server or stfc.HOME_SERVER
    alliances = await pro.alliances(server)
    if alliances is None:
        sub.stfc = "unavailable"
        return None
    sub.alliance = alliances.get(sub.tag)
    if sub.alliance is None:
        return tl(sub.lang, "verify_no_alliance", tag=sub.tag, server=server)
    players = await pro.players(sub.alliance.alliance_id)
    if players is None:
        sub.stfc = "unavailable"
        return None
    sub.player = stfc.find(players, sub.name)
    if sub.player is None:                                       # vielleicht gerade erst beigetreten: frisch nachladen
        players = await pro.players(sub.alliance.alliance_id, max_age=0) or players
        sub.player = stfc.find(players, sub.name)
    if sub.player is not None:
        sub.stfc = "found"
        return None
    sub.hints = stfc.suggestions(players, sub.name)
    return tl(sub.lang, "verify_not_found" if sub.hints else "verify_not_found_none", name=sub.name, tag=sub.tag)


def both(lang: Optional[str], key: str, **kw) -> str:
    """Nachricht im Ticket: in der Sprache der Person und darunter Englisch für Admins/Admiral (bei Englisch einmal).
    Ein Wert (key, kw) wird als eigener übersetzter Text eingesetzt, z. B. approvers=("approvers_alliance", {...})."""
    def render(code: str) -> str:
        return tl(code, key, **{k: tl(code, v[0], **v[1]) if isinstance(v, tuple) else v for k, v in kw.items()})
    lang = lang or "en"
    if lang == "en":
        return render("en")
    english = render("en").split("\n")                   # als kleine Zusatzzeilen ("-#" gilt je Zeile)
    return render(lang) + "\n" + "\n".join(f"-# {'🇬🇧 ' if i == 0 else ''}{line}" for i, line in enumerate(english))


LOG_STYLE = {   # Ergebnis -> (Titel, Farbe, Grund-Text, falls kein eigener Grund)
    "approved": ("vlog_t_approved", logs.GREEN, None),
    "approved + registered alliance": ("vlog_t_approved", logs.GREEN, None),
    "name changed": ("vlog_t_name_approved", logs.GREEN, None),
    "rejected": ("vlog_t_rejected_retry", logs.ORANGE, None),
    "rejected (final)": ("vlog_t_rejected", logs.RED, None),
    "expired": ("vlog_t_closed", logs.GREY, "vlog_r_expired"),
    "left": ("vlog_t_closed", logs.GREY, "vlog_r_left"),
}


def log_entry(v: dict, result: str, actor: Optional[discord.abc.User], note: str = "", details=()) -> discord.Embed:
    """Eintrag im Verification-Log, aufgebaut wie die "Ticket Closed"-Einträge von Tickets v2."""
    title, color, default_reason = LOG_STYLE[result]
    alliance = f"[{v['tag']}] {v['alliance_name'] or ''}".strip() if v["tag"] else t("ticket_none")
    if v["server"] and v["server"] != stfc.HOME_SERVER:
        alliance += f" · Server {v['server']}"
    fields = [(t("vlog_f_id"), f"#{v['id']}", True), (t("vlog_f_opened"), f"<@{v['user_id']}>", True),
              (t("vlog_f_closed"), actor.mention if actor else t("by_bot"), True),
              (t("vlog_f_time"), f"<t:{int(v['created_at'])}:f>", True), (t("vlog_f_name"), plain(v["name"]), True),
              (t("vlog_f_alliance"), alliance, True), *details,
              (t("vlog_f_stfc"), t("vlog_stfc_" + v["stfc"]), True),
              (t("vlog_f_reason"), note or (t(default_reason) if default_reason else None), False)]
    return logs.embed(t(title), color, fields)


# ----------------- Formulare und Buttons -----------------
class VerifyModal(discord.ui.Modal):
    def __init__(self, cog: "VerifyCog", resubmit: Optional[int] = None, draft: Optional[dict] = None,
                 lang: str = "en"):
        super().__init__(title=tl(lang, "verify_title"), timeout=1200)
        self.cog, self.resubmit, self.lang = cog, resubmit, lang
        draft = draft or {}
        self.tag = discord.ui.TextInput(required=False, max_length=8, default=draft.get("tag"))
        self.name = discord.ui.TextInput(required=True, max_length=32, default=draft.get("name"))
        self.server = discord.ui.TextInput(required=False, max_length=6, default=draft.get("server"))
        self.shot = discord.ui.FileUpload(required=True, min_values=1, max_values=1)
        self.add_item(discord.ui.Label(text=tl(lang, "verify_tag"), description=tl(lang, "verify_tag_hint"),
                                       component=self.tag))
        self.add_item(discord.ui.Label(text=tl(lang, "verify_name"), description=tl(lang, "verify_name_hint"),
                                       component=self.name))
        self.add_item(discord.ui.Label(text=tl(lang, "verify_server"), description=tl(lang, "verify_server_hint"),
                                       component=self.server))
        self.add_item(discord.ui.Label(text=tl(lang, "verify_shot"), description=tl(lang, "verify_shot_hint"),
                                       component=self.shot))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            tag, name = names.clean_tag(self.tag.value), names.clean_name(self.name.value)
            server = names.clean_server(self.server.value)
        except ValueError:
            await interaction.response.send_message(tl(self.lang, "verify_bad_input"), ephemeral=True)
            return
        files = list(self.shot.values or [])
        if not files or not (files[0].content_type or "").startswith("image/"):
            await interaction.response.send_message(tl(self.lang, "verify_no_shot"), ephemeral=True)
            return
        if files[0].size > MAX_UPLOAD_BYTES:
            await interaction.response.send_message(tl(self.lang, "shot_too_big"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        sub = Submission(server, tag, name, await files[0].read(), files[0].filename, lang=self.lang)
        problem = await lookup(self.cog.pro, sub)
        if problem:
            await interaction.followup.send(problem + "\n" + tl(self.lang, "verify_manual_hint"), ephemeral=True,
                                            view=VerifyProblemView(self.cog, interaction.user.id, sub, self.resubmit))
            return
        await self.cog.open_ticket(interaction, sub, self.resubmit)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Verifizierung fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tl(self.lang, "error"), ephemeral=True)


class MatchView(SafeView):
    """Auswahl ähnlicher Namen aus der Allianz (kein freies Übernehmen); on_pick(interaction, sub) macht weiter."""

    def __init__(self, user_id: int, sub: Submission, on_pick):
        super().__init__(timeout=600)
        self.user_id, self.sub, self.on_pick = user_id, sub, on_pick
        self.hints = {str(p.player_id): p for p in sub.hints}
        select = discord.ui.Select(placeholder=tl(sub.lang, "verify_pick"), options=[
            discord.SelectOption(label=p.name, value=str(p.player_id), description=p.rank or None) for p in sub.hints])
        select.callback = self.pick
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def pick(self, interaction: discord.Interaction):
        self.sub.player, self.sub.stfc = self.hints[interaction.data["values"][0]], "found"
        await interaction.response.edit_message(view=None)
        await self.on_pick(interaction, self.sub)
        self.stop()


class VerifyProblemView(MatchView):
    """Nicht (noch nicht) auf stfc.pro: ähnliche Namen zur Auswahl und/oder Ticket zur manuellen Prüfung durch Admins
    (der Screenshot ist schon hochgeladen)."""

    def __init__(self, cog: "VerifyCog", user_id: int, sub: Submission, resubmit: Optional[int]):
        super().__init__(user_id, sub, lambda i, s: cog.open_ticket(i, s, resubmit))
        if not sub.hints:
            self.clear_items()
        self.cog, self.resubmit = cog, resubmit
        button = discord.ui.Button(label=tl(sub.lang, "btn_manual_check"), emoji="🔎",
                                   style=discord.ButtonStyle.secondary)
        button.callback = self.manual
        self.add_item(button)

    async def manual(self, interaction: discord.Interaction):
        await interaction.response.edit_message(view=None)
        self.stop()
        self.sub.player, self.sub.stfc, self.sub.hints = None, "not_found", []
        await self.cog.open_ticket(interaction, self.sub, self.resubmit)


class TicketButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"b401:ticket:(?P<act>approve|register|reject|resubmit|profile):(?P<id>\d+)"):
    STYLES = {"approve": ("btn_approve", "✅", discord.ButtonStyle.success),
              "register": ("btn_register", "🆕", discord.ButtonStyle.primary),
              "reject": ("btn_reject", "❌", discord.ButtonStyle.danger),
              "resubmit": ("btn_resubmit", "🔄", discord.ButtonStyle.primary),
              "profile": ("btn_profile", "🔗", discord.ButtonStyle.secondary)}

    def __init__(self, act: str, vid: int, lang: str = "en"):
        label, emoji, style = self.STYLES[act]           # Sprache nur für "Submit again" (der Knopf der Person)
        super().__init__(discord.ui.Button(label=tl(lang, label), emoji=emoji, style=style,
                                           custom_id=f"b401:ticket:{act}:{vid}"))
        self.act, self.vid = act, vid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["id"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("VerifyCog").on_ticket(interaction, self.act, self.vid)


def ticket_view(vid: int, new_admiral: bool) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(TicketButton("approve", vid))
    if new_admiral:
        view.add_item(TicketButton("register", vid))
    view.add_item(TicketButton("reject", vid))
    view.add_item(TicketButton("profile", vid))       # Admins: stfc.pro-Profil von Hand zuordnen
    return view


class UnverifyModal(discord.ui.Modal):
    def __init__(self, cog: "VerifyCog", member: discord.Member):
        super().__init__(title=t("unverify_title"), timeout=600)
        self.cog, self.member = cog, member
        self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=300, required=True)
        self.add_item(discord.ui.Label(text=t("unverify_reason"), component=self.reason))

    async def on_submit(self, interaction: discord.Interaction):
        if await self.cog._unverify_denied(interaction, self.member):      # Rechte beim Absenden erneut prüfen
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.unverify(interaction, self.member, " ".join(self.reason.value.split()))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Unverify fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class RejectModal(discord.ui.Modal):
    def __init__(self, cog, vid: int):
        super().__init__(title=t("reject_title"), timeout=600)
        self.cog, self.vid = cog, vid
        self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=300, required=True)
        self.add_item(discord.ui.Label(text=t("reject_reason"), component=self.reason))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.reject(interaction, self.vid, " ".join(self.reason.value.split()))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Ablehnen fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class ProfileModal(discord.ui.Modal):
    """Admins: stfc.pro-Spielerseite (Link oder ID) zum Ticket - für Spieler ohne Allianz, Gäste, Namen, die der Bot
    nicht findet. Die Person selbst muss stfc.pro nicht kennen."""

    def __init__(self, cog, vid: int):
        super().__init__(title=t("profile_title"), timeout=600)
        self.cog, self.vid = cog, vid
        self.link = discord.ui.TextInput(max_length=200, required=True, placeholder="https://stfc.pro/players/…")
        self.add_item(discord.ui.Label(text=t("profile_link"), description=t("profile_link_hint"), component=self.link))

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.attach_profile(interaction, self.vid, self.link.value)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("stfc.pro-Profil nicht übernommen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


# ----------------- Modul -----------------
class VerifyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.pro = stfc.StfcPro()

    async def cog_load(self):
        HANDLERS["verify"] = self.open_form
        self.bot.add_dynamic_items(PanelButton, TicketButton)
        self.menu = app_commands.ContextMenu(name="Unverify", callback=self.unverify_menu)
        self.menu.guild_only = True
        self.menu.default_permissions = discord.Permissions(manage_roles=True)
        self.bot.tree.add_command(self.menu)
        self.expire.start()

    async def cog_unload(self):
        HANDLERS.pop("verify", None)
        self.bot.tree.remove_command(self.menu.name, type=self.menu.type)
        self.expire.cancel()
        await self.pro.close()

    # ---------- Unverify (Admins) ----------
    async def _unverify_denied(self, interaction: discord.Interaction, member: discord.Member) -> bool:
        config = await db.get_config(interaction.guild_id)
        if not is_admin(interaction.user, config):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return True
        if member.bot:
            await interaction.response.send_message(t("unverify_bot"), ephemeral=True)
            return True
        return False

    async def unverify_menu(self, interaction: discord.Interaction, member: discord.Member):
        if not await self._unverify_denied(interaction, member):
            await interaction.response.send_modal(UnverifyModal(self, member))

    @app_commands.command(name="unverify", description="Remove the verification of a member (admins only)")
    @app_commands.guild_only()
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.describe(member="Member to unverify", reason="Reason (for the log)")
    async def unverify_command(self, interaction: discord.Interaction, member: discord.Member,
                               reason: app_commands.Range[str, 1, 300]):
        if not await self._unverify_denied(interaction, member):
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.unverify(interaction, member, " ".join(reason.split()))

    async def unverify(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        """Verified/Member/Guest weg, Unverified dazu, Allianz-Rollen entziehen, Verknüpfung löschen, Kürzel aus dem
        Nickname - danach kann die Person sich neu verifizieren. Keine Nachricht an die Person."""
        guild, actor = interaction.guild, interaction.user
        config = await db.get_config(guild.id)
        link = await db.get_member(guild.id, member.id)
        take = [r for k in ("verified", "member", "guest") if (r := _role(guild, config, k)) and r in member.roles]
        give = [r for k in ("unverified",) if (r := _role(guild, config, k)) and r not in member.roles]
        why = f"401-Bot: unverified by {actor}"
        roles_cog = self.bot.get_cog("RolesCog")
        problems = []
        try:
            if take:
                await member.remove_roles(*take, reason=why)
            if give:
                await member.add_roles(*give, reason=why)
            _server, _tag, name = names.split_nick(member.display_name)
            if name and name != member.display_name:
                await member.edit(nick=name, reason=why)
        except discord.HTTPException as exc:
            log.warning("Unverify von %s unvollständig: %s", member.id, exc)
            problems.append(t("unverify_partial"))
        # erst nach Verified weg: sonst gäbe der Member-Abgleich einem Commodore beim Entzug Member zurück
        revoked = await roles_cog.revoke_except(guild, member.id, None, "unverified") if roles_cog else []
        await db.delete_member(guild.id, member.id)
        removed = ", ".join(r.mention for r in take)
        alliance_roles = ", ".join(f"{g['role'].title()} [{g['tag']}]" for g in revoked)
        await self._log(guild, config, logs.embed(t("vlog_t_unverified"), logs.RED, [
            (t("nlog_f_member"), member.mention, True), (t("vlog_f_closed"), actor.mention, True),
            (t("vlog_f_name"), link["name"] if link else None, True),
            (t("vlog_f_alliance"), f"[{link['tag']}]" if link and link["tag"] else None, True),
            (t("vlog_f_removed_roles"), removed, False), (t("nlog_f_removed"), alliance_roles, False),
            (t("vlog_f_reason"), reason, False)]))
        leads = [tag for tag, a in (self.sheet.alliances if self.sheet else {}).items()
                 if member.id in (a.admiral_id, a.deputy_id)]
        reply = t("unverify_done", user=member.mention)
        if leads:
            reply += "\n" + t("unverify_still_leader", tags=", ".join(f"[{x}]" for x in leads))
            rename = self.bot.get_cog("RenameCog")
            if rename is not None:
                await rename.leader_left(guild, member, None)
        await interaction.followup.send(fit_lines([reply] + problems), ephemeral=True,
                                        allowed_mentions=NONE_MENTIONS)

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    # ---------- Formular öffnen ----------
    async def open_form(self, interaction: discord.Interaction):
        config = await db.get_config(interaction.guild_id)
        lang = lang_of(interaction.locale)
        verified = _role(interaction.guild, config, "verified")
        if _channel(interaction.guild, config, "tickets") is None or verified is None:
            await interaction.response.send_message(tl(lang, "verify_not_configured"), ephemeral=True)
            return
        if verified in interaction.user.roles:                 # schon verifiziert: gleich zur Namensänderung
            rename = interaction.client.get_cog("RenameCog")
            if rename is not None:
                await rename.open_form(interaction)
            else:
                await interaction.response.send_message(tl(lang, "verify_already"), ephemeral=True)
            return
        pending = await db.open_verification(interaction.guild_id, interaction.user.id)
        if pending and pending["thread_id"]:
            await interaction.response.send_message(tl(lang, "verify_pending", thread=f"<#{pending['thread_id']}>"),
                                                    ephemeral=True)
            return
        await interaction.response.send_modal(VerifyModal(self, lang=lang))

    # ---------- Ticket ----------
    def _card(self, v: dict, user: discord.abc.User, alliances: Dict[str, sheets.Alliance]) -> discord.Embed:
        guest, tag = bool(v["guest"]), v["tag"]
        title = "ticket_title_name" if v.get("kind") == "name" else "ticket_title_guest" if guest else "ticket_title_member"
        e = discord.Embed(title=t(title),
                          color=discord.Color.blurple())
        e.add_field(name=t("ticket_user"), value=f"{user.mention} (`{user}`)")
        e.add_field(name=t("ticket_name"), value=plain(v["name"]))
        e.add_field(name=t("ticket_alliance"),
                    value=f"[{tag}] {v['alliance_name'] or ''}".strip() if tag else t("ticket_none"))
        e.add_field(name=t("ticket_server"), value=str(v["server"] or stfc.HOME_SERVER))
        stfc_text = {"found": lambda: t("stfc_found", rank=v["rank"] or "?", level=v["level"] or "?",
                                        joined=v["joined"] or "?"),
                     "profile": lambda: t("stfc_profile", level=v["level"] or "?",
                                          rank=f" · {v['rank']}" if v["rank"] else ""),
                     "unavailable": lambda: t("stfc_unavailable"),
                     "not_found": lambda: t("stfc_not_found"),
                     "no_check": lambda: t("stfc_no_check")}[v["stfc"]]()
        e.add_field(name=t("ticket_stfc"), value=stfc_text, inline=False)
        e.add_field(name=t("ticket_nickname"), value=f"`{names.nickname(v['server'], tag, v['name'])}`")
        if guest:
            approvers = t("approvers_admins")
        elif v["stfc"] == "not_found":
            approvers = t("approvers_manual")
        elif tag in alliances:
            approvers = t("approvers_alliance", tag=tag)
        else:
            approvers = t("approvers_new_alliance", tag=tag)
        e.add_field(name=t("ticket_approvers"), value=approvers)
        if v["new_admiral"]:
            e.add_field(name="​", value=t("ticket_new_admiral", tag=tag), inline=False)
        e.set_image(url="attachment://screenshot.png")
        e.set_footer(text=f"Ticket #{v['id']}")
        return e

    async def open_ticket(self, interaction: discord.Interaction, sub: Submission, resubmit: Optional[int] = None,
                          kind: str = "verify"):
        """Ticket öffnen. kind "name": manuelle Prüfung einer Namensänderung (stfc.pro hinkt bis zu 48 Stunden nach)."""
        guild, user = interaction.guild, interaction.user
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "tickets")
        alliances = self.sheet.alliances if self.sheet else {}
        in_sheet = (not sub.guest) and sub.tag in alliances
        new_admiral = bool(not sub.guest and sub.player and sub.player.rank.casefold() == "admiral" and not in_sheet)
        fields = dict(guest=int(sub.guest), server=sub.server, tag=sub.tag, name=sub.game_name,
                      alliance_name=sub.alliance.name if sub.alliance else None,
                      player_id=sub.player.player_id if sub.player else None, rank=sub.player.rank if sub.player else None,
                      level=sub.player.level if sub.player else None, joined=sub.player.joined if sub.player else None,
                      stfc=sub.stfc, new_admiral=int(new_admiral), lang=sub.lang)
        nick = names.nickname(sub.server, sub.tag, sub.game_name)
        if resubmit:
            old = await db.get_verification(resubmit)
            thread = guild.get_thread(old["thread_id"]) or await guild.fetch_channel(old["thread_id"])
            await db.update_verification(resubmit, status="open", attempts=old["attempts"] + 1, decided_by=None,
                                         decided_at=None, reason=None, **fields)
            vid = resubmit
            await thread.send(t("resubmitted", user=user.mention), allowed_mentions=NONE_MENTIONS)
        else:
            vid = await db.create_verification(guild.id, user.id, kind=kind, **fields)
            if vid is None:
                await interaction.followup.send(tl(sub.lang, "verify_in_progress"), ephemeral=True)
                return
            prefix = "name" if kind == "name" else "verify"
            thread = await channel.create_thread(name=f"{prefix}-{nick}"[:100], type=discord.ChannelType.private_thread,
                                                 invitable=False, auto_archive_duration=10080,
                                                 reason=f"401-Bot: verification of {user}")
            await db.update_verification(vid, thread_id=thread.id)
        v = await db.get_verification(vid)
        ping = [user.id]
        manual = sub.stfc == "not_found"                    # nicht auf stfc.pro: nur Admins prüfen
        if in_sheet and not manual:
            a = alliances[sub.tag]
            ping += [i for i in (a.admiral_id, a.deputy_id) if i and guild.get_member(i)]
        admins = admin_ids(guild, config, exclude=ping)       # still dabei (Seitenleiste), ohne Ping
        for uid in ping + admins:
            try:
                await thread.add_user(discord.Object(uid))
            except discord.HTTPException as exc:
                log.warning("Ticket %s: %s nicht hinzufügbar: %s", vid, uid, exc)
                await self._admin(guild, config, logs.embed(t("vlog_t_add_failed"), logs.ORANGE, [
                    (t("nlog_f_member"), f"<@{uid}>", True), (t("rlog_f_thread"), thread.mention, True),
                    (t("vlog_f_reason"), t("vlog_add_failed", reason=type(exc).__name__), False)]))
        who = "approvers_manual" if manual else "approvers_admins" if sub.guest or not in_sheet else "approvers_alliance"
        intro = "ticket_intro_name" if kind == "name" else "ticket_intro"
        card = await thread.send(
            content=both(sub.lang, intro, user=user.mention, approvers=(who, {"tag": sub.tag}))
            + " " + " ".join(f"<@{u}>" for u in ping[1:]),
            embed=self._card(v, user, alliances), view=ticket_view(vid, new_admiral),
            file=discord.File(io.BytesIO(sub.shot), filename="screenshot.png"),
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[discord.Object(u) for u in ping]))
        await db.update_verification(vid, card_id=card.id)
        await interaction.followup.send(tl(sub.lang, "verify_created", thread=thread.mention), ephemeral=True)

    # ---------- Entscheiden ----------
    async def on_ticket(self, interaction: discord.Interaction, act: str, vid: int):
        v = await db.get_verification(vid)
        if v is None:
            await interaction.response.send_message(tu(interaction, "ticket_closed"), ephemeral=True)
            return
        if act == "resubmit":
            if interaction.user.id != v["user_id"]:
                await interaction.response.send_message(tu(interaction, "resubmit_only_user"), ephemeral=True)
                return
            lang = lang_of(interaction.locale)
            if v["status"] != "rejected":
                await interaction.response.send_message(tl(lang, "ticket_closed"), ephemeral=True)
                return
            draft = {"tag": v["tag"] or "", "name": v["name"], "server": str(v["server"] or "")}
            await interaction.response.send_modal(VerifyModal(self, resubmit=vid, draft=draft, lang=lang))
            return
        if v["status"] != "open":
            await interaction.response.send_message(tu(interaction, "ticket_closed"), ephemeral=True)
            return
        config = await db.get_config(interaction.guild_id)
        denied = self._denied(interaction.user, v, config, register=act == "register",
                              link=await db.get_member(interaction.guild_id, interaction.user.id))
        if denied:
            await interaction.response.send_message(denied, ephemeral=True)
            return
        if act == "reject":
            await interaction.response.send_modal(RejectModal(self, vid))
            return
        if act == "profile":
            if not is_admin(interaction.user, config):
                await interaction.response.send_message(tu(interaction, "ticket_denied_admins"), ephemeral=True)
                return
            await interaction.response.send_modal(ProfileModal(self, vid))
            return
        await interaction.response.defer()
        await self.approve(interaction, v, register=act == "register")

    async def attach_profile(self, interaction: discord.Interaction, vid: int, raw: str):
        """Daten der stfc.pro-Spielerseite ins Ticket übernehmen (Name, Server, Allianz, Spieler-ID). Der Screenshot
        bleibt der Beleg, dass das Konto der Person gehört - entschieden wird weiter mit Approve/Reject."""
        guild, actor = interaction.guild, interaction.user
        player_id = stfc.profile_id(raw)
        if player_id is None:
            await interaction.followup.send(t("profile_bad"), ephemeral=True)
            return
        player = await self.pro.profile(player_id, max_age=0, stale_ok=False)
        if player is None:
            await interaction.followup.send(t("profile_not_found", id=player_id), ephemeral=True)
            return
        v = await db.get_verification(vid)
        if v is None or v["status"] != "open":
            await interaction.followup.send(tu(interaction, "ticket_closed"), ephemeral=True)
            return
        other = await db.member_by_player(guild.id, player.player_id)
        if other and other["user_id"] != v["user_id"]:
            await interaction.followup.send(t("profile_taken", player=plain(player.name),
                                              member=f"<@{other['user_id']}>"), ephemeral=True)
            return
        server = player.server if player.server and player.server != stfc.HOME_SERVER else None
        tag = player.tag or None
        guest = names.is_guest(server, tag)
        alliances = self.sheet.alliances if self.sheet else {}
        new_admiral = bool(not guest and tag and player.rank.casefold() == "admiral" and tag not in alliances)
        await db.update_verification(vid, server=server, tag=tag, name=player.name, alliance_name=player.alliance or None,
                                     player_id=player.player_id, rank=player.rank or None, level=player.level or None,
                                     joined=player.joined or None, stfc="profile", guest=int(guest),
                                     new_admiral=int(new_admiral))
        v2 = await db.get_verification(vid)
        thread = guild.get_thread(v["thread_id"]) or await guild.fetch_channel(v["thread_id"])
        user = guild.get_member(v["user_id"]) or await self.bot.fetch_user(v["user_id"])
        try:
            card = await thread.fetch_message(v["card_id"])
            await card.edit(embed=self._card(v2, user, alliances), view=ticket_view(vid, new_admiral))
        except discord.HTTPException as exc:
            log.warning("Ticket %s: Karte nicht aktualisiert: %s", vid, exc)
        where = f"[{player.tag}] {player.alliance}".strip() if tag else t("profile_no_alliance")
        note = t("profile_attached", admin=actor.mention, name=plain(player.name), where=plain(where),
                 server=player.server or stfc.HOME_SERVER, level=player.level, link=f"<{stfc.BASE}/players/{player_id}>")
        if stfc.normalize(v["name"]) != stfc.normalize(player.name):
            note += "\n" + t("profile_entered", name=plain(v["name"]))
        await thread.send(note, allowed_mentions=NONE_MENTIONS)
        await interaction.followup.send(t("profile_done"), ephemeral=True)

    def _denied(self, member: discord.Member, v: dict, config: Dict[str, str], register: bool,
                link: Optional[dict] = None) -> Optional[str]:
        if is_admin(member, config):
            return None
        alliances = self.sheet.alliances if self.sheet else {}
        if register or v["guest"] or v["tag"] not in alliances or v["stfc"] == "not_found":
            return t("ticket_denied_admins")
        return None if access.leads(alliances[v["tag"]], member.id, link) else t("ticket_denied")

    async def approve(self, interaction: discord.Interaction, v: dict, register: bool = False):
        guild, actor = interaction.guild, interaction.user
        config = await db.get_config(guild.id)
        member = guild.get_member(v["user_id"])
        if member is None:
            await interaction.followup.send(t("ticket_user_gone"), ephemeral=True)
            await self._close(guild, config, v, "left", None)
            return
        if not await db.close_verification(v["id"], "approved", from_status=("open",), decided_by=actor.id,
                                           decided_at=time.time()):
            await interaction.followup.send(tu(interaction, "ticket_closed"), ephemeral=True)
            return
        linked = await db.get_member(guild.id, member.id) or {}           # Namensprüfung: Pronomen bleiben
        nick = names.nickname(v["server"], v["tag"], v["name"], linked.get("pronouns"))
        notes = []
        before = member.display_name
        try:
            if member.display_name != nick:
                await member.edit(nick=nick, reason=f"401-Bot: verified by {actor}")
        except discord.Forbidden:
            notes.append(t("approved_nick_failed", nick=nick))
        if v.get("kind") == "name":
            await self._approve_name(guild, config, v, member, actor, before, nick, notes, register)
            return
        give = [r for k in ("verified", "guest" if v["guest"] else "member") if (r := _role(guild, config, k))]
        take = [r for k in ("unverified",) if (r := _role(guild, config, k)) and r in member.roles]
        if give:
            await member.add_roles(*give, reason=f"401-Bot: verified by {actor}")
        if take:
            await member.remove_roles(*take, reason=f"401-Bot: verified by {actor}")
        await db.save_member(guild.id, member.id, v["server"], v["tag"], v["name"], v["player_id"], actor.id)
        rename = self.bot.get_cog("RenameCog")
        if rename is not None and not v["guest"]:
            await rename.resolve_pending_admiral_links(guild)
        note = await self._sheet_leader_role(guild, config, v, member, actor)
        notes += [note] if note else []
        result = "approved"
        details = [(t("vlog_f_nick"), f"`{nick}`", True), (t("vlog_f_roles"), ", ".join(r.mention for r in give), True)]
        if register and self.sheet:
            await self.sheet.add_alliance(sheets.Alliance(v["alliance_name"] or v["tag"], v["tag"], v["name"], member.id))
            result = "approved + registered alliance"
            details.append((t("vlog_f_registered"), t("vlog_registered", tag=v["tag"]), False))
            rename = self.bot.get_cog("RenameCog")
            note = await rename.leader_roles(guild, config, v["tag"], [member.id], actor) if rename else ""
            if note:
                notes.append(note)
        details += [(t("vlog_f_note"), note, False) for note in notes]
        await self._close(guild, config, v, result, actor, details=details)

    async def _sheet_leader_role(self, guild: discord.Guild, config: Dict[str, str], v: dict, member: discord.Member,
                                 actor: discord.abc.User) -> str:
        """Rollen Admiral/Vice Admiral nach dem Sheet - für die Allianz, mit der die Person gerade verknüpft wurde."""
        rename = self.bot.get_cog("RenameCog")
        if v["guest"] or rename is None:
            return ""
        return await rename.leader_roles(guild, config, v["tag"], [member.id], actor)

    async def _approve_name(self, guild: discord.Guild, config: Dict[str, str], v: dict, member: discord.Member,
                            actor: discord.abc.User, before: str, nick: str, notes: List[str], register: bool):
        """Namensänderung nach manueller Prüfung: Verknüpfung, Rollen der alten Allianz weg, ggf. Hinweis an die Admins
        (Admiral/Vize der alten Allianz) - Verified/Member bleiben."""
        await db.save_member(guild.id, member.id, v["server"], v["tag"], v["name"], v["player_id"])
        keep = None if v["guest"] else v["tag"]
        roles_cog, rename = self.bot.get_cog("RolesCog"), self.bot.get_cog("RenameCog")
        revoked = await roles_cog.revoke_except(guild, member.id, keep, "alliance change") if roles_cog else []
        if roles_cog is not None:                          # anderer Server <-> 401: Guest/Member tauschen
            await roles_cog.set_guest(guild, member.id, bool(v["guest"]), v["tag"], actor)
        details = [(t("nlog_f_old"), f"`{before}`", True), (t("vlog_f_nick"), f"`{nick}`", True),
                   (t("nlog_f_removed"), ", ".join(f"{g['role'].title()} [{g['tag']}]" for g in revoked), False)]
        result = "name changed"
        if register and self.sheet:
            await self.sheet.add_alliance(sheets.Alliance(v["alliance_name"] or v["tag"], v["tag"], v["name"], member.id))
            details.append((t("vlog_f_registered"), t("vlog_registered", tag=v["tag"]), False))
            note = await rename.leader_roles(guild, config, v["tag"], [member.id], actor) if rename else ""
            notes += [note] if note else []
        if rename is not None:
            await rename.leader_left(guild, member, keep)
            if not v["guest"]:
                await rename.resolve_pending_admiral_links(guild)
        note = await self._sheet_leader_role(guild, config, v, member, actor)
        notes += [note] if note else []
        details += [(t("vlog_f_note"), note, False) for note in notes]
        await self._close(guild, config, v, result, actor, details=details)

    async def reject(self, interaction: discord.Interaction, vid: int, reason: str):
        guild, actor = interaction.guild, interaction.user
        config = await db.get_config(guild.id)
        v = await db.get_verification(vid)
        if v is None or v["status"] != "open":
            await interaction.followup.send(tu(interaction, "ticket_closed"), ephemeral=True)
            return
        denied = self._denied(actor, v, config, register=False,       # Rechte beim Absenden erneut prüfen
                              link=await db.get_member(guild.id, actor.id))
        if denied:
            await interaction.followup.send(denied, ephemeral=True)
            return
        final = v["attempts"] >= 1
        status = "rejected_final" if final else "rejected"
        if not await db.close_verification(vid, status, from_status=("open",), decided_by=actor.id,
                                           decided_at=time.time(), reason=reason):
            await interaction.followup.send(tu(interaction, "ticket_closed"), ephemeral=True)
            return
        thread = interaction.channel if isinstance(interaction.channel, discord.Thread) else None
        if thread is not None and v["card_id"]:
            try:
                await thread.get_partial_message(v["card_id"]).edit(view=None)
            except discord.HTTPException:
                pass
        if not final and thread is not None:
            view = discord.ui.View(timeout=None)
            view.add_item(TicketButton("resubmit", vid, v.get("lang") or "en"))
            await thread.send(both(v.get("lang"), "reject_first", user=actor.mention, reason=plain(reason),
                                   player=f"<@{v['user_id']}>"),
                              view=view, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False,
                                                                                  users=[discord.Object(v["user_id"])]))
        if final and thread is not None:          # keine DM (kann aus sein): im Ticket, gesperrt, nach 48 h gelöscht
            await thread.send(both(v.get("lang"), "reject_final", user=actor.mention, reason=plain(reason),
                                   player=f"<@{v['user_id']}>"),
                              allowed_mentions=discord.AllowedMentions(everyone=False, roles=False,
                                                                       users=[discord.Object(v["user_id"])]))
            try:
                await thread.edit(locked=True, archived=True, reason="401-Bot: verification rejected")
            except discord.HTTPException as exc:
                log.warning("Ticket %s nicht sperrbar: %s", vid, exc)
        await self._close(guild, config, v, "rejected (final)" if final else "rejected", actor, delete=False,
                          note=reason)

    async def _close(self, guild: discord.Guild, config: Dict[str, str], v: dict, result: str,
                     actor: Optional[discord.abc.User], delete: bool = True, note: str = "", details=()):
        """Protokoll (Log; das Blatt Members spiegelt der Sheet-Cog) und ggf. Ticket-Thread löschen."""
        if result in ("left", "expired"):
            await db.close_verification(v["id"], result, from_status=("open", "rejected"), decided_at=time.time())
        await self._log(guild, config, log_entry(v, result, actor, note, details))
        if delete:
            await self._delete_thread(guild, v, result)

    async def _delete_thread(self, guild: discord.Guild, v: dict, result: str):
        if v["thread_id"]:
            thread = guild.get_thread(v["thread_id"])
            if thread is None:
                try:
                    thread = await guild.fetch_channel(v["thread_id"])
                except discord.HTTPException:
                    thread = None
            if thread is not None:
                try:
                    await thread.delete(reason=f"401-Bot: verification {result}")
                except discord.HTTPException as exc:
                    log.warning("Ticket %s nicht löschbar: %s", v["id"], exc)

    async def _log(self, guild: discord.Guild, config: Dict[str, str], entry):
        """Text (Warnungen) oder Embed (Entscheidungen) in den Verification-Log."""
        channel = _channel(guild, config, "log_verification")
        if channel is not None:
            try:
                if isinstance(entry, discord.Embed):
                    await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
                else:
                    await channel.send(entry, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("Verification-Log nicht beschreibbar: %s", exc)

    async def _admin(self, guild: discord.Guild, config: Dict[str, str], entry: discord.Embed):
        channel = admin_channel(guild, config)
        if channel is not None:
            try:
                await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("Admin-Kanal nicht beschreibbar: %s", exc)

    # ---------- Aufräumen ----------
    @tasks.loop(minutes=10)
    @loop_safe
    async def expire(self):
        for v in await db.expired_rejections(time.time() - REJECT_HOURS * 3600):
            guild = self.bot.get_guild(v["guild_id"])
            if guild is not None:
                await self._close(guild, await db.get_config(guild.id), v, "expired", None)
        for v in await db.final_rejections(time.time() - REJECT_HOURS * 3600):   # gesperrte Tickets: nur löschen
            guild = self.bot.get_guild(v["guild_id"])
            if guild is not None:
                await self._delete_thread(guild, v, "rejected (final)")
                await db.update_verification(v["id"], thread_id=None)

    @expire.before_loop
    async def _before_expire(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        v = await db.open_verification(member.guild.id, member.id)
        if v is not None:
            await self._close(member.guild, await db.get_config(member.guild.id), v, "left", None)


async def setup(bot: commands.Bot):
    await bot.add_cog(VerifyCog(bot))
