"""401-Bot - gemeinsame Hilfen für Buttons und Formulare: Fehler freundlich melden statt "Interaktion fehlgeschlagen"."""
import functools
import logging

import discord

from bot401.texts import tu

log = logging.getLogger("bot401")

MAX_UPLOAD_BYTES = 9 * 1024 * 1024   # Upload-Grenze einer Bot-Nachricht (10 MB) mit etwas Luft - größere Bilder nicht laden


def plain(text) -> str:
    """Eingaben von Nutzern in Bot-Nachrichten/Embeds wörtlich zeigen (kein Markdown, keine maskierten Links)."""
    return discord.utils.escape_markdown(str(text or ""))


async def send_error(interaction: discord.Interaction):
    try:
        if interaction.response.is_done():
            await interaction.followup.send(tu(interaction, "error"), ephemeral=True)
        else:
            await interaction.response.send_message(tu(interaction, "error"), ephemeral=True)
    except discord.HTTPException:
        pass


def guarded(fn):
    """Für callback(self, interaction, ...) von Buttons (auch DynamicItem): Fehler loggen und dem Nutzer melden."""
    @functools.wraps(fn)
    async def wrapper(self, interaction: discord.Interaction, *args, **kwargs):
        try:
            return await fn(self, interaction, *args, **kwargs)
        except Exception:
            log.exception("Fehler bei %s", getattr(interaction, "data", {}).get("custom_id", fn.__qualname__))
            await send_error(interaction)
    return wrapper


def loop_safe(fn):
    """Für tasks.loop-Durchläufe: ein Fehler wird geloggt, die Schleife läuft im nächsten Durchlauf weiter (ohne
    diesen Schutz beendet discord.py die Schleife bei einer unerwarteten Exception bis zum Neustart)."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except Exception:
            log.exception("Schleife %s fehlgeschlagen - nächster Durchlauf", fn.__qualname__)
    return wrapper


class SafeView(discord.ui.View):
    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item):
        log.exception("Fehler bei %s", getattr(item, "custom_id", item), exc_info=error)
        await send_error(interaction)
