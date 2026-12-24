"""
401-Bot - RoE-Bestätigung durch Allianzen (Paket 2b).

Button "Confirm RoE for your alliance" -> nur Admiral/Vize laut Sheet und die vom Admiral eingetragenen Commodores
(Allianz aus dem Sheet, keine Eingabe; bei mehreren Allianzen Auswahl) -> Formular mit Pflicht-Häkchen und
optionalem Kommentar -> Karte im Kanal "RoE confirmations" (kein Eintrag im RoE-Reports-Log - der ist nur für Meldungen),
Forum "✅〢<kürzel>" in der RoE-Kategorie (Rechte, Tags und Beschreibung wie ein vorhandenes Allianz-Forum), Blatt
Alliances "RoE confirmed"/"Confirmed by".
Keine Admin-Freigabe nötig.
"""
import datetime as dt
import logging
from typing import Dict, Optional

import discord
from discord import app_commands
from discord.ext import commands

from bot401 import access, db, logs, settings as st, sheets
from bot401.cogs.setup import _channel, admin_channel, forum_map
from bot401.cogs.verify import is_admin
from bot401.panels import HANDLERS, PanelButton
from bot401.texts import lang_of, t, tl, tu
from bot401.util import SafeView, plain

log = logging.getLogger("bot401.roe")

NONE_MENTIONS = discord.AllowedMentions.none()
CONFIRM_ROLES = ["commodore"]       # neben Admiral/Vize dürfen das die vom Admiral eingetragenen Commodores


def forum_name(tag: str) -> str:
    return f"✅{st.FORUM_SEPARATOR}{tag.lower()}"


def neighbour(tag: str, tags) -> Optional[str]:
    """Kürzel, vor dem das neue Forum alphabetisch einsortiert wird (None = hinter das letzte Allianz-Forum)."""
    return next((x for x in sorted(tags, key=str.casefold) if x.casefold() > tag.casefold()), None)


async def place_forum(forum: discord.ForumChannel, tag: str, forums: Dict[str, discord.ForumChannel]):
    """Alphabetisch zwischen die übrigen Allianz-Foren - wie auf dem 401-Server (unrepresented bleibt dahinter)."""
    if not forums:
        return
    after_tag = neighbour(tag, forums)
    try:
        if after_tag is not None:
            await forum.move(before=forums[after_tag], reason="401-Bot: sort alliance forums")
        else:
            last = max(forums.values(), key=lambda f: f.position)
            await forum.move(after=last, reason="401-Bot: sort alliance forums")
    except discord.HTTPException as exc:
        log.warning("Forum %s nicht einsortierbar: %s", forum.name, exc)


async def report_channel_first(guild: discord.Guild, config: Dict[str, str]):
    """Der Meldekanal (Button "Report an issue") steht immer ganz oben in der RoE-Kategorie."""
    report, category = _channel(guild, config, "report_panel"), _channel(guild, config, "roe_category")
    if report is None or category is None or report.category_id != category.id:
        return
    first = min(category.channels, key=lambda c: (c.position, c.id), default=None)
    if first is not None and first.id != report.id:
        try:
            await report.move(beginning=True, reason="401-Bot: report channel first")
        except discord.HTTPException as exc:
            log.warning("Meldekanal nicht verschiebbar: %s", exc)


class RoeModal(discord.ui.Modal):
    def __init__(self, cog: "RoeCog", tag: str, lang: str = "en"):
        super().__init__(title=tl(lang, "roe_title", tag=tag)[:45], timeout=900)
        self.cog, self.tag = cog, tag
        self.check = discord.ui.Checkbox()
        self.comment = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=500)
        self.add_item(discord.ui.Label(text=tl(lang, "roe_check"), description=tl(lang, "roe_check_hint"), component=self.check))
        self.add_item(discord.ui.Label(text=tl(lang, "roe_comment"), component=self.comment))

    async def on_submit(self, interaction: discord.Interaction):
        if not self.check.value:
            await interaction.response.send_message(tu(interaction, "roe_unchecked"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.confirm(interaction, self.tag, " ".join((self.comment.value or "").split()))

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("RoE-Bestätigung fehlgeschlagen", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class PickView(SafeView):
    """Mehrere Allianzen: erst auswählen, dann Formular."""

    def __init__(self, cog: "RoeCog", user_id: int, tags, lang: str = "en"):
        super().__init__(timeout=300)
        self.cog, self.user_id = cog, user_id
        select = discord.ui.Select(placeholder=tl(lang, "roe_pick"),
                                   options=[discord.SelectOption(label=f"[{tag}]", value=tag) for tag in tags[:25]])
        select.callback = self.pick
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def pick(self, interaction: discord.Interaction):
        await self.cog.start(interaction, interaction.data["values"][0])


@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
class RoeCog(commands.GroupCog, group_name="roe", group_description="RoE administration (admins)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return False
        return True

    async def cog_load(self):
        HANDLERS["roe"] = self.open_form
        self.bot.add_dynamic_items(PanelButton)

    async def cog_unload(self):
        HANDLERS.pop("roe", None)

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    async def allowed_tags(self, guild_id: int, user_id: int):
        alliances = self.sheet.alliances if self.sheet else {}
        grants = await db.active_grants(guild_id, user_id=user_id)
        return access.acting_tags(alliances, user_id, grants, CONFIRM_ROLES, await db.get_member(guild_id, user_id))

    # ---------- Formular ----------
    async def open_form(self, interaction: discord.Interaction):
        config = await db.get_config(interaction.guild_id)
        if _channel(interaction.guild, config, "roe_verification") is None or \
                _channel(interaction.guild, config, "roe_category") is None:
            await interaction.response.send_message(tu(interaction, "roe_not_configured"), ephemeral=True)
            return
        tags = await self.allowed_tags(interaction.guild_id, interaction.user.id)
        if not tags:
            await interaction.response.send_message(tu(interaction, "roe_denied"), ephemeral=True)
            return
        if len(tags) > 1:
            await interaction.response.send_message(tu(interaction, "roe_pick"), view=PickView(self, interaction.user.id, tags, lang_of(interaction.locale)),
                                                    ephemeral=True)
            return
        await self.start(interaction, tags[0])

    async def _already(self, guild: discord.Guild, tag: str, lang: str = "en") -> Optional[str]:
        done = await db.get_confirmation(guild.id, tag)
        if not done:
            return None
        forum = forum_map(guild, await db.get_config(guild.id)).get(tag)
        return tl(lang, "roe_already", tag=tag, when=f"<t:{int(done['confirmed_at'])}:D>", by=f"<@{done['user_id']}>",
                 forum=forum.mention if forum else tl(lang, "ticket_none"))

    async def start(self, interaction: discord.Interaction, tag: str):
        already = await self._already(interaction.guild, tag, lang_of(interaction.locale))
        if already:
            await interaction.response.send_message(already, ephemeral=True, allowed_mentions=NONE_MENTIONS)
            return
        await interaction.response.send_modal(RoeModal(self, tag, lang_of(interaction.locale)))

    # ---------- Bestätigen ----------
    async def confirm(self, interaction: discord.Interaction, tag: str, comment: str):
        guild, user = interaction.guild, interaction.user
        if tag not in await self.allowed_tags(guild.id, user.id):          # Sheet könnte sich inzwischen geändert haben
            await interaction.followup.send(tu(interaction, "roe_denied"), ephemeral=True)
            return
        alliance = self.sheet.alliances.get(tag) if self.sheet else None
        label = access.confirmer_label(alliance, user.id, user.display_name)
        if not await db.add_confirmation(guild.id, tag, user.id, label, comment):
            await interaction.followup.send(await self._already(guild, tag), ephemeral=True)
            return
        await db.delete_roe_pending(guild.id, tag)
        config = await db.get_config(guild.id)
        forum, problem = await self.ensure_forum(guild, config, tag)
        card = await self._card(guild, config, tag, alliance, user, label, comment, forum)
        await db.update_confirmation(guild.id, tag, forum_id=forum.id if forum else None,
                                     card_id=card.id if card else None)
        if self.sheet:
            await self.sheet.queue_alliance_cells(tag, {
                sheets.ALLIANCE_EXTRA[0]: dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
                sheets.ALLIANCE_EXTRA[1]: f"{label} ({user.id})"})
        if problem:                     # die Bestätigung selbst steht nur als Karte im Kanal "RoE confirmations"
            await self._log(guild, config, logs.embed(t("rlog_t_forum_failed"), logs.RED, [
                (t("rlog_f_alliance"), f"[{tag}]", True), (t("vlog_f_reason"), problem, False),
                (t("rlog_f_todo"), t("rlog_forum_todo", name=forum_name(tag)), False)]))
            await interaction.followup.send(tu(interaction, "roe_done_no_forum", tag=tag, reason=problem), ephemeral=True)
        else:
            await interaction.followup.send(tu(interaction, "roe_done", tag=tag, forum=forum.mention), ephemeral=True)

    async def ensure_forum(self, guild: discord.Guild, config: Dict[str, str], tag: str):
        """Vorhandenes Forum der Allianz oder ein neues nach dem Vorbild der anderen. (Forum, Fehlertext)."""
        forums = forum_map(guild, config)
        if tag in forums:
            return forums[tag], None
        category = _channel(guild, config, "roe_category")
        template = min(forums.values(), key=lambda f: f.position, default=None) or \
            _channel(guild, config, "unrepresented")
        if template is not None:
            tags = [discord.ForumTag(name=x.name, emoji=x.emoji, moderated=x.moderated) for x in template.available_tags]
            options = dict(overwrites=template.overwrites, topic=template.topic or None)
        else:
            tags, options = [], {}
        tags = tags or [discord.ForumTag(name=name) for name in st.REPORT_TAGS.values()]
        try:
            forum = await category.create_forum(forum_name(tag), available_tags=tags[:20],
                                                reason=f"401-Bot: [{tag}] confirmed the RoE", **options)
        except discord.HTTPException as exc:
            log.warning("Forum für %s nicht anlegbar: %s", tag, exc)
            return None, f"{type(exc).__name__}: {getattr(exc, 'text', '') or exc}"[:200]
        await place_forum(forum, tag, forums)
        await report_channel_first(guild, config)
        return forum, None

    async def _card(self, guild, config, tag: str, alliance: Optional[sheets.Alliance], user, label: str, comment: str,
                    forum):
        channel = _channel(guild, config, "roe_verification")
        embed = discord.Embed(title=t("roe_card_title", tag=tag, name=alliance.name if alliance else ""),
                              color=discord.Color.green(), timestamp=dt.datetime.now(dt.timezone.utc))
        embed.add_field(name=t("roe_card_by"), value=f"{user.mention} · {plain(label)}")
        embed.add_field(name=t("roe_card_forum"), value=forum.mention if forum else t("ticket_none"))
        embed.add_field(name=t("roe_card_comment"), value=plain(comment) or t("ticket_none"), inline=False)
        try:
            return await channel.send(embed=embed, allowed_mentions=NONE_MENTIONS)
        except (discord.HTTPException, AttributeError) as exc:
            log.warning("RoE-Karte nicht postbar: %s", exc)
            return None

    # ---------- Admin: (RoE pending) auflösen (R50 2d.2) ----------
    @app_commands.command(name="pending", description="Resolve an alliance's (RoE pending) exception")
    @app_commands.describe(tag="Alliance tag", action="Confirm RoE or end the proviso as unconfirmed")
    @app_commands.choices(action=[
        app_commands.Choice(name="Confirm RoE (clear proviso)", value="confirm"),
        app_commands.Choice(name="End proviso (unconfirmed)", value="revoke"),
    ])
    async def pending_decide(self, interaction: discord.Interaction, tag: str, action: str):
        guild, actor = interaction.guild, interaction.user
        clean_tag = tag.strip().upper()
        act = action.value if isinstance(action, app_commands.Choice) else str(action)
        row = await db.get_roe_pending(guild.id, clean_tag)
        if row is None:
            await interaction.response.send_message(t("roe_pending_admin_none", tag=clean_tag), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        config = await db.get_config(guild.id)
        await db.delete_roe_pending(guild.id, clean_tag)
        if act == "confirm":
            alliance = self.sheet.alliances.get(clean_tag) if self.sheet else None
            label = f"Admin {actor.display_name}"
            if await db.add_confirmation(guild.id, clean_tag, actor.id, label, "Confirmed by admin"):
                forum, _problem = await self.ensure_forum(guild, config, clean_tag)
                card = await self._card(guild, config, clean_tag, alliance, actor, label, "Confirmed by admin", forum)
                await db.update_confirmation(guild.id, clean_tag, forum_id=forum.id if forum else None,
                                             card_id=card.id if card else None)
                if self.sheet:
                    await self.sheet.queue_alliance_cells(clean_tag, {
                        sheets.ALLIANCE_EXTRA[0]: dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
                        sheets.ALLIANCE_EXTRA[1]: f"{label} ({actor.id})"})
            await self._log(guild, config, logs.embed(t("roe_pending_admin_confirmed_t"), logs.GREEN, [
                (t("rlog_f_alliance"), f"[{clean_tag}]", True),
                (t("rolelog_f_by"), actor.mention, True),
            ], description=t("roe_pending_admin_confirmed_log", user=actor.mention, tag=clean_tag)))
            await interaction.followup.send(t("roe_pending_admin_confirmed_reply", tag=clean_tag), ephemeral=True)
        else:
            await self._log(guild, config, logs.embed(t("roe_pending_admin_revoked_t"), logs.ORANGE, [
                (t("rlog_f_alliance"), f"[{clean_tag}]", True),
                (t("rolelog_f_by"), actor.mention, True),
            ], description=t("roe_pending_admin_revoked_log", user=actor.mention, tag=clean_tag)))
            await interaction.followup.send(t("roe_pending_admin_revoked_reply", tag=clean_tag), ephemeral=True)

    async def _log(self, guild: discord.Guild, config: Dict[str, str], entry: discord.Embed):
        """Nur Probleme (Forum nicht anlegbar) - in den Admin-Kanal."""
        channel = admin_channel(guild, config)
        if channel is not None:
            try:
                await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
            except discord.HTTPException as exc:
                log.warning("RoE-Log nicht beschreibbar: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(RoeCog(bot))
