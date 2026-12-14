"""
401-Bot - Start.

    python -m bot401.main

Umgebung: DISCORD_TOKEN (Pflicht), BOT401_GUILD (Live) bzw. BOT401_DEV_GUILD (Test-Server; nur damit läuft auch
bot401.devtools) - Pflicht: Server-ID, auf dem die Befehle erscheinen (nie global). GOOGLE_SHEET_ID und GOOGLE_CREDENTIALS_FILE
(Dienstkonto-Schlüssel, als Docker-Secret). BOT401_DB_FILE (optional).
"""
import logging
import math
import os
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import db
from bot401.texts import tu
from bot401.util import loop_safe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot401")

HEARTBEAT_FILE = "/tmp/bot401_heartbeat"     # Docker-Healthcheck prüft das Alter dieser Datei
WATCHDOG_SECONDS = 600                     # so lange ohne Discord-Verbindung -> Prozess beenden, Docker startet neu
COGS = ["bot401.cogs.setup", "bot401.cogs.sheet", "bot401.cogs.roles", "bot401.cogs.verify",
        "bot401.cogs.rename", "bot401.cogs.roe", "bot401.cogs.reports",
        "bot401.cogs.draft", "bot401.cogs.games", "bot401.cogs.votes",
        "bot401.cogs.rules", "bot401.cogs.rulechange", "bot401.cogs.linking"]


class Bot401(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True              # Rollen, Nicknames, Allianz am [TAG] im Nickname
        intents.message_content = True      # nur für die Spiele-Kanäle (Paket 10); im Developer Portal einschalten
        super().__init__(command_prefix=commands.when_mentioned, intents=intents,
                         allowed_mentions=discord.AllowedMentions.none())
        self._last_connected = time.monotonic()

    async def setup_hook(self):
        db.init()
        for cog in COGS:
            await self.load_extension(cog)
        self.tree.on_error = on_app_command_error
        dev_guild = (os.environ.get("BOT401_GUILD") or os.environ.get("BOT401_DEV_GUILD") or "").strip()
        # Nur auf dem eigenen Server: Sheet, Datenbank und Admin-Prüfungen gelten für genau einen Server
        guild = discord.Object(int(dev_guild))
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        log.info("%d Befehle auf dem Server %s angemeldet.", len(synced), dev_guild)
        self.heartbeat.start()
        from bot401.api import Api
        self.api_runner = await Api(self).start()

    async def close(self):
        self.heartbeat.cancel()
        if getattr(self, "api_runner", None) is not None:
            await self.api_runner.cleanup()
        if getattr(self, "web", None) is not None and not self.web.closed:
            await self.web.close()
        await super().close()

    async def on_ready(self):
        log.info("401-Bot online als %s auf %d Server(n) - bereit.", self.user, len(self.guilds))

    @tasks.loop(seconds=30)
    @loop_safe
    async def heartbeat(self):
        """Lebenszeichen, solange der Bot verbunden ist; Watchdog bei dauerhaftem Verbindungsverlust."""
        if self.is_ready() and not self.is_closed() and math.isfinite(self.latency):
            self._last_connected = time.monotonic()
            try:
                with open(HEARTBEAT_FILE, "w") as fh:
                    fh.write(str(int(time.time())))
            except OSError as exc:
                log.warning("Heartbeat-Datei nicht schreibbar: %s", type(exc).__name__)
        elif time.monotonic() - self._last_connected > WATCHDOG_SECONDS:
            log.error("Seit %d s keine Verbindung zu Discord - Neustart über Docker.", WATCHDOG_SECONDS)
            os._exit(1)


async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CheckFailure):
        return                                  # Ablehnung wurde schon beantwortet (interaction_check)
    log.exception("Fehler in /%s", interaction.command.qualified_name if interaction.command else "?",
                  exc_info=error)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(tu(interaction, "error"), ephemeral=True)
        else:
            await interaction.response.send_message(tu(interaction, "error"), ephemeral=True)
    except discord.HTTPException:
        pass


def main():
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("DISCORD_TOKEN fehlt (.env.401 bzw. .env.401-test)")
    if not (os.environ.get("BOT401_GUILD") or os.environ.get("BOT401_DEV_GUILD") or "").strip():
        raise SystemExit("BOT401_GUILD bzw. BOT401_DEV_GUILD fehlt - der 401-Bot arbeitet nur auf einem Server")
    Bot401().run(token, log_handler=None)


if __name__ == "__main__":
    main()
