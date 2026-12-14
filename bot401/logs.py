"""401-Bot - Log-Einträge als Embed im Stil der übrigen Logs auf dem 401-Server (Tickets v2: Titel, kurze Felder
nebeneinander, Zeitstempel)."""
import datetime as dt
from typing import Iterable, Optional, Tuple

import discord

GREEN, ORANGE, RED, GREY, BLUE = 0x2ECC71, 0xE67E22, 0xE74C3C, 0x95A5A6, 0x5865F2


def embed(title: str, color: int, fields: Iterable[Tuple[str, Optional[str], bool]],
          description: Optional[str] = None) -> discord.Embed:
    """fields: (Name, Wert, nebeneinander) - leere Werte werden weggelassen."""
    e = discord.Embed(title=title, color=color, description=description, timestamp=dt.datetime.now(dt.timezone.utc))
    for name, value, inline in fields:
        if value:
            e.add_field(name=name, value=str(value)[:1024], inline=inline)
    return e


def add_status(e: discord.Embed, text: str) -> discord.Embed:
    """Karte nach einem Klick ergänzen (z. B. "✅ Sheet updated by …") - Button verschwindet beim Bearbeiten."""
    e.add_field(name="✅ Done", value=text[:1024], inline=False)
    return e
