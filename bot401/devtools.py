"""
401-Bot - Werkzeug für den Test-Server (nur mit BOT401_DEV_GUILD, nie auf dem echten Server).

    python -m bot401.devtools seed     # Kanäle/Rollen der Kategorien "401 · …" zuordnen, Test-Allianzen ins Sheet
    python -m bot401.devtools status   # Prüfung wie /setup show

Test-Allianzen (erfunden): ABC (Forum ✅〢abc), XYZ (✅〢xyz), NOF (kein Forum -> unrepresented) - ohne Admiral; der
Server-Owner wird nie als Admiral eingetragen. "seed" sucht zwei Konten auf dem Test-Server über ihre Discord-Namen:
BOT401_DEV_OPERATOR (Betreiber) und BOT401_DEV_TESTER (Tester-Konto), z. B. per `docker exec -e BOT401_DEV_OPERATOR=…`.
"""
import asyncio
import os
import sys

import discord

from bot401 import db, settings as st, sheets
from bot401.cogs.setup import forum_overview, status_lines

CHANNELS = {"update_name": "✏️〢update-name", "report_panel": "🚨〢report-an-issue",
            "unrepresented": "❌〢unrepresented-roe-violations", "log_reports": "📒〢roe-reports-log",
            "log_roles": "📒〢role-change-log", "verification": "✅〢401-verification", "tickets": "verification-tickets",
            "log_verification": "📒〢verification-log", "roe_confirm": "📜〢roe-confirmation",
            "roe_verification": "📜〢roe-verification", "log_admin": "📒〢bot-admin",
            "admin_votes": "🗳️〢admin-votes",
            "territory": "🗺️〢territory-draft", "qoda": "ℹ️〢qoda", "final_allocations": "🏁〢final-allocations",
            "territory_discuss_en": "🇬🇧💬〢draft-discussion-eng", "territory_discuss_de": "🇩🇪💬〢draft-discussion-deut"}
# fehlt ein Kanal, wird er angelegt: (Kategorie, sichtbar für alle lesend?, Admin (401) darf Threads verwalten?)
NEW_CHANNELS = {"verification": ("401 · Support", True, False), "tickets": ("401 · Support", False, True),
                "log_verification": ("401 · Logs", False, False), "roe_confirm": ("401 · Support", True, False),
                "roe_verification": ("401 · Support", True, False), "log_admin": ("401 · Logs", False, False),
                "admin_votes": ("401 · Logs", False, False),
                "territory": ("401 · Territory", True, False), "qoda": ("401 · Territory", True, False),
                "final_allocations": ("401 · Territory", True, False),
                "territory_discuss_en": ("401 · Territory", True, False),
                "territory_discuss_de": ("401 · Territory", True, False)}
CATEGORY = "401 · RoE Reports"
ROLES = {key: f"{label} (401)" for key, label in st.ROLE_KEYS.items()} | {"admin": "Admin (401)"}
# Discord-Kontonamen auf dem Test-Server (Betreiber + Tester-Konto), nur für "seed"
OPERATOR, TESTER = os.environ.get("BOT401_DEV_OPERATOR", ""), os.environ.get("BOT401_DEV_TESTER", "")


def test_alliances(ids):
    """Ohne Admiral - den trägt man im Test selbst ein (oder per "Approve + register as Admiral"); nie den Owner."""
    return [["Alpha Brigade", "ABC", "", "", "", ""],
            ["Xeno Yard", "XYZ", "", "", "", ""],
            ["No Forum Fleet", "NOF", "", "", "", ""]]


async def _ensure_roles(guild: discord.Guild):
    for name in ROLES.values():
        if not any(r.name == name for r in guild.roles):
            await guild.create_role(name=name, reason="401-Test: Rolle wie auf dem 401-Server")
            print("  Rolle angelegt:", name)


async def _ensure_channel(guild: discord.Guild, key: str, name: str):
    ch = next((c for c in guild.channels if c.name == name), None)
    if ch is not None or key not in NEW_CHANNELS:
        return ch
    cat_name, public, admin_threads = NEW_CHANNELS[key]
    category = next((c for c in guild.categories if c.name == cat_name), None) or \
        await guild.create_category(cat_name, reason="401-Test: wie auf dem 401-Server")
    admin = next(r for r in guild.roles if r.name == ROLES["admin"])
    read = discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=False,
                                       create_public_threads=False, create_private_threads=False,
                                       send_messages_in_threads=False)
    if key == "tickets":   # alle sehen den Kanal (sonst keine Aufnahme in private Threads), schreiben nur im eigenen Ticket
        read = discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=False,
                                           create_public_threads=False, create_private_threads=False,
                                           send_messages_in_threads=True)
        public = True
    overwrites = {guild.default_role: read if public else discord.PermissionOverwrite(view_channel=False),
                  admin: discord.PermissionOverwrite(view_channel=True, read_message_history=True, send_messages=False,
                                                     manage_threads=admin_threads,
                                                     send_messages_in_threads=admin_threads)}
    ch = await category.create_text_channel(name, overwrites=overwrites, reason="401-Test: wie auf dem 401-Server")
    print("  Kanal angelegt:", name)
    return ch


async def seed(guild: discord.Guild):
    await _ensure_roles(guild)
    values = {}
    for key, name in CHANNELS.items():
        ch = await _ensure_channel(guild, key, name)
        if ch is None:
            raise SystemExit(f"Kanal {name} fehlt")
        values[st.channel_key(key)] = str(ch.id)
    category = next(c for c in guild.categories if c.name == CATEGORY)
    values[st.channel_key("roe_category")] = str(category.id)
    roles = await guild.fetch_roles()                  # frisch, inkl. gerade angelegter Rollen
    for key, name in ROLES.items():
        role = next((r for r in roles if r.name == name), None)
        if role is None:
            raise SystemExit(f"Rolle {name} fehlt")
        values[st.role_key(key)] = str(role.id)
    await db.set_config(guild.id, values)
    print("  Kanäle und Rollen zugeordnet:", len(values))
    from bot401.panels import post_panels
    posted, missing = await post_panels(guild)
    print("  feste Nachrichten:", posted, "| fehlt:", missing or "-")
    client = sheets.SheetClient(os.environ["GOOGLE_CREDENTIALS_FILE"], os.environ["GOOGLE_SHEET_ID"])
    created = await client.ensure_layout()
    print("  Blätter angelegt:", created or "keine (schon vorhanden)")
    rows = await client.values(sheets.ALLIANCES)
    if len(rows) <= 1:
        ids = {m.name: m.id for m in guild.members if m.name in (OPERATOR, TESTER)}
        await client.append_rows(sheets.ALLIANCES, test_alliances(ids))
        print("  Test-Allianzen eingetragen: ABC, XYZ, NOF")
    else:
        print("  Allianzen-Blatt hat schon Einträge:", len(rows) - 1)


async def run(command: str):
    guild_id = int(os.environ["BOT401_DEV_GUILD"])
    client = discord.Client(intents=discord.Intents(guilds=True, members=True))
    done = asyncio.Event()

    @client.event
    async def on_ready():
        try:
            guild = client.get_guild(guild_id)
            if command == "seed":
                await seed(guild)
            config = await db.get_config(guild.id)
            found, without = forum_overview(guild, config, [a[0] for a in await db.load_alliances()])
            print(f"Allianz-Foren: {found} | ohne Forum: {without or '-'}")
            lines = status_lines(guild, config)
            print("Prüfung:", "alles eingerichtet" if not lines else "")
            for line in lines:
                print("  -", line)
        finally:
            done.set()

    async with client:
        task = asyncio.create_task(client.start(os.environ["DISCORD_TOKEN"]))
        await done.wait()
        await client.close()
        task.cancel()


if __name__ == "__main__":
    if not os.environ.get("BOT401_DEV_GUILD"):
        raise SystemExit("Nur für den Test-Server: BOT401_DEV_GUILD fehlt")
    db.init()
    asyncio.run(run(sys.argv[1] if len(sys.argv) > 1 else "status"))
