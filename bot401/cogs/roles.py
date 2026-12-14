"""
401-Bot - Rollenvergaben der Admirale: vergeben, entziehen, Protokoll (Datenbank, Log; das Blatt Role Assignments
spiegelt der Sheet-Cog).

Vergeben wird über die Webseite (Paket 3); entzogen auch automatisch, wenn jemand die Allianz wechselt oder den Server
verlässt (Paket 2c). Die Discord-Rollen sind globale Ränge - die Zuordnung zur Allianz steht nur in role_grants.
"""
import logging
from typing import Dict, List, Optional

import discord
from discord.ext import commands

from bot401 import db, logs, settings as st
from bot401.cogs.setup import _channel, _role
from bot401.texts import t

log = logging.getLogger("bot401.roles")

NONE_MENTIONS = discord.AllowedMentions.none()


class RolesCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    async def grant(self, guild: discord.Guild, actor: discord.abc.User, member: discord.Member, tag: str,
                    role: str) -> Optional[str]:
        """Rolle für eine Allianz vergeben. Liefert einen Fehlertext oder None."""
        if role not in st.GRANTABLE:
            return t("grant_not_allowed")
        config = await db.get_config(guild.id)
        discord_role = _role(guild, config, role)
        if discord_role is None:
            return t("grant_not_configured", role=st.ROLE_KEYS[role])
        limit = st.GRANT_LIMITS.get(role)
        grant_id = await db.add_grant(guild.id, tag, member.id, role, actor.id, limit)
        if grant_id == db.GRANT_LIMIT_REACHED:
            return t("grant_limit", role=st.ROLE_KEYS[role], limit=limit, tag=tag)
        if grant_id is None:
            return t("grant_already", role=st.ROLE_KEYS[role])
        try:
            if discord_role not in member.roles:
                await member.add_roles(discord_role, reason=f"401-Bot: {actor} for [{tag}]")
        except discord.HTTPException as exc:
            await db.revoke_grant(grant_id, self.bot.user.id, "Discord refused")
            log.warning("Rolle %s für %s nicht vergebbar: %s", role, member.id, exc)
            return t("grant_failed", role=st.ROLE_KEYS[role])
        await self._record(guild, config, tag, member, role, "added", actor)
        await self.sync_member_role(guild, member.id, tag, actor)
        return None

    async def revoke(self, guild: discord.Guild, grant: dict, actor: Optional[discord.abc.User], note: str = "") -> bool:
        """Vergabe entziehen; die Discord-Rolle nur, wenn keine andere Vergabe derselben Rolle mehr gilt."""
        by = actor.id if actor else self.bot.user.id
        if not await db.revoke_grant(grant["id"], by, note):
            return False
        config = await db.get_config(guild.id)
        member = guild.get_member(grant["user_id"])
        discord_role = _role(guild, config, grant["role"])
        still = await db.active_grants(guild.id, user_id=grant["user_id"], role=grant["role"])
        if member is not None and discord_role is not None and discord_role in member.roles and not still:
            try:
                await member.remove_roles(discord_role, reason=f"401-Bot: [{grant['tag']}] {note or 'removed'}")
            except discord.HTTPException as exc:
                log.warning("Rolle %s von %s nicht entfernbar: %s", grant["role"], grant["user_id"], exc)
                note = " · ".join(filter(None, (note, t("rolelog_remove_failed"))))   # sichtbar im Rollen-Log
        await self._record(guild, config, grant["tag"], member or discord.Object(grant["user_id"]), grant["role"],
                           "removed", actor, note)
        if member is not None:
            await self.sync_member_role(guild, member.id, grant["tag"], actor)
        return True

    async def sync_member_role(self, guild: discord.Guild, user_id: int, tag: str,
                               actor: Optional[discord.abc.User] = None) -> Optional[str]:
        """Member nur ohne Hauptrang (st.RANK_ROLES): mit Commodore/Admiral weg, ohne wieder dazu - aber nur für
        Verifizierte, die kein Gast sind. Liest die Rollen frisch von Discord (der Cache hinkt nach add/remove_roles
        nach). Liefert "added"/"removed" oder None; jede Änderung steht im Rollen-Log."""
        config = await db.get_config(guild.id)
        member_role = _role(guild, config, "member")
        if member_role is None:
            return None
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return None                                   # nicht mehr auf dem Server
        roles = set(member.roles)
        ranked = any(r in roles for k in st.RANK_ROLES if (r := _role(guild, config, k)))
        verified, guest = _role(guild, config, "verified"), _role(guild, config, "guest")
        if ranked and member_role in roles:
            action, note = "removed", t("rolelog_member_ranked")
        elif (not ranked and member_role not in roles and verified is not None and verified in roles
              and (guest is None or guest not in roles)):
            action, note = "added", t("rolelog_member_unranked")
        else:
            return None
        try:
            if action == "added":
                await member.add_roles(member_role, reason="401-Bot: no main rank anymore")
            else:
                await member.remove_roles(member_role, reason="401-Bot: main rank replaces Member")
        except discord.HTTPException as exc:
            log.warning("Member-Rolle von %s nicht änderbar: %s", user_id, exc)
            return None
        await self._record(guild, config, tag, member, "member", action, actor, note)
        return action

    async def set_guest(self, guild: discord.Guild, user_id: int, guest: bool, tag: Optional[str],
                        actor: Optional[discord.abc.User] = None) -> Optional[str]:
        """Gast (anderer Server) <-> Mitglied von 401 (auch ohne Allianz): Guest geben/nehmen, Member dazu passend
        (mit Hauptrang regelt sync_member_role). Nur für Verifizierte. Liefert "guest"/"member" bei einer Änderung."""
        config = await db.get_config(guild.id)
        guest_role, member_role = _role(guild, config, "guest"), _role(guild, config, "member")
        verified = _role(guild, config, "verified")
        if guest_role is None or verified is None:
            return None
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return None
        if verified not in member.roles or guest == (guest_role in member.roles):
            return None
        label = tag or "–"
        take = [member_role] if guest and member_role is not None and member_role in member.roles else []
        try:
            if guest:
                await member.add_roles(guest_role, reason="401-Bot: player of another server")
                if take:
                    await member.remove_roles(*take, reason="401-Bot: player of another server")
            else:
                await member.remove_roles(guest_role, reason="401-Bot: player of server 401")
        except discord.HTTPException as exc:
            log.warning("Guest-Rolle von %s nicht änderbar: %s", user_id, exc)
            return None
        note = t("rolelog_guest_other" if guest else "rolelog_guest_home")
        await self._record(guild, config, label, member, "guest", "added" if guest else "removed", actor, note)
        if take:
            await self._record(guild, config, label, member, "member", "removed", actor, note)
        if not guest:
            await self.sync_member_role(guild, user_id, label, actor)
        return "guest" if guest else "member"

    async def revoke_except(self, guild: discord.Guild, user_id: int, keep_tag: Optional[str], note: str) -> List[dict]:
        """Alle Vergaben der Person entziehen, die nicht zur Allianz keep_tag gehören (Allianzwechsel)."""
        out = []
        for grant in await db.active_grants(guild.id, user_id=user_id):
            if grant["tag"] != keep_tag and await self.revoke(guild, grant, None, note):
                out.append(grant)
        return out

    async def _record(self, guild: discord.Guild, config: Dict[str, str], tag: str, member, role: str, action: str,
                      actor: Optional[discord.abc.User], note: str = ""):
        channel = _channel(guild, config, "log_roles")
        if channel is None:
            return
        added = action == "added"
        entry = logs.embed(t("rolelog_t_added" if added else "rolelog_t_removed"), logs.GREEN if added else logs.ORANGE, [
            (t("nlog_f_member"), f"<@{member.id}>", True), (t("rolelog_f_role"), st.ROLE_KEYS[role], True),
            (t("rlog_f_alliance"), f"[{tag}]", True), (t("rolelog_f_by"), actor.mention if actor else t("by_bot"), True),
            (t("vlog_f_reason"), note, True)])
        try:
            await channel.send(embed=entry, allowed_mentions=NONE_MENTIONS)
        except discord.HTTPException as exc:
            log.warning("Rollen-Log nicht beschreibbar: %s", exc)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        for grant in await db.active_grants(member.guild.id, user_id=member.id):
            await self.revoke(member.guild, grant, None, "left the server")
        await db.delete_member(member.guild.id, member.id)
        rename = self.bot.get_cog("RenameCog")
        if rename is not None:                          # war Admiral/Vize laut Sheet -> Hinweis an die Admins
            await rename.leader_left(member.guild, member, None)


async def setup(bot: commands.Bot):
    await bot.add_cog(RolesCog(bot))
