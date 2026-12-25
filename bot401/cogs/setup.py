"""
401-Bot - /setup (nur Server-Admins): Kanäle, Rollen, Anzeige mit Prüfung.

Die Prüfung (status_lines, forum_map) nutzt auch das Test-Werkzeug bot401.devtools.
"""
import json
import logging
from typing import Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands

from bot401 import db, settings as st
from bot401.util import fit_lines
from bot401.texts import t

DRAFT_CHANNELS = {"territory", "qoda", "final_allocations"}          # Paket 7: Wechsel gesperrt, solange ein Draft läuft
DRAFT_LOCK_STATUS = ("launching", "qoda", "running", "paused")      # F8: erst ab dem tatsächlichen Start gesperrt
ADMIN_LOCK_STATUS = ("launching",)          # Z31: Admin-Kanal nur während eines Starts, sonst ziehen die Karten um

log = logging.getLogger("bot401.setup")

CHANNEL_PERMS = {
    "verification": ["view_channel", "send_messages", "embed_links"],
    "tickets": ["view_channel", "create_private_threads", "send_messages_in_threads", "manage_threads", "attach_files",
                "embed_links"],
    "log_verification": ["view_channel", "send_messages", "embed_links"],
    "update_name": ["view_channel", "send_messages", "embed_links"],
    "report_panel": ["view_channel", "send_messages", "embed_links"],
    "roe_category": ["view_channel", "manage_channels"],
    "roe_confirm": ["view_channel", "send_messages", "embed_links"],
    "roe_verification": ["view_channel", "send_messages", "embed_links"],
    "unrepresented": ["view_channel", "send_messages", "embed_links", "attach_files", "manage_threads"],
    "log_reports": ["view_channel", "send_messages", "embed_links"],
    "log_admin": ["view_channel", "send_messages", "embed_links"],
    "admin_votes": ["view_channel", "send_messages", "embed_links"],
    "territory": ["view_channel", "send_messages", "embed_links", "attach_files"],
    "qoda": ["view_channel", "send_messages", "embed_links"],
    "territory_discuss_en": ["view_channel", "send_messages"],
    "territory_discuss_de": ["view_channel", "send_messages"],
    "final_allocations": ["view_channel", "send_messages", "embed_links", "attach_files"],
    "log_roles": ["view_channel", "send_messages", "embed_links"],
    "senate_proposals": ["view_channel", "send_messages", "embed_links", "read_message_history"],
    "senate_voting": ["view_channel", "send_messages", "embed_links", "read_message_history", "mention_everyone"],
    "admiral_proposals": ["view_channel", "send_messages", "embed_links", "read_message_history"],
    "admiral_voting": ["view_channel", "send_messages", "embed_links", "read_message_history", "mention_everyone"],
    "vote_archive": ["view_channel", "send_messages", "embed_links", "send_messages_in_threads", "manage_threads",
                     "manage_channels"],
    "link_card": ["view_channel", "send_messages", "embed_links", "read_message_history"],
}
GAME_PERMS = ["view_channel", "send_messages", "read_message_history", "manage_messages", "add_reactions",
              "embed_links"]
GAME_EXTRA_PERMS = {"counting": ["manage_channels"]}     # Rekord in der Kanalbeschreibung
FORUM_PERMS = ["view_channel", "send_messages", "embed_links", "attach_files", "manage_threads"]
GUILD_PERMS = ["manage_roles", "manage_nicknames"]


def _role(guild: discord.Guild, config: Dict[str, str], key: str) -> Optional[discord.Role]:
    value = config.get(st.role_key(key))
    return guild.get_role(int(value)) if value else None


def _channel(guild: discord.Guild, config: Dict[str, str], key: str):
    value = config.get(st.channel_key(key))
    return guild.get_channel_or_thread(int(value)) if value else None


def _admin_channel_id(config: Dict[str, str]) -> Optional[int]:
    """ID des Kanals, den admin_channel nimmt (log_admin, sonst log_reports)."""
    value = config.get(st.channel_key("log_admin")) or config.get(st.channel_key("log_reports"))
    return int(value) if value else None


def admin_channel(guild: discord.Guild, config: Dict[str, str]):
    """Kanal für Hinweise an die Admins (Sheet-Probleme, Admiral-Wechsel, Einstellungen …); ohne ihn der RoE-Reports-Log,
    damit nichts verloren geht."""
    return _channel(guild, config, "log_admin") or _channel(guild, config, "log_reports")


def forum_map(guild: discord.Guild, config: Dict[str, str]) -> Dict[str, discord.ForumChannel]:
    """Kürzel -> Allianz-Forum in der RoE-Kategorie (Kanalname "✅〢abc" -> "ABC")."""
    category = _channel(guild, config, "roe_category")
    unrepresented = _channel(guild, config, "unrepresented")
    out = {}
    for channel in getattr(category, "channels", []):
        tag = st.channel_tag(channel.name)
        if isinstance(channel, discord.ForumChannel) and tag and channel != unrepresented:
            out[tag] = channel
    return out


def forum_overview(guild: discord.Guild, config: Dict[str, str], tags: List[str]) -> Tuple[int, List[str]]:
    """(Anzahl Allianz-Foren, Kürzel aus dem Sheet ohne eigenes Forum)."""
    forums = forum_map(guild, config)
    return len(forums), [tag for tag in tags if tag not in forums]


def status_lines(guild: discord.Guild, config: Dict[str, str]) -> List[str]:
    """Probleme der aktuellen Einrichtung als Textzeilen (leer = alles in Ordnung)."""
    lines = []
    miss = st.missing(config)
    if miss:
        lines.append(t("setup_missing", items=", ".join(miss)))
    me = guild.me
    bad = [r.name for k in st.GRANTABLE + st.AUTO_ROLES + st.LEADER_ROLES
           if (r := _role(guild, config, k)) and r.position >= me.top_role.position]
    if bad:
        lines.append(t("setup_hierarchy", items=", ".join(bad)))
    gp = me.guild_permissions
    perms = [f"Server: {p}" for p in GUILD_PERMS if not getattr(gp, p, False)]
    for key, needed in CHANNEL_PERMS.items():
        ch = _channel(guild, config, key)
        if ch is not None:
            cp = ch.permissions_for(me)
            perms += [f"{st.CHANNEL_KEYS[key]}: {p}" for p in needed if not getattr(cp, p, False)]
    for game, label in st.GAME_CHANNELS.items():
        ch = guild.get_channel(int(config[st.game_key(game)])) if config.get(st.game_key(game)) else None
        if ch is not None:
            cp = ch.permissions_for(me)
            perms += [f"{label}: {p}" for p in GAME_PERMS + GAME_EXTRA_PERMS.get(game, []) if not getattr(cp, p, False)]
    for kind in st.VOTE_KINDS:
        for cid in json.loads(config.get(st.vote_notes_key(kind)) or "{}"):
            ch = guild.get_channel(int(cid))
            if ch is not None:
                cp = ch.permissions_for(me)
                perms += [f"#{ch.name}: {p}" for p in ("view_channel", "send_messages") if not getattr(cp, p, False)]
    for tag, forum in forum_map(guild, config).items():
        cp = forum.permissions_for(me)
        perms += [f"#{forum.name}: {p}" for p in FORUM_PERMS if not getattr(cp, p, False)]
    if perms:
        lines.append(t("setup_perm", items=", ".join(perms)))
    tickets = _channel(guild, config, "tickets")
    if tickets is not None:
        everyone = tickets.permissions_for(guild.default_role)
        if not everyone.view_channel or not everyone.send_messages_in_threads:
            lines.append(t("setup_tickets_visible", channel=tickets.mention))
    nick_roles = nickname_roles(guild, config)
    if nick_roles:
        lines.append(t("setup_change_nickname", roles=", ".join(nick_roles)))
    return lines


def nickname_roles(guild: discord.Guild, config: Dict[str, str]) -> List[str]:
    """Rollen ohne Verwaltungsrechte, die ihren Nickname selbst ändern dürfen - Namen sollen nur über den Bot laufen
    (sonst passen Nickname und Verknüpfung mit stfc.pro nicht mehr zusammen)."""
    admin = _role(guild, config, "admin")
    out = []
    for role in [guild.default_role] + [r for r in guild.roles if not r.is_default()]:
        p = role.permissions
        if p.change_nickname and not (p.administrator or p.manage_nicknames or role == admin or role.managed):
            out.append("@everyone" if role.is_default() else role.name)
    return out


@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
class SetupCog(commands.GroupCog, group_name="setup", group_description="Set up the 401-Bot (admins only)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return False
        return True

    async def _save(self, interaction: discord.Interaction, values: Dict[str, Optional[str]], labels: List[str]):
        if not values:
            await interaction.response.send_message(t("setup_nothing"), ephemeral=True)
            return
        await db.set_config(interaction.guild_id, values)
        items = ", ".join(labels)
        await interaction.response.send_message(t("setup_saved", items=items), ephemeral=True)
        log_channel = admin_channel(interaction.guild, await db.get_config(interaction.guild_id))
        if log_channel is not None:
            try:
                from bot401 import logs
                await log_channel.send(embed=logs.embed(t("log_t_setup"), logs.BLUE, [
                    (t("rolelog_f_by"), interaction.user.mention, True), (t("log_f_changes"), "\n".join(labels), False)]),
                    allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    @app_commands.command(name="channels", description="Set the bot's channels")
    async def channels(self, interaction: discord.Interaction, verification: Optional[discord.TextChannel] = None,
                       tickets: Optional[discord.TextChannel] = None,
                       log_verification: Optional[discord.TextChannel] = None,
                       update_name: Optional[discord.TextChannel] = None,
                       report_panel: Optional[discord.TextChannel] = None,
                       roe_category: Optional[discord.CategoryChannel] = None,
                       unrepresented: Optional[discord.ForumChannel] = None,
                       log_reports: Optional[discord.TextChannel] = None,
                       log_roles: Optional[discord.TextChannel] = None,
                       roe_confirm: Optional[discord.TextChannel] = None,
                       roe_verification: Optional[discord.TextChannel] = None,
                       log_admin: Optional[discord.TextChannel] = None,
                       admin_votes: Optional[discord.TextChannel] = None,
                       territory: Optional[discord.TextChannel] = None,
                       qoda: Optional[discord.TextChannel] = None,
                       territory_discuss_en: Optional[discord.TextChannel] = None,
                       territory_discuss_de: Optional[discord.TextChannel] = None,
                       final_allocations: Optional[discord.TextChannel] = None,
                       senate_proposals: Optional[discord.TextChannel] = None,
                       senate_voting: Optional[discord.TextChannel] = None,
                       admiral_proposals: Optional[discord.TextChannel] = None,
                       admiral_voting: Optional[discord.TextChannel] = None,
                       vote_archive: Optional[discord.ForumChannel] = None,
                       link_card: Optional[discord.TextChannel] = None):
        given = {"verification": verification, "tickets": tickets, "log_verification": log_verification,
                 "update_name": update_name, "report_panel": report_panel, "roe_category": roe_category,
                 "unrepresented": unrepresented, "log_reports": log_reports, "log_roles": log_roles,
                 "roe_confirm": roe_confirm, "roe_verification": roe_verification, "log_admin": log_admin,
                 "admin_votes": admin_votes,
                 "territory": territory, "qoda": qoda, "territory_discuss_en": territory_discuss_en,
                 "territory_discuss_de": territory_discuss_de,
                 "final_allocations": final_allocations, "senate_proposals": senate_proposals,
                 "senate_voting": senate_voting, "admiral_proposals": admiral_proposals,
                 "admiral_voting": admiral_voting, "vote_archive": vote_archive, "link_card": link_card}
        values = {st.channel_key(k): str(c.id) for k, c in given.items() if c is not None}
        labels = [f"{st.CHANNEL_KEYS[k]} = #{c.name}" for k, c in given.items() if c is not None]
        before = await db.get_config(interaction.guild_id)
        changes = {k: (int(before[st.channel_key(k)]) if before.get(st.channel_key(k)) else None, c.id)
                   for k, c in given.items() if c is not None and before.get(st.channel_key(k)) != str(c.id)}
        admin_before = _admin_channel_id(before)
        admin_after = _admin_channel_id(before | values)
        draft = await db.current_draft(interaction.guild_id) if changes else None
        status = draft["status"] if draft is not None else None
        locked = sorted(DRAFT_CHANNELS & set(changes)) if status in DRAFT_LOCK_STATUS else []
        if status in ADMIN_LOCK_STATUS and admin_before != admin_after:
            locked += [k for k in ("log_admin", "log_reports") if k in changes]
        if locked:                                                          # Paket 7: nie mitten im Draft umziehen
            await interaction.response.send_message(t("setup_draft_channels_locked", season=draft["season"],
                                                      items=", ".join(st.CHANNEL_KEYS[k] for k in locked)),
                                                    ephemeral=True)
            return
        await self._save(interaction, values, labels)
        if admin_before != admin_after and admin_after:
            changes["admin_cards"] = (admin_before, admin_after)
        if changes:
            try:
                moved = await self.move_after_change(interaction.guild, changes)
            except Exception:  # noqa: BLE001 - die Einstellung ist gespeichert; alte Karten bleiben stehen
                log.exception("Karten nach Kanalwechsel nicht umgezogen")
                moved = None
            if moved:
                await interaction.followup.send(t("setup_cards_moved", n=moved), ephemeral=True)

    async def move_after_change(self, guild: discord.Guild, changes: Dict[str, Tuple[Optional[int], int]]) -> int:
        """Paket 7: Karten aus geänderten Kanälen umziehen (Vorschläge, Abstimmungen, Erinnerungen, Panels). Erst die
        neue Karte, dann die alte in die Aufräumliste; gelöscht wird zum Schluss (und später erneut, falls nötig)."""
        from bot401 import panels
        from bot401.cogs.votes import sweep_cleanup
        moved = 0
        votes = self.bot.get_cog("VotesCog")
        if votes is not None:
            for key, (old_id, new_id) in changes.items():
                if key != "admin_cards":
                    moved += await votes.move_cards(guild, key, old_id, new_id)
        draft_cog = self.bot.get_cog("DraftCog")
        if "admin_cards" in changes and draft_cog is not None:              # Z31: Register-, Qoda-, Cache-Karte
            moved += await draft_cog.move_admin_cards(guild, *changes["admin_cards"])
        config = await db.get_config(guild.id)
        old_panels = {kind: (changes[channel_key][0], config[f"panel_{kind}"])
                      for kind, (channel_key, *_rest) in panels.PANELS.items()
                      if channel_key in changes and config.get(f"panel_{kind}")}
        if old_panels:
            # Review R17 M7: erst posten und speichern, dann das alte Panel in die Aufräumliste - nur, wenn es das
            # neue wirklich gibt (sonst bleibt das alte stehen)
            try:
                await panels.post_panels(guild)
            except Exception:  # noqa: BLE001
                log.exception("Panels nach Kanalwechsel nicht gepostet")
            config = await db.get_config(guild.id)
            for kind, (old_channel, old_message) in old_panels.items():
                if config.get(f"panel_{kind}") and str(config[f"panel_{kind}"]) != str(old_message):
                    moved += 1
                    if old_channel:
                        await db.add_cleanup(guild.id, old_channel, int(old_message), "panel")
        await sweep_cleanup(guild)
        return moved

    @app_commands.command(name="roles", description="Set the server roles the bot works with")
    async def roles(self, interaction: discord.Interaction, admiral: Optional[discord.Role] = None,
                    vice_admiral: Optional[discord.Role] = None, diplomat: Optional[discord.Role] = None,
                    commodore: Optional[discord.Role] = None, territory: Optional[discord.Role] = None,
                    senate: Optional[discord.Role] = None,
                    verified: Optional[discord.Role] = None,
                    unverified: Optional[discord.Role] = None, member: Optional[discord.Role] = None,
                    guest: Optional[discord.Role] = None, admin: Optional[discord.Role] = None):
        given = {"admiral": admiral, "vice_admiral": vice_admiral, "diplomat": diplomat, "commodore": commodore,
                 "territory": territory, "senate": senate, "verified": verified, "unverified": unverified,
                 "member": member, "guest": guest, "admin": admin}
        values = {st.role_key(k): str(r.id) for k, r in given.items() if r is not None}
        labels = [f"{st.ROLE_KEYS[k]} = {r.name}" for k, r in given.items() if r is not None]
        merged = await db.get_config(interaction.guild_id) | values
        ids = [merged.get(st.role_key(k)) for k in st.ROLE_KEYS if merged.get(st.role_key(k))]
        if len(ids) != len(set(ids)):           # z. B. admin = verified: jede Verifizierung machte zum Bot-Admin
            await interaction.response.send_message(t("setup_role_twice"), ephemeral=True)
            return
        await self._save(interaction, values, labels)

    @app_commands.command(name="show", description="Current settings and checks")
    async def show(self, interaction: discord.Interaction):
        guild = interaction.guild
        config = await db.get_config(guild.id)
        embed = discord.Embed(title=t("setup_title"), color=discord.Color.dark_red())
        embed.add_field(name=t("setup_roles"), inline=False, value="\n".join(
            f"{label}: {r.mention if (r := _role(guild, config, key)) else t('setup_unset')}"
            for key, label in st.ROLE_KEYS.items()))
        embed.add_field(name=t("setup_channels"), inline=False, value="\n".join(
            f"{label}: {c.mention if (c := _channel(guild, config, key)) else t('setup_unset')}"
            for key, label in st.CHANNEL_KEYS.items()))
        alliances = await db.load_alliances()
        found, without = forum_overview(guild, config, [a[0] for a in alliances])
        embed.add_field(name=t("setup_forums"), inline=False,
                        value=t("setup_forums_value", found=found, without=", ".join(without) or "–"))
        types, _settings = await db.load_config_sheet()
        state = await db.get_state()
        when = f"<t:{state['last_sync']}:R>" if state.get("last_sync") else t("setup_sheet_never")
        sheet = t("setup_sheet_value", alliances=len(alliances), types=len(types), when=when)
        if int(state.get("errors", 0) or 0):
            sheet += "\n" + t("setup_sheet_errors", count=state["errors"])
        embed.add_field(name=t("setup_sheet"), inline=False, value=sheet)
        embed.add_field(name=t("games_title"), inline=False, value="\n".join(
            f"{label}: {c.mention if (c := guild.get_channel(int(config.get(st.game_key(g)) or 0))) else t('games_off_short')}"
            for g, label in st.GAME_CHANNELS.items()))
        embed.add_field(name=t("setup_vote_notes"), inline=False, value="\n".join(
            f"{label}: " + (", ".join(f"<#{cid}> ({lang})" for cid, lang in
                                      json.loads(config.get(st.vote_notes_key(kind)) or "{}").items()) or "–")
            for kind, label in st.VOTE_KINDS.items()))
        embed.add_field(name=t("setup_checks"), inline=False,
                        value="\n".join(status_lines(guild, config)) or t("setup_ok"))
        await interaction.response.send_message(embed=embed, ephemeral=True)


    @app_commands.command(name="vote_notes",
                          description="Discussion channel for the vote notes (proposal, start, result) - "
                                      "language off removes it")
    @app_commands.describe(kind="Senate or Admiral votes", channel="Discussion channel",
                           language="Language of the notes in this channel - off removes the channel")
    @app_commands.choices(kind=[app_commands.Choice(name=label, value=key) for key, label in st.VOTE_KINDS.items()],
                          language=[app_commands.Choice(name=n, value=v) for v, n in
                                    (("en", "English"), ("de", "Deutsch"), ("fr", "Français"), ("es", "Español"),
                                     ("it", "Italiano"), ("ru", "Русский"), ("off", "off"))])
    async def vote_notes(self, interaction: discord.Interaction, kind: app_commands.Choice[str],
                         channel: discord.TextChannel, language: app_commands.Choice[str]):
        config = await db.get_config(interaction.guild_id)
        notes = json.loads(config.get(st.vote_notes_key(kind.value)) or "{}")
        if language.value == "off":
            notes.pop(str(channel.id), None)
        else:
            notes[str(channel.id)] = language.value
        await self._save(interaction, {st.vote_notes_key(kind.value): json.dumps(notes)},
                         [f"{kind.name} notes: #{channel.name} = {language.name}"])

    @app_commands.command(name="games", description="Switch an off-topic game on (with its channel) or off (without)")
    @app_commands.choices(game=[app_commands.Choice(name=label, value=key) for key, label in st.GAME_CHANNELS.items()])
    async def games(self, interaction: discord.Interaction, game: app_commands.Choice[str],
                    channel: Optional[discord.TextChannel] = None):
        config = await db.get_config(interaction.guild_id)
        taken = [st.GAME_CHANNELS[g] for g in st.GAME_CHANNELS
                 if g != game.value and channel is not None and config.get(st.game_key(g)) == str(channel.id)]
        if taken:
            await interaction.response.send_message(t("games_channel_taken", game=taken[0]), ephemeral=True)
            return
        await self._save(interaction, {st.game_key(game.value): str(channel.id) if channel else None},
                         [f"{game.name} = #{channel.name}" if channel else f"{game.name} = {t('games_off_short')}"])
        cog = self.bot.get_cog("GamesCog")
        if cog is not None:
            await cog.configured(interaction.guild, game.value, channel)

    @app_commands.command(name="counting_next", description="Set the next number of Counting forever")
    @app_commands.describe(number="The number the next post must have")
    async def counting_next(self, interaction: discord.Interaction, number: app_commands.Range[int, 1, 999_999_999]):
        cog = self.bot.get_cog("GamesCog")
        if cog is None or not await cog.set_next(interaction.guild, number):
            await interaction.response.send_message(t("games_not_on"), ephemeral=True)
            return
        await interaction.response.send_message(t("games_count_set", n=number), ephemeral=True)

    @app_commands.command(name="panels", description="Post or update the messages with buttons")
    async def panels(self, interaction: discord.Interaction):
        from bot401.panels import post_panels
        await interaction.response.defer(ephemeral=True, thinking=True)
        posted, missing = await post_panels(interaction.guild)
        lines = []
        if posted:
            lines.append(t("panels_posted", items=", ".join(posted)))
        if missing:
            lines.append(t("panels_missing", items=", ".join(missing)))
        await interaction.followup.send(fit_lines(lines), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(SetupCog(bot))
