"""
401-Bot - vorübergehendes Modul: Verknüpfung der vorhandenen Mitglieder abschließen (Nutzer 2026-12-13).

Eine einzige Karte im Management-Bereich (Kanal-Schlüssel link_card). Sie zeigt immer ein Verified-Mitglied ohne
Verknüpfung mit stfc.pro, dazu passende stfc.pro-Namen als Vorschlag. Admins blättern mit ◀ ▶ durch die Liste,
wählen einen Vorschlag oder geben Name + Allianzkürzel von Hand ein; verknüpft wird erst nach "Link" in einer
Bestätigung, die nur der Admin sieht. Danach springt die Karte zur nächsten Person.

In der DB steht nur die Nachrichten-ID der Karte; die gezeigte Person steht in den custom_ids der Buttons (überlebt
Neustarts).
Vorschläge kommen aus den Mitgliederlisten der Sheet-Allianzen und der Kürzel in den Profilnamen (im Arbeitsspeicher,
höchstens alle POOL_MAX_AGE neu, mit Pausen zwischen den Abrufen). Unverifizierte fehlen bewusst - die verknüpft die
normale Verifizierung.
"""
import asyncio
import logging
import time
from typing import Dict, List, Optional, Tuple

import discord
from discord.ext import commands

from bot401 import db, linking, logs, names, stfc
from bot401.cogs.setup import _channel, _role
from bot401.cogs.verify import is_admin
from bot401.texts import t, tu
from bot401.util import SafeView, guarded, plain

log = logging.getLogger("bot401.linking")

NONE_MENTIONS = discord.AllowedMentions.none()
POOL_MAX_AGE = 3 * 3600
PAUSE_SECONDS = 1.5
# Karten: "" = Verified ohne Verknüpfung, "n" = weder Verified noch Unverified (Nutzer 2026-12-13, zweite Karte)
KINDS = ("", "n")
CONFIG_MESSAGE = {"": "panel_link", "n": "panel_link_n"}


def server_of(player: stfc.Player) -> Optional[int]:
    """Server wie in der DB: None für 401 (Allianzlisten von 401 kennen ihn nicht), sonst die Nummer."""
    return player.server if player.server and player.server != stfc.HOME_SERVER else None


def player_label(player: stfc.Player) -> str:
    server = server_of(player)
    parts = ([f"[{server}]"] if server else []) + ([f"[{plain(player.tag)}]"] if player.tag else [])
    return " ".join(parts + [f"**{plain(player.name)}**"])


class CardButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"b401:link(?P<kind>n?):(?P<act>prev|next|manual|refresh|unverify):(?P<uid>\d+)"):
    STYLES = {"prev": ("link_btn_prev", "◀️", discord.ButtonStyle.secondary),
              "next": ("link_btn_next", "▶️", discord.ButtonStyle.secondary),
              "manual": ("link_btn_manual", "✏️", discord.ButtonStyle.primary),
              "refresh": ("link_btn_refresh", "🔄", discord.ButtonStyle.secondary),
              "unverify": ("link_btn_unverify", "🚪", discord.ButtonStyle.danger)}

    def __init__(self, act: str, uid: int, disabled: bool = False, kind: str = ""):
        label, emoji, style = self.STYLES[act]
        super().__init__(discord.ui.Button(label=t(label), emoji=emoji, style=style, disabled=disabled,
                                           custom_id=f"b401:link{kind}:{act}:{uid}"))
        self.act, self.uid, self.kind = act, uid, kind

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["uid"]), kind=match["kind"])

    @guarded
    async def callback(self, interaction: discord.Interaction):
        cog: Optional["LinkingCog"] = interaction.client.get_cog("LinkingCog")
        if cog is not None and await cog.admin_ok(interaction):
            await cog.on_button(interaction, self.act, self.uid, self.kind)


class PickSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"b401:link(?P<kind>n?):pick:(?P<uid>\d+)"):
    def __init__(self, uid: int, options: Optional[List[discord.SelectOption]] = None, kind: str = ""):
        super().__init__(discord.ui.Select(custom_id=f"b401:link{kind}:pick:{uid}", placeholder=t("link_pick"),
                                           options=options or [discord.SelectOption(label="-", value="0")]))
        self.uid, self.kind = uid, kind

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match):
        return cls(int(match["uid"]), kind=match["kind"])

    @guarded
    async def callback(self, interaction: discord.Interaction):
        cog: Optional["LinkingCog"] = interaction.client.get_cog("LinkingCog")
        if cog is not None and await cog.admin_ok(interaction):
            await cog.on_pick(interaction, self.uid, int(interaction.data["values"][0]), self.kind)


class ConfirmView(SafeView):
    """Bestätigung, die nur der klickende Admin sieht."""

    def __init__(self, cog: "LinkingCog", admin_id: int, uid: int, player: stfc.Player,
                 card: Optional[discord.Message]):
        super().__init__(timeout=600)
        self.cog, self.admin_id, self.uid, self.player, self.card = cog, admin_id, uid, player, card
        ok = discord.ui.Button(label=t("link_btn_confirm"), emoji="🔗", style=discord.ButtonStyle.success)
        no = discord.ui.Button(label=t("link_btn_cancel"), style=discord.ButtonStyle.secondary)
        ok.callback, no.callback = self.confirm, self.cancel
        self.add_item(ok)
        self.add_item(no)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.admin_id

    async def confirm(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content=t("link_working"), embed=None, view=None)
        text = await self.cog.link(interaction, self.uid, self.player, self.card)
        await interaction.edit_original_response(content=text)

    async def cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content=t("link_cancelled"), embed=None, view=None)


class HintView(SafeView):
    """Handeingabe ohne exakten Treffer: ähnliche Namen aus der Allianz zur Auswahl."""

    def __init__(self, cog: "LinkingCog", admin_id: int, uid: int, hints: List[stfc.Player],
                 card: Optional[discord.Message]):
        super().__init__(timeout=600)
        self.cog, self.admin_id, self.uid, self.card = cog, admin_id, uid, card
        self.hints = {str(p.player_id): p for p in hints}
        select = discord.ui.Select(placeholder=t("link_pick"), options=[
            discord.SelectOption(label=f"[{p.tag}] {p.name}"[:100], value=str(p.player_id),
                                 description=f"{p.rank} · Lvl {p.level}"[:100]) for p in hints])
        select.callback = self.pick
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.admin_id

    async def pick(self, interaction: discord.Interaction):
        self.stop()
        player = self.hints[interaction.data["values"][0]]
        member = interaction.guild.get_member(self.uid)
        await interaction.response.edit_message(
            content=None, embed=await self.cog.confirm_embed(member, player),
            view=ConfirmView(self.cog, self.admin_id, self.uid, player, self.card))


class ManualModal(discord.ui.Modal):
    def __init__(self, cog: "LinkingCog", uid: int, card: Optional[discord.Message]):
        super().__init__(title=t("link_manual_title"))
        self.cog, self.uid, self.card = cog, uid, card
        self.link = discord.ui.TextInput(label=t("link_manual_link"), placeholder="https://stfc.pro/players/…",
                                         max_length=200, required=False)
        self.name = discord.ui.TextInput(label=t("link_manual_name"), placeholder=t("link_manual_name_hint"),
                                         max_length=40, required=False)
        self.tag = discord.ui.TextInput(label=t("link_manual_tag"), placeholder=t("link_manual_tag_hint"),
                                        max_length=8, required=False)
        self.add_item(self.link)
        self.add_item(self.name)
        self.add_item(self.tag)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.manual(interaction, self.uid, self.name.value, self.tag.value, self.card, self.link.value)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Fehler in der Handeingabe", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


class LinkingCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.pro = stfc.StfcPro()
        self.pool: Dict[str, Optional[Dict[int, stfc.Player]]] = {}
        self.pool_at = 0.0
        self._pool_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
        self._posted = False

    async def cog_load(self):
        self.bot.add_dynamic_items(CardButton, PickSelect)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(CardButton, PickSelect)
        if self._pool_task is not None:
            self._pool_task.cancel()
        await self.pro.close()

    @commands.Cog.listener()
    async def on_ready(self):
        if self._posted:
            return
        self._posted = True
        for guild in self.bot.guilds:
            try:
                await self.post_card(guild)
            except discord.HTTPException as exc:
                log.warning("Verknüpfungskarte nicht postbar: %s", exc)

    # ---------- Daten ----------
    async def queue(self, guild: discord.Guild, config: Dict[str, str], kind: str = "") -> List[Tuple[str, str, int]]:
        """Personen ohne Verknüpfung (ohne Bots), sortiert wie auf der Karte. kind "": mit Verified;
        kind "n": weder Verified noch Unverified (hängen zwischen den Stufen, z. B. nur Member oder gar keine Rolle)."""
        verified, unverified = _role(guild, config, "verified"), _role(guild, config, "unverified")
        if verified is None:
            return []
        linked = {r["user_id"] for r in await db.list_members(guild.id)}
        if kind == "n":
            people = [m for m in guild.members if verified not in m.roles and (unverified is None
                                                                               or unverified not in m.roles)]
        else:
            people = verified.members
        return sorted(linking.sort_key(m.display_name, m.id) for m in people if not m.bot and m.id not in linked)

    def ensure_pool(self, guild: discord.Guild, force: bool = False):
        """Mitgliederlisten im Hintergrund (neu) laden, wenn leer oder zu alt; danach die Karte auffrischen."""
        if self._pool_task is not None and not self._pool_task.done():
            return
        if not force and self.pool and time.time() - self.pool_at < POOL_MAX_AGE:
            return
        self._pool_task = asyncio.create_task(self._load_pool(guild))

    async def _load_pool(self, guild: discord.Guild):
        try:
            alliances = await self.pro.alliances(stale_ok=False)
            if alliances is None:
                return
            config = await db.get_config(guild.id)
            tags = {a[0] for a in await db.load_alliances()}
            for kind in KINDS:
                tags |= {key[0] for key in await self.queue(guild, config, kind) if key[0] != "\uffff"}
            pool = {}
            for tag in sorted(tg for tg in tags if tg in alliances):
                pool[tag] = await self.pro.players(alliances[tag].alliance_id, max_age=POOL_MAX_AGE, stale_ok=True)
                await asyncio.sleep(PAUSE_SECONDS)
            self.pool, self.pool_at = pool, time.time()
            log.info("Verknüpfungskarte: %d Allianzen, %d Spieler geladen", len(pool), len(linking.flatten(pool)))
            for kind in KINDS:
                await self.post_card(guild, only_edit=True, kind=kind)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Mitgliederlisten für die Verknüpfungskarte nicht geladen")

    # ---------- Karte ----------
    async def render(self, guild: discord.Guild, uid: Optional[int], step: int = 0, kind: str = ""
                     ) -> Tuple[discord.Embed, discord.ui.View]:
        config = await db.get_config(guild.id)
        order = await self.queue(guild, config, kind)
        self.ensure_pool(guild)
        current = guild.get_member(uid) if uid else None
        target = linking.neighbour(order, linking.sort_key(current.display_name, current.id) if current else None,
                                   step)
        view = discord.ui.View(timeout=None)
        embed = discord.Embed(title=t("link_title" + kind), color=discord.Color.teal() if not kind
                              else discord.Color.dark_orange())
        pool_note = (t("link_pool", alliances=len(self.pool), players=len(linking.flatten(self.pool)),
                       when=f"<t:{int(self.pool_at)}:R>") if self.pool else t("link_pool_loading"))
        if target is None:
            embed.description = t("link_done" + kind) + ("" if kind else "\n\n" + pool_note)
            view.add_item(CardButton("refresh", 0, kind=kind))
            return embed, view
        member = guild.get_member(target)
        pos = [k[2] for k in order].index(target) + 1
        tag, _rest = linking.split_display(member.display_name)
        hints = [] if kind == "n" else linking.candidates(     # Karte 2 ohne Vorschläge (Nutzer 2026-12-13)
            linking.name_keys(member.display_name, member.global_name, member.name), tag,
            linking.flatten(self.pool).values(), await self._taken(guild))
        embed.description = t("link_desc" + kind, left=len(order), pos=pos) + ("" if kind else "\n\n" + pool_note)
        embed.add_field(name=t("link_f_member"), value=f"{member.mention}\n`@{plain(member.name)}`", inline=True)
        embed.add_field(name=t("link_f_profile"), value=plain(member.display_name), inline=True)
        joined = f"<t:{int(member.joined_at.timestamp())}:D>" if member.joined_at else "–"
        embed.add_field(name=t("link_f_joined"), value=joined, inline=True)
        roles = [r.mention for r in reversed(member.roles) if not r.is_default()]
        embed.add_field(name=t("link_f_roles"), value=" ".join(roles)[:1024] or "–", inline=False)
        if not kind:
            embed.add_field(name=t("link_f_hints"), inline=False, value="\n".join(
                f"`{i}.` [{plain(p.tag)}] **{plain(p.name)}** · {plain(p.rank)} · Lvl {p.level} · {round(score * 100)} %"
                for i, (p, score) in enumerate(hints, 1)) or t("link_no_hints"))
        embed.set_thumbnail(url=member.display_avatar.url)
        if hints:
            view.add_item(PickSelect(member.id, [
                discord.SelectOption(label=f"{i}. [{p.tag}] {p.name}"[:100], value=str(p.player_id),
                                     description=f"{p.rank} · Lvl {p.level} · {round(score * 100)} %"[:100])
                for i, (p, score) in enumerate(hints, 1)], kind=kind))
        single = len(order) < 2
        for act in ("prev", "next"):
            view.add_item(CardButton(act, member.id, disabled=single, kind=kind))
        view.add_item(CardButton("manual", member.id, kind=kind))
        if kind == "n":
            view.add_item(CardButton("unverify", member.id, kind=kind))
        view.add_item(CardButton("refresh", member.id, kind=kind))
        return embed, view

    async def _taken(self, guild: discord.Guild) -> set:
        return {r["player_id"] for r in await db.list_members(guild.id) if r["player_id"]}

    async def post_card(self, guild: discord.Guild, only_edit: bool = False, kind: Optional[str] = None):
        """Karte(n) posten oder die vorhandenen neu zeichnen (gleiche Person, falls sie noch offen ist)."""
        if kind is None:
            for k in KINDS:
                await self.post_card(guild, only_edit, k)
            return
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, "link_card")
        if channel is None:
            return
        message = None
        if config.get(CONFIG_MESSAGE[kind]):
            try:
                message = await channel.fetch_message(int(config[CONFIG_MESSAGE[kind]]))
            except discord.NotFound:
                message = None
        if message is None and only_edit:
            return
        embed, view = await self.render(guild, self._shown(message), kind=kind)
        if message is not None:
            await message.edit(embed=embed, view=view)
            return
        message = await channel.send(embed=embed, view=view, allowed_mentions=NONE_MENTIONS)
        await db.set_config(guild.id, {CONFIG_MESSAGE[kind]: str(message.id)})

    @staticmethod
    def _shown(message: Optional[discord.Message]) -> Optional[int]:
        """Person, die die Karte gerade zeigt (aus der custom_id des ersten Buttons)."""
        for row in (message.components if message else []):
            for child in getattr(row, "children", []):
                cid = getattr(child, "custom_id", "") or ""
                if cid.startswith("b401:link") and cid.rsplit(":", 1)[-1].isdigit():
                    return int(cid.rsplit(":", 1)[-1]) or None
        return None

    @staticmethod
    def _kind(message: Optional[discord.Message]) -> str:
        """Welche Karte (aus den custom_ids): "" oder "n"."""
        for row in (message.components if message else []):
            for child in getattr(row, "children", []):
                cid = getattr(child, "custom_id", "") or ""
                if cid.startswith("b401:linkn:"):
                    return "n"
        return ""

    async def admin_ok(self, interaction: discord.Interaction) -> bool:
        config = await db.get_config(interaction.guild_id)
        if isinstance(interaction.user, discord.Member) and is_admin(interaction.user, config):
            return True
        await interaction.response.send_message(t("admin_only"), ephemeral=True)
        return False

    async def on_button(self, interaction: discord.Interaction, act: str, uid: int, kind: str = ""):
        if act == "unverify":
            await self.unverify(interaction, uid, kind)
            return
        if act == "manual":
            if interaction.guild.get_member(uid) is None:
                await interaction.response.send_message(t("link_gone"), ephemeral=True)
                return
            await interaction.response.send_modal(ManualModal(self, uid, interaction.message))
            return
        if act == "refresh":
            self.ensure_pool(interaction.guild, force=time.time() - self.pool_at > 1800)
        step = {"prev": -1, "next": 1}.get(act, 0)
        embed, view = await self.render(interaction.guild, uid or None, step, kind)
        await interaction.response.edit_message(embed=embed, view=view)

    async def unverify(self, interaction: discord.Interaction, uid: int, kind: str):
        """Zweite Karte: Person in die normale Verifizierung schicken (Rolle Unverified), Karte springt weiter."""
        guild, actor = interaction.guild, interaction.user
        config = await db.get_config(guild.id)
        member, role = guild.get_member(uid), _role(guild, config, "unverified")
        if member is None or role is None:
            await interaction.response.send_message(t("link_gone"), ephemeral=True)
            return
        if role not in member.roles:
            try:
                await member.add_roles(role, reason=f"401-Bot: sent to verification by {actor}")
            except discord.HTTPException as exc:
                log.warning("Unverified für %s nicht vergebbar: %s", uid, exc)
                await interaction.response.send_message(t("link_role_failed"), ephemeral=True)
                return
            roles_cog = self.bot.get_cog("RolesCog")
            if roles_cog is not None:
                await roles_cog._record(guild, config, "–", member, "unverified", "added", actor,
                                        t("link_unverify_note"))
        await self._log(guild, config, logs.embed(t("link_log_unverify"), logs.GREY, [
            (t("nlog_f_member"), member.mention, True), (t("rolelog_f_by"), actor.mention, True)]))
        embed, view = await self.render(guild, uid, 0, kind)
        await interaction.response.edit_message(embed=embed, view=view)
        await interaction.followup.send(t("link_unverify_done", member=member.mention), ephemeral=True)

    async def on_pick(self, interaction: discord.Interaction, uid: int, player_id: int, kind: str = ""):
        player = linking.flatten(self.pool).get(player_id)
        member = interaction.guild.get_member(uid)
        if player is None or member is None:          # Liste neu geladen oder Person weg: Karte neu zeichnen
            embed, view = await self.render(interaction.guild, uid, 0, kind)
            await interaction.response.edit_message(embed=embed, view=view)
            await interaction.followup.send(t("link_stale"), ephemeral=True)
            return
        await interaction.response.send_message(embed=await self.confirm_embed(member, player), ephemeral=True,
                                                view=ConfirmView(self, interaction.user.id, uid, player,
                                                                 interaction.message))

    async def confirm_embed(self, member: Optional[discord.Member], player: stfc.Player) -> discord.Embed:
        who = f"{member.mention} (`{plain(member.display_name)}`)" if member else "–"
        server = server_of(player)
        e = discord.Embed(title=t("link_confirm_title"), color=discord.Color.teal(), description=t(
            "link_confirm", member=who, player=player_label(player),
            nick=plain(names.nickname(server, player.tag or None, player.name))))
        details = [plain(player.rank) if player.rank else t("profile_no_alliance"),
                   f"Server {server or stfc.HOME_SERVER}", f"Lvl {player.level}", f"ID {player.player_id}"]
        e.add_field(name=t("link_f_player"), value=" · ".join(details))
        if names.is_guest(server):
            e.add_field(name="​", value=t("link_guest_note", server=server), inline=False)
        if member is not None:
            verified = _role(member.guild, await db.get_config(member.guild.id), "verified")
            if verified is not None and verified not in member.roles:
                e.add_field(name="​", inline=False, value=t(
                    "link_verify_note", role="Guest" if names.is_guest(server) else "Member"))
        return e

    async def manual(self, interaction: discord.Interaction, uid: int, raw_name: str, raw_tag: str,
                     card: Optional[discord.Message], raw_link: str = ""):
        await interaction.response.defer(ephemeral=True, thinking=True)
        member = interaction.guild.get_member(uid)
        if (raw_link or "").strip():                  # Spielerseite: auch ohne Allianz und von anderen Servern
            player_id = stfc.profile_id(raw_link)
            if player_id is None:
                await interaction.followup.send(t("profile_bad"), ephemeral=True)
                return
            player = await self.pro.profile(player_id, max_age=0, stale_ok=False)
            if player is None:
                await interaction.followup.send(t("profile_not_found", id=player_id), ephemeral=True)
                return
            await interaction.followup.send(embed=await self.confirm_embed(member, player), ephemeral=True,
                                            view=ConfirmView(self, interaction.user.id, uid, player, card))
            return
        try:
            tag, name = names.clean_tag(raw_tag), names.clean_name(raw_name)
        except ValueError:
            tag = name = None
        if not tag or not name:
            await interaction.followup.send(t("link_manual_bad"), ephemeral=True)
            return
        alliances = await self.pro.alliances(stale_ok=False)
        if alliances is None:
            await interaction.followup.send(t("link_unavailable"), ephemeral=True)
            return
        info = alliances.get(tag)
        if info is None:
            await interaction.followup.send(t("link_no_alliance", tag=plain(tag)), ephemeral=True)
            return
        players = await self.pro.players(info.alliance_id, max_age=0, stale_ok=False)
        if players is None:
            await interaction.followup.send(t("link_unavailable"), ephemeral=True)
            return
        if self.pool:
            self.pool[tag] = players
        player = stfc.find(players, name)
        if player is not None:
            await interaction.followup.send(embed=await self.confirm_embed(member, player), ephemeral=True,
                                            view=ConfirmView(self, interaction.user.id, uid, player, card))
            return
        taken = await self._taken(interaction.guild)
        hints = [p for p in stfc.suggestions(players, name, limit=10) if p.player_id not in taken][:5]
        if not hints:
            await interaction.followup.send(t("link_not_found", name=plain(name), tag=plain(tag)), ephemeral=True)
            return
        await interaction.followup.send(t("link_not_found_hints", name=plain(name), tag=plain(tag)), ephemeral=True,
                                        view=HintView(self, interaction.user.id, uid, hints, card))

    # ---------- Verknüpfen ----------
    async def link(self, interaction: discord.Interaction, uid: int, player: stfc.Player,
                   card: Optional[discord.Message]) -> str:
        guild, actor = interaction.guild, interaction.user
        async with self._lock:
            config = await db.get_config(guild.id)
            member = guild.get_member(uid)
            if member is None:
                return t("link_gone")
            if await db.get_member(guild.id, uid):
                return t("link_already", member=member.mention)
            other = await db.member_by_player(guild.id, player.player_id)
            if other:
                return t("link_player_taken", player=plain(player.name), member=f"<@{other['user_id']}>")
            server, tag = server_of(player), player.tag or None
            await db.save_member(guild.id, uid, server, tag, player.name, player.player_id, actor.id)
        guest = names.is_guest(server)
        notes = []
        nick = names.nickname(server, tag, player.name)
        before = member.display_name
        if before != nick:
            try:
                await member.edit(nick=nick, reason=f"401-Bot: linked with stfc.pro by {actor}")
            except discord.HTTPException:
                notes.append(t("approved_nick_failed", nick=nick))
        roles_cog, rename = self.bot.get_cog("RolesCog"), self.bot.get_cog("RenameCog")
        given = await self._verify_roles(guild, config, member, guest, actor, roles_cog, notes)
        keep = tag if not guest else None
        revoked = await roles_cog.revoke_except(guild, uid, keep, "linked to another alliance") if roles_cog else []
        if roles_cog is not None:                      # anderer Server <-> 401: Guest/Member tauschen
            await roles_cog.set_guest(guild, uid, guest, tag, actor)
        note = await rename.leader_roles(guild, config, tag or "–", [uid], actor) if rename else ""
        notes += [note] if note else []
        if rename is not None and not guest:
            await rename.resolve_pending_admiral_links(guild)
        if given and roles_cog is not None:            # Member dazu (ohne Hauptrang, kein Gast)
            await roles_cog.sync_member_role(guild, uid, tag or "–", actor)
        await self._log(guild, config, logs.embed(t("link_log_title"), logs.GREEN, [
            (t("nlog_f_member"), member.mention, True),
            (t("link_f_player"), f"{player_label(player)} ({player.player_id})", True),
            (t("rolelog_f_by"), actor.mention, True),
            (t("nlog_f_old"), f"`{before}`", True), (t("vlog_f_nick"), f"`{nick}`", True),
            (t("vlog_f_roles"), ", ".join(r.mention for r in given), True),
            (t("nlog_f_removed"), ", ".join(f"{g['role'].title()} [{g['tag']}]" for g in revoked), False),
            *[(t("vlog_f_note"), n, False) for n in notes]]))
        log.info("Verknüpft von %s: %s -> [%s] %s (%s)", actor.id, uid, player.tag, player.name, player.player_id)
        if card is not None:
            try:
                embed, view = await self.render(guild, uid, 0, self._kind(card))
                await card.edit(embed=embed, view=view)
            except discord.HTTPException as exc:
                log.warning("Verknüpfungskarte nicht aktualisiert: %s", exc)
        return t("link_linked", member=member.mention, player=player_label(player)) + \
            "".join(f"\n{n}" for n in notes)

    async def _verify_roles(self, guild: discord.Guild, config: Dict[str, str], member: discord.Member, guest: bool,
                            actor: discord.abc.User, roles_cog, notes: List[str]) -> List[discord.Role]:
        """Zweite Karte: wer noch nicht Verified ist, bekommt mit dem Verknüpfen Verified (+ Guest für andere Server;
        Member gibt danach sync_member_role), Unverified fällt weg - wie bei einer Freigabe im Ticket."""
        verified = _role(guild, config, "verified")
        if verified is None or verified in member.roles:
            return []
        give = [r for k in ("verified", "guest" if guest else None) if k and (r := _role(guild, config, k))]
        take = [r for k in ("unverified",) if (r := _role(guild, config, k)) and r in member.roles]
        try:
            await member.add_roles(*give, reason=f"401-Bot: verified via the linking card by {actor}")
            if take:
                await member.remove_roles(*take, reason=f"401-Bot: verified via the linking card by {actor}")
        except discord.HTTPException as exc:
            log.warning("Verified für %s nicht vergebbar: %s", member.id, exc)
            notes.append(t("link_role_failed"))
            return []
        if roles_cog is not None:
            for role, key in [(r, "verified" if r == verified else "guest") for r in give]:
                await roles_cog._record(guild, config, "–", member, key, "added", actor, t("link_verify_log"))
        return give

    async def _log(self, guild: discord.Guild, config: Dict[str, str], entry: discord.Embed):
        channel = _channel(guild, config, "log_verification")
        if channel is None:
            return
        try:
            await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Log nicht beschreibbar: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(LinkingCog(bot))
