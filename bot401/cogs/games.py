"""
401-Bot - Spiele im Off-Topic-Bereich (Paket 10): Counting forever, GIF-Battle, One-word story.

Zuordnung per /setup games (Kanal gesetzt = an). Der Bot liest Texte nur in diesen Kanälen (Message Content Intent)
und speichert keine Inhalte - nur Zählerstand, Rekord, letzte Person und wie oft jemand die Kette gebrochen hat.
Admins und Moderatoren (Nachrichten verwalten im Kanal) sind von allen Löschungen ausgenommen.
Counting: Wird die zuletzt gezählte Zahl gelöscht, postet der Bot sie wieder (Discord kann das Löschen eigener Beiträge
nicht verhindern; ältere Löschungen ließen sich nicht an ihrer Stelle ersetzen). Bearbeitungen bleiben bewusst
unbehandelt (Nutzer 2026-12-07).
"""
import asyncio
import logging
import os
import time
from typing import Dict, Optional

import discord
from discord.ext import commands, tasks

from bot401 import db, games
from bot401 import settings as st
from bot401.cogs.verify import is_admin
from bot401.texts import t
from bot401.util import loop_safe

log = logging.getLogger("bot401.games")
NONE = discord.AllowedMentions.none()
HINT_SECONDS = 10              # Hinweise löschen sich selbst
HINT_GAP = 15                  # höchstens ein Hinweis je Person und Kanal in dieser Zeit (kein Spam)
PREVIEW_WAITS = (3, 5)         # Link ohne Vorschau: nach 3 und nochmals 5 Sekunden erneut prüfen
CATCH_UP = 300                 # nach einem Neustart so viele verpasste Counting-Beiträge nachholen
# Nur Test-Server (E2E): diese Bot-IDs spielen wie normale Mitglieder (sonst überspringt das Spiel Bots und Admins).
TEST_PLAYERS = {int(x) for x in os.getenv("BOT401_TEST_PLAYERS", "").split(",") if x.strip().isdigit()}


def plays(author) -> bool:
    """Wird der Beitrag gewertet? Menschen ja, Bots nur als Test-Spieler."""
    return not author.bot or author.id in TEST_PLAYERS


class GamesCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.channels: Dict[int, Dict[int, str]] = {}    # Server -> Kanal-ID -> Spiel (aus der Konfiguration)
        self.locks: Dict[int, asyncio.Lock] = {}
        self.hints: Dict[tuple, float] = {}
        self.background: set = set()

    async def cog_load(self):
        self.topic_loop.start()

    async def cog_unload(self):
        self.topic_loop.cancel()

    # ---------- Konfiguration ----------
    async def refresh(self, guild: discord.Guild):
        config = await db.get_config(guild.id)
        self.channels[guild.id] = {int(config[st.game_key(g)]): g for g in st.GAME_CHANNELS if config.get(st.game_key(g))}

    def game_of(self, guild_id: Optional[int], channel_id: int) -> Optional[str]:
        return self.channels.get(guild_id, {}).get(channel_id)

    async def configured(self, guild: discord.Guild, game: str, channel: Optional[discord.TextChannel]):
        """Nach /setup games: Zuordnung neu laden; Counting bekommt seine Rangliste (angepinnt)."""
        await self.refresh(guild)
        if game == "counting" and channel is not None:
            state = await db.get_game(guild.id, "counting")
            if not state.get("last_msg") and channel.last_message_id:   # ab jetzt zählen, Älteres nicht nachholen
                await db.set_game(guild.id, "counting", {"last_msg": channel.last_message_id})
            await self.update_board(channel)

    async def set_next(self, guild: discord.Guild, number: int) -> bool:
        """Zählerstand von Hand setzen (Übernahme des heutigen Stands, Korrektur)."""
        channel = self._channel(guild, "counting")
        if channel is None:
            return False
        async with self._lock(channel.id):
            await db.set_game(guild.id, "counting", {"next": number, "last_user": None, "count_msg": None})
        await self.update_board(channel)
        return True

    def _channel(self, guild: discord.Guild, game: str) -> Optional[discord.TextChannel]:
        channel_id = next((c for c, g in self.channels.get(guild.id, {}).items() if g == game), None)
        channel = guild.get_channel(channel_id) if channel_id else None
        return channel if isinstance(channel, discord.TextChannel) else None

    def _lock(self, channel_id: int) -> asyncio.Lock:
        return self.locks.setdefault(channel_id, asyncio.Lock())

    @staticmethod
    def exempt(member, channel: discord.abc.GuildChannel, config: Dict[str, str]) -> bool:
        if not isinstance(member, discord.Member) or member.id in TEST_PLAYERS:
            return False
        perms = channel.permissions_for(member)
        return perms.administrator or perms.manage_messages or is_admin(member, config)

    # ---------- Ereignisse ----------
    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await self.refresh(guild)
            channel = self._channel(guild, "counting")
            if channel is not None:
                self._spawn(self.catch_up(channel))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or not plays(message.author) or message.webhook_id:
            return
        game = self.game_of(message.guild.id, message.channel.id)
        if game is None or message.type not in (discord.MessageType.default, discord.MessageType.reply):
            return
        config = await db.get_config(message.guild.id)
        exempt = self.exempt(message.author, message.channel, config)
        try:
            if game == "counting":
                async with self._lock(message.channel.id):
                    await self.count(message, config, exempt)
            elif game == "gif_battle":
                await self.gif(message, exempt)
            elif game == "one_word_story":
                await self.word(message, exempt)
        except Exception:  # noqa: BLE001 - ein Fehler darf das Spiel nicht anhalten
            log.exception("Spiel %s: Fehler bei Nachricht %s", game, message.id)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent):
        """One-word story: wird ein Beitrag zu mehreren Wörtern bearbeitet, fliegt er raus (Counting: Bearbeitungen
        zählen nicht; GIF-Battle: Vorschauen kommen als Bearbeitung und ändern nichts)."""
        if self.game_of(payload.guild_id, payload.channel_id) != "one_word_story" or "content" not in payload.data:
            return
        message = payload.message
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None or not plays(message.author) or games.one_word(message.content):
            return
        channel = guild.get_channel(payload.channel_id)
        author = guild.get_member(message.author.id) or message.author
        if channel is not None and not self.exempt(author, channel, await db.get_config(guild.id)):
            await self._delete(message)
            await self._hint(message, t("word_only", user=message.author.mention))

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        """Counting: Wird die zuletzt gezählte Zahl gelöscht, postet der Bot sie wieder (mit Person und nächster Zahl),
        damit die Kette sichtbar bleibt - einmal. Ältere Beiträge, Massenlöschungen und das Rundenende lösen nichts aus."""
        if self.game_of(payload.guild_id, payload.channel_id) != "counting":
            return
        guild = self.bot.get_guild(payload.guild_id)
        channel = guild.get_channel(payload.channel_id) if guild else None
        if channel is None:
            return
        async with self._lock(channel.id):
            state = await db.get_game(guild.id, "counting")
            if state.get("count_msg") != str(payload.message_id) or not state.get("last_user"):
                return
            await db.set_game(guild.id, "counting", {"count_msg": None})
            number = int(state.get("next") or 1) - 1
            try:
                await channel.send(t("count_restored", number=number, user=f"<@{state['last_user']}>"),
                                   allowed_mentions=NONE)
            except discord.HTTPException as exc:
                log.warning("Counting: gelöschte Zahl nicht wiederherstellbar: %s", exc)

    # ---------- Counting ----------
    async def count(self, message: discord.Message, config: Dict[str, str], exempt: bool):
        """Einen Beitrag werten (unter der Kanal-Sperre self._lock, damit gleichzeitige Beiträge in Reihenfolge
        laufen)."""
        guild = message.guild
        state = await db.get_game(guild.id, "counting")
        if message.id <= int(state.get("last_msg") or 0):
            return    # schon gewertet (Nachholen nach Neustart) oder vor dem Rundenende abgeschickt: bleibt in der alten Runde
        expected = int(state.get("next") or 1)
        last = int(state.get("last_user") or 0) or None
        verdict, reason = games.count_verdict(message.content, expected, message.author.id, last, exempt,
                                              media=bool(message.attachments or message.stickers))
        if verdict == "ok":
            record = max(int(state.get("record") or 0), expected)
            await db.set_game(guild.id, "counting", {"next": expected + 1, "last_user": message.author.id,
                                                     "record": record, "last_msg": message.id, "count_msg": message.id})
            try:
                await message.add_reaction("✅")
            except discord.HTTPException:
                pass
        elif verdict == "twice":
            await db.set_game(guild.id, "counting", {"last_msg": message.id})
            await self._delete(message)
            await self._hint(message, t("count_twice", user=message.author.mention))
        elif verdict == "repeat":                                     # z. B. zwei tippen gleichzeitig dieselbe Zahl
            await db.set_game(guild.id, "counting", {"last_msg": message.id})
            await self._delete(message)
            await self._hint(message, t("count_repeat", user=message.author.mention, number=expected - 1,
                                        next=expected))
        elif verdict == "reject":                                     # richtige Zahl, aber Link/Bild/zu lang
            await db.set_game(guild.id, "counting", {"last_msg": message.id})
            await self._delete(message)
            await self._hint(message, t("count_reject_" + reason, user=message.author.mention, next=expected))
        elif verdict == "start":                                      # neue Runde, noch nichts gezählt: kein neuer Bruch
            await db.set_game(guild.id, "counting", {"last_msg": message.id})
            await self._delete(message)
            await self._hint(message, t("count_start", user=message.author.mention))
        elif verdict == "ignore":
            await db.set_game(guild.id, "counting", {"last_msg": message.id})
        else:
            await db.set_game(guild.id, "counting", {"last_msg": message.id})
            await self.round_over(message, expected - 1)

    async def round_over(self, message: discord.Message, reached: int):
        """Kette gerissen: Eintrag in der Rangliste, Hinweis posten, bei 1 weiter. Nichts wird gelöscht (wie beim alten
        Bot, Nutzer 2026-12-13) - der Hinweis trennt die Runden, der Beitrag, der die Kette brach, bleibt sichtbar."""
        channel, guild = message.channel, message.guild
        await db.add_game_score(guild.id, "counting", message.author.id)
        await db.set_game(guild.id, "counting", {"count_msg": None})   # alte Zahl löschen stellt nichts mehr her
        text = t("count_round_over", reached=reached, user=message.author.mention)
        board_id = (await db.get_game(guild.id, "counting")).get("board")
        if board_id:                                                  # das Brett bleibt oben angeheftet - Link dorthin
            text += t("count_board_link", url=f"https://discord.com/channels/{guild.id}/{channel.id}/{board_id}")
        note = await channel.send(text, allowed_mentions=NONE)
        await db.set_game(guild.id, "counting", {"next": 1, "last_user": None, "last_msg": note.id})
        await self.update_board(channel)

    async def update_board(self, channel: discord.TextChannel):
        """Leaderboard of Shame: ein angepinnter Beitrag, wird bearbeitet, fehlt er, kommt ein neuer."""
        guild = channel.guild
        state = await db.get_game(guild.id, "counting")
        board = games.shame_board(await db.game_scores(guild.id, "counting"))
        lines = [t("count_board_line", rank=i + 1, user=u, n=n) for i, (u, n) in enumerate(board)]
        embed = discord.Embed(title=t("count_board_title"), color=discord.Color.dark_red(), description="\n\n".join([
            t("count_board_desc"), "\n".join(lines) or t("count_board_empty"),
            t("count_board_stats", record=int(state.get("record") or 0))]))
        board_id = int(state.get("board") or 0)
        try:
            if board_id:
                try:
                    await channel.get_partial_message(board_id).edit(embed=embed, allowed_mentions=NONE)
                    return
                except discord.NotFound:
                    pass
            msg = await channel.send(embed=embed, allowed_mentions=NONE)
            await db.set_game(guild.id, "counting", {"board": msg.id})
            try:
                await msg.pin(reason="401-Bot: Leaderboard of Shame")
            except discord.HTTPException:
                pass
        except discord.HTTPException as exc:
            log.warning("Counting: Rangliste nicht schreibbar: %s", exc)

    async def catch_up(self, channel: discord.TextChannel):
        """Nach einem Neustart: verpasste Beiträge der Reihe nach werten (sonst risse die Kette beim nächsten)."""
        config = await db.get_config(channel.guild.id)
        async with self._lock(channel.id):
            last = int((await db.get_game(channel.guild.id, "counting")).get("last_msg") or 0)
            if not last:
                return
            try:
                async for m in channel.history(limit=CATCH_UP, after=discord.Object(last), oldest_first=True):
                    if plays(m.author) and m.type in (discord.MessageType.default, discord.MessageType.reply):
                        await self.count(m, config, self.exempt(m.author, channel, config))
            except discord.HTTPException as exc:
                log.warning("Counting: Nachholen fehlgeschlagen: %s", exc)
        await self.update_board(channel)                             # Regeltext im Brett aktuell halten

    @tasks.loop(minutes=6)
    @loop_safe
    async def topic_loop(self):
        """Neuer Rekord -> Kanalbeschreibung. Discord erlaubt 2 Änderungen in 10 Minuten - alle 6 Minuten reicht."""
        for guild in self.bot.guilds:
            channel = self._channel(guild, "counting")
            if channel is None:
                continue
            state = await db.get_game(guild.id, "counting")
            record = int(state.get("record") or 0)
            if record and str(record) != state.get("topic_record"):
                try:
                    await channel.edit(topic=t("count_topic", record=record), reason="401-Bot: new counting record")
                    await db.set_game(guild.id, "counting", {"topic_record": record})
                except discord.HTTPException as exc:
                    log.warning("Counting: Kanalbeschreibung nicht änderbar: %s", exc)

    @topic_loop.before_loop
    async def _before_topic(self):
        await self.bot.wait_until_ready()

    # ---------- GIF-Battle ----------
    @staticmethod
    def has_gif(message: discord.Message) -> bool:
        if any(games.attachment_is_gif(a.content_type, a.filename, a.flags.animated) for a in message.attachments):
            return True
        return any(games.embed_is_gif(e.type, e.url or (e.video.url if e.video else None),
                                      e.provider.name if e.provider else None) for e in message.embeds)

    async def gif(self, message: discord.Message, exempt: bool):
        if exempt or self.has_gif(message):
            return
        if games.may_still_get_preview(message.content):
            for wait in PREVIEW_WAITS:
                await asyncio.sleep(wait)
                try:
                    message = await message.channel.fetch_message(message.id)
                except discord.NotFound:
                    return
                if self.has_gif(message):
                    return
        await self._delete(message)
        await self._hint(message, t("gif_only", user=message.author.mention))

    # ---------- One-word story ----------
    async def word(self, message: discord.Message, exempt: bool):
        if exempt:
            return
        async with self._lock(message.channel.id):
            guild = message.guild
            if message.attachments or message.stickers or not games.one_word(message.content):
                await self._delete(message)
                await self._hint(message, t("word_only", user=message.author.mention))
                return
            if (await db.get_game(guild.id, "one_word_story")).get("last_user") == str(message.author.id):
                await self._delete(message)
                await self._hint(message, t("word_twice", user=message.author.mention))
                return
            await db.set_game(guild.id, "one_word_story", {"last_user": message.author.id})

    # ---------- Hilfen ----------
    async def _delete(self, message: discord.Message):
        try:
            await message.delete()
        except discord.HTTPException:
            pass

    async def _hint(self, message: discord.Message, text: str):
        key = (message.channel.id, message.author.id)
        if time.monotonic() - self.hints.get(key, 0) < HINT_GAP:
            return
        self.hints[key] = time.monotonic()
        try:
            await message.channel.send(text, delete_after=HINT_SECONDS, allowed_mentions=NONE)
        except discord.HTTPException:
            pass

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)


async def setup(bot: commands.Bot):
    await bot.add_cog(GamesCog(bot))
