"""
401-Bot - feste Nachrichten (Panels) mit Buttons, die Neustarts überleben.

Jeder Button hat eine feste custom_id "b401:panel:<art>"; als DynamicItem registriert findet discord.py nach einem
Neustart den passenden Code allein über die custom_id. Die Module tragen ihre Funktion in HANDLERS ein.
"""
import logging

import discord

from bot401 import db, settings as st
from bot401.texts import multi, t
from bot401.util import guarded

log = logging.getLogger("bot401.panels")
HANDLERS = {}
PANELS = {
    # Art: (Kanal-Schlüssel, Titel, Text, Button, Emoji, Farbe)
    "verify": ("verification", "panel_verify_title", "panel_verify_text", "panel_verify_button", "✅",
               discord.Color.green()),
    "name": ("update_name", "panel_name_title", "panel_name_text", "panel_name_button", "✏️", discord.Color.blurple()),
    "report": ("report_panel", "panel_report_title", "panel_report_text", "panel_report_button", "🚨",
               discord.Color.red()),
    "roe": ("roe_confirm", "panel_roe_title", "panel_roe_text", "panel_roe_button", "📜", discord.Color.blue()),
    "senate": ("senate_proposals", "panel_senate_title", "panel_senate_text", "panel_senate_button", "🏛️",
               discord.Color.gold()),
    "admiral": ("admiral_proposals", "panel_admiral_title", "panel_admiral_text", "panel_admiral_button", "⚓",
                discord.Color.gold()),
    # eigener Kanal der Admins (Nutzer 2026-12-12: nicht im Log-Kanal); der Button prüft selbst, ob ein Admin klickt
    "admin": ("admin_votes", "panel_admin_title", "panel_admin_text", "panel_admin_button", "🗳️",
              discord.Color.dark_gold()),
}


# Guide-Sprachzeile auf den Mitglieder-Panels (Paket 1.3; wie auf den Info-Karten): Panel -> Abschnitt der Anleitung
GUIDE = "https://401.gladi.de/guide"
GUIDE_LANGS = ("en", "de", "fr", "es", "it", "ru")
GUIDE_ANCHOR = {"verify": "verification", "name": "verification", "report": "roe-reports",
                "roe": "roe-confirmation", "senate": "senate", "admiral": "senate"}


def guide_line(anchor: str) -> str:
    return "🌐 Guide: " + " · ".join(f"[{code.upper()}]({GUIDE}?lang={code}#{anchor})" for code in GUIDE_LANGS)


# Panels, die jeder sieht und die Mitglieder aller Sprachen ansprechen: Text in allen Server-Sprachen untereinander
# (der Button bleibt englisch; alles nach dem Klick erscheint in der Discord-Sprache der Person)
MULTILINGUAL = {"verify", "name"}

# weitere Buttons einer festen Nachricht: Art -> [(Zusatz, Button-Text, Emoji)]; HANDLERS-Schlüssel "<art>:<zusatz>"
EXTRA = {
    "name": [("pronouns", "panel_pronouns_button", "🏷️")],
    "senate": [("rules", "panel_rules_button", "📜")],
    "admiral": [("rules", "panel_rules_button", "📜")],
    "admin": [("queue", "panel_queue_button", "📋")],
}


class PanelButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r"b401:panel:(?P<kind>[a-z]+)(?::(?P<extra>[a-z]+))?"):
    def __init__(self, kind: str, extra: str = None):
        if extra:
            _, label, emoji = next(e for e in EXTRA[kind] if e[0] == extra)
            style, custom_id = discord.ButtonStyle.secondary, f"b401:panel:{kind}:{extra}"
        else:
            _, _, _, label, emoji, _ = PANELS[kind]
            style, custom_id = discord.ButtonStyle.success, f"b401:panel:{kind}"
        super().__init__(discord.ui.Button(label=t(label), emoji=emoji, style=style, custom_id=custom_id))
        self.kind, self.extra = kind, extra

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        if match["kind"] not in PANELS or (match["extra"] and match["extra"] not in
                                           [e[0] for e in EXTRA.get(match["kind"], [])]):
            raise ValueError(match["kind"])
        return cls(match["kind"], match["extra"])

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await HANDLERS[f"{self.kind}:{self.extra}" if self.extra else self.kind](interaction)


def panel_message(kind: str):
    _, title, text, _, _, color = PANELS[kind]
    view = discord.ui.View(timeout=None)
    view.add_item(PanelButton(kind))
    for extra, _label, _emoji in EXTRA.get(kind, []):
        view.add_item(PanelButton(kind, extra))
    description = multi(text) if kind in MULTILINGUAL else t(text)
    if kind in GUIDE_ANCHOR:
        description = f"{description}\n\n{guide_line(GUIDE_ANCHOR[kind])}"
    return discord.Embed(title=t(title), description=description, color=color), view


async def post_panels(guild: discord.Guild):
    """Postet die festen Nachrichten oder bearbeitet die vorhandenen. Liefert (gepostet, fehlende Kanäle)."""
    config = await db.get_config(guild.id)
    posted, missing, updates = [], [], {}
    for kind, (channel_key, *_rest) in PANELS.items():
        value = config.get(st.channel_key(channel_key))
        channel = guild.get_channel(int(value)) if value else None
        if channel is None:
            missing.append(st.CHANNEL_KEYS[channel_key])
            continue
        embed, view = panel_message(kind)
        message = None
        try:                                    # Review R17 M7: ein Fehler stoppt nicht die übrigen Panels
            if config.get(f"panel_{kind}"):
                try:
                    message = await channel.fetch_message(int(config[f"panel_{kind}"]))
                    await message.edit(embed=embed, view=view)
                except discord.NotFound:
                    message = None
            if message is None:
                message = await channel.send(embed=embed, view=view)
                updates[f"panel_{kind}"] = str(message.id)
        except discord.HTTPException:
            log.warning("Panel %s in #%s nicht gepostet", kind, channel.name, exc_info=True)
            continue
        posted.append(f"#{channel.name}")
    if updates:
        await db.set_config(guild.id, updates)
    return posted, missing
