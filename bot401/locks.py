"""401-Bot - Kanal kurz für alle außer dem Bot sperren (Gebietswahl leeren, Counting nach einem Fehler).

Die alten Rechte stehen in der Datenbank (config "locked_channels"), damit sie auch nach einem Neustart mitten im
Säubern zurückkommen (unlock_leftovers beim Start).
"""
import asyncio
import json
import logging
from typing import Iterable

import discord

from bot401 import db

log = logging.getLogger("bot401")
_saved_lock = asyncio.Lock()          # "locked_channels" ist ein gemeinsamer Eintrag - nicht gleichzeitig ändern


async def lock_channel(channel: discord.TextChannel, reason: str) -> bool:
    """Schreibsperre für alle außer dem Bot. False, wenn Discord sie nicht zulässt (Kanäle verwalten fehlt)."""
    async with _saved_lock:
        saved = json.loads((await db.get_config(channel.guild.id)).get("locked_channels") or "{}")
        old = {str(target.id): ["role" if isinstance(target, discord.Role) else "member", *(p.value for p in ow.pair())]
               for target, ow in channel.overwrites.items()}
        saved.setdefault(str(channel.id), old)                      # schon gesperrt: die ursprünglichen behalten
        await db.set_config(channel.guild.id, {"locked_channels": json.dumps(saved)})
    mute = dict(send_messages=False, send_messages_in_threads=False, create_public_threads=False,
                create_private_threads=False, add_reactions=False)
    overwrites = dict(channel.overwrites)
    for target in list(overwrites) + [channel.guild.default_role]:
        ow = overwrites.get(target, discord.PermissionOverwrite())
        ow.update(**mute)
        overwrites[target] = ow
    overwrites[channel.guild.me] = discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                               read_message_history=True, manage_messages=True)
    try:
        await channel.edit(overwrites=overwrites, reason=reason)
    except discord.HTTPException as exc:
        log.warning("#%s nicht sperrbar (Kanäle verwalten fehlt?): %s", channel.name, exc)
        await unlock_channel(channel.guild, channel.id, restore=False)
        return False
    return True


async def unlock_channel(guild: discord.Guild, channel_id: int, restore: bool = True):
    async with _saved_lock:
        saved = json.loads((await db.get_config(guild.id)).get("locked_channels") or "{}")
        old = saved.get(str(channel_id))
    channel = guild.get_channel(channel_id)
    if restore and old is not None and channel is not None:
        overwrites = {}
        for target_id, (kind, allow, deny) in old.items():
            target = guild.get_role(int(target_id)) if kind == "role" else guild.get_member(int(target_id))
            target = target or discord.Object(int(target_id), type=discord.Role if kind == "role" else discord.Member)
            overwrites[target] = discord.PermissionOverwrite.from_pair(discord.Permissions(allow),
                                                                       discord.Permissions(deny))
        try:
            await channel.edit(overwrites=overwrites, reason="401-Bot: previous permissions")
        except discord.HTTPException as exc:
            log.warning("#%s: alte Rechte nicht wiederherstellbar: %s", channel.name, exc)
            return                                                  # bleibt gemerkt - nächster Start versucht es
    async with _saved_lock:
        saved = json.loads((await db.get_config(guild.id)).get("locked_channels") or "{}")
        saved.pop(str(channel_id), None)
        await db.set_config(guild.id, {"locked_channels": json.dumps(saved) if saved else None})


async def unlock_leftovers(guilds: Iterable[discord.Guild]):
    """Nach einem Neustart: Kanäle, die beim Säubern gesperrt blieben, wieder freigeben."""
    for guild in guilds:
        saved = json.loads((await db.get_config(guild.id)).get("locked_channels") or "{}")
        for channel_id in list(saved):
            log.info("Kanal %s war noch gesperrt - alte Rechte zurück", channel_id)
            await unlock_channel(guild, int(channel_id))
