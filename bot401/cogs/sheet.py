"""
401-Bot - Google Sheet einlesen: beim Start, alle N Minuten (Config: "Sync interval (minutes)") und per /sync.

Fehlende Blätter legt der Bot beim ersten Lauf an. Role Assignments und Members spiegeln den Ist-Zustand der Datenbank:
einmal pro Minute neu aufgebaut und nur bei Änderung komplett neu geschrieben. Gültige Zeilen werden übernommen, fehlerhafte übersprungen und als
Liste in den RoE-Reports-Log gemeldet (nur wenn sich die Liste ändert). Ist das Sheet gar nicht lesbar, bleibt der
letzte gültige Stand aus der Datenbank in Kraft.

Server Ranking: einmal täglich (RANKING_AT) die Allianzen von Server 401 laut stfc.pro (Platz, Kürzel, Name, Power,
Spielerzahl), beim Start zusätzlich, falls das Blatt noch nie geschrieben wurde; geschrieben wird nur, wenn sich etwas
geändert hat. Ist stfc.pro nicht erreichbar, bleibt der letzte Stand stehen.
"""
import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
from typing import Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import db, sheets, stfc
from bot401.cogs.setup import admin_channel
from bot401.texts import t
from bot401.util import fit_lines, loop_safe

log = logging.getLogger("bot401.sheet")
RANKING_AT = dt.time(13, 0, tzinfo=dt.timezone.utc)   # stfc.pro hatte am 2026-12-14 den Stand 12:20 UTC
UPDATE = "update:"           # Warteschlangen-Eintrag "Zellen ändern" statt "Zeile anhängen"


class PendingSheetWrites(Exception):
    """Vorgemerkte Änderungen ließen sich nicht schreiben - dann das Sheet nicht einlesen (letzter Stand bleibt)."""


class SheetCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        sheet_id = os.environ.get("GOOGLE_SHEET_ID", "").strip()
        creds = os.environ.get("GOOGLE_CREDENTIALS_FILE", "").strip()
        self.client: Optional[sheets.SheetClient] = sheets.SheetClient(creds, sheet_id) if sheet_id and creds else None
        self._layout_checked = False
        self.alliances: Dict[str, sheets.Alliance] = {}
        self.report_types: List[str] = []
        self.settings: Dict[str, int] = {}
        self.pro = stfc.StfcPro()
        self._flush_lock = asyncio.Lock()

    async def cog_load(self):
        await self._load_snapshot()
        self.loop.start()
        self.writer.start()
        self.ranking.start()

    async def cog_unload(self):
        self.loop.cancel()
        self.writer.cancel()
        self.ranking.cancel()
        await self.pro.close()

    # ---------- schreiben: über die Warteschlange in der Datenbank ----------
    async def queue(self, tab: str, row: List[str]):
        """Zeile fürs Sheet vormerken; geschrieben wird spätestens nach einer Minute (übersteht Google-Störungen)."""
        await db.queue_row(tab, [str(v) if v is not None else "" for v in row])

    async def queue_cells(self, tab: str, key: str, values: Dict[str, str]):
        """Zellen einer Zeile ändern (Alliances nach Kürzel, RoE Reports nach ID) - ebenfalls über die Warteschlange."""
        await db.queue_row(UPDATE + tab, [key, json.dumps(values)])

    async def queue_alliance_cells(self, tag: str, values: Dict[str, str]):
        await self.queue_cells(sheets.ALLIANCES, tag, values)

    async def flush(self) -> bool:
        """Vorgemerkte Zeilen schreiben (je Blatt gesammelt, Änderungen einzeln und in Reihenfolge).
        False, wenn Google nicht erreichbar war."""
        if self.client is None:
            return False
        if not hasattr(self, "_flush_lock"):          # auch für Instanzen ohne __init__ (Tests)
            self._flush_lock = asyncio.Lock()
        async with self._flush_lock:          # Schreiber (1 min) und Abgleich (10 min) nie gleichzeitig (Gemini R34)
            pending = await db.pending_rows()
            by_tab: Dict[str, list] = {}
            for row_id, tab, row in pending:
                by_tab.setdefault(tab, []).append((row_id, row))
            for tab, items in sorted(by_tab.items(), key=lambda kv: kv[0].startswith(UPDATE)):  # erst anhängen, dann ändern
                try:
                    if tab.startswith(UPDATE):
                        for row_id, (key, values) in items:
                            if not await self.client.set_cells(tab[len(UPDATE):], key, json.loads(values)):
                                log.warning("Sheet %s: %s nicht gefunden - Änderung verworfen", tab[len(UPDATE):], key)
                            await db.drop_rows([row_id])
                        continue
                    await self.client.append_rows(tab, [row for _, row in items])
                except Exception as exc:  # noqa: BLE001 - beim nächsten Lauf erneut
                    log.warning("Sheet %s nicht beschreibbar (%d Zeilen warten): %s", tab, len(items), exc)
                    return False
                await db.drop_rows([row_id for row_id, _ in items])
            return True

    async def replace_alliance(self, alliance: sheets.Alliance):
        """Allianz sofort mit neuem Stand verwenden (das Sheet wird getrennt über die Warteschlange geändert)."""
        self.alliances[alliance.tag] = alliance
        await db.save_alliances([(a.tag, a.name, a.admiral_name, a.admiral_id, a.deputy_name, a.deputy_id)
                                 for a in self.alliances.values()])

    async def add_alliance(self, alliance: sheets.Alliance):
        """Neue Allianz sofort verwenden und fürs Sheet vormerken (Blatt Alliances bleibt die Quelle)."""
        await self.replace_alliance(alliance)
        await self.queue(sheets.ALLIANCES, [alliance.name, alliance.tag, alliance.admiral_name, str(alliance.admiral_id),
                                            alliance.deputy_name, str(alliance.deputy_id or "")])

    @tasks.loop(minutes=1)
    @loop_safe
    async def writer(self):
        if await db.pending_rows():
            await self.flush()
        await self.mirror()

    # ---------- Ist-Zustand-Blätter ----------
    def _name(self, guild: discord.Guild, user_id: Optional[int]) -> str:
        """Name im Serverprofil (Nutzer 2026-12-13: im Sheet immer dieser, nie der Discord-Kontoname)."""
        if not user_id:
            return ""
        member = guild.get_member(user_id)
        return member.display_name if member else str(user_id)

    async def mirror_rows(self) -> Dict[str, List[List[str]]]:
        """Aktuelle Rollenvergaben und verifizierte Mitglieder als Zeilen (sortiert, damit der Vergleich stabil ist)."""
        day = lambda ts: dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d") if ts else ""
        roles, members = [], []
        for guild in self.bot.guilds:
            for g in await db.active_grants(guild.id):
                roles.append([g["tag"], self._name(guild, g["user_id"]), str(g["user_id"]), g["role"].title(),
                              self._name(guild, g["granted_by"]), day(g["granted_at"])])
            for m in await db.list_members(guild.id):
                members.append([self._name(guild, m["user_id"]), str(m["user_id"]), m["name"], m["tag"] or "",
                                str(m["server"] or ""), day(m["verified_at"]), self._name(guild, m["verified_by"])])
        return {sheets.ROLES: sorted(roles), sheets.MEMBERS: sorted(members, key=lambda r: (r[3], r[2].casefold()))}

    async def mirror(self, force: bool = False) -> List[str]:
        """Geänderte Ist-Zustand-Blätter neu schreiben. Liefert die geschriebenen Blätter."""
        if self.client is None or not self._layout_checked:
            return []
        state, written = await db.get_state(), []
        for tab, rows in (await self.mirror_rows()).items():
            digest = hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]
            if not force and state.get(f"mirror:{tab}") == digest:
                continue
            try:
                await self.client.replace(tab, rows)
            except Exception as exc:  # noqa: BLE001 - nächste Minute erneut
                log.warning("Sheet %s nicht beschreibbar: %s", tab, exc)
                continue
            await db.set_state(**{f"mirror:{tab}": digest})
            written.append(tab)
        return written

    @writer.before_loop
    async def _before_writer(self):
        await self.bot.wait_until_ready()

    # ---------- Server Ranking (stfc.pro) ----------
    async def write_ranking(self, force: bool = False) -> bool:
        """Rangliste von stfc.pro ins Blatt Server Ranking schreiben, wenn sie sich geändert hat. True = geschrieben."""
        if self.client is None or not self._layout_checked:
            return False
        ranking = await self.pro.ranking(stale_ok=False)
        if not ranking:                              # stfc.pro nicht erreichbar: letzter Stand bleibt im Sheet
            return False
        rows = sheets.ranking_rows(ranking)
        digest = hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]
        key = f"mirror:{sheets.RANKING}"
        if not force and (await db.get_state()).get(key) == digest:
            return False
        try:
            await self.client.replace(sheets.RANKING, rows)
        except Exception as exc:  # noqa: BLE001 - nächster Durchlauf erneut
            log.warning("Sheet %s nicht beschreibbar: %s", sheets.RANKING, exc)
            return False
        await db.set_state(**{key: digest})
        return True

    @tasks.loop(time=RANKING_AT)
    @loop_safe
    async def ranking(self):
        await self.write_ranking()

    @ranking.before_loop
    async def _before_ranking(self):
        await self.bot.wait_until_ready()
        for _ in range(60):                          # Blatt noch leer: nach der Blattprüfung beim Start einmal füllen
            if self._layout_checked:
                break
            await asyncio.sleep(10)
        try:
            if f"mirror:{sheets.RANKING}" not in await db.get_state():
                await self.write_ranking()
        except Exception:  # noqa: BLE001 - dann zur festen Uhrzeit
            log.exception("Server Ranking beim Start nicht geschrieben")

    async def _load_snapshot(self):
        """Letzter gültiger Stand aus der Datenbank (auch ohne Netz verfügbar)."""
        self.alliances = {r[0]: sheets.Alliance(r[1], r[0], r[2], r[3], r[4], r[5]) for r in await db.load_alliances()}
        self.report_types, stored = await db.load_config_sheet()
        self.settings = {key: default for key, default, *_ in sheets.SETTINGS.values()} | stored

    async def sync(self) -> str:
        """Sheet einlesen; liefert die Antwort für /sync."""
        if self.client is None:
            return t("sync_failed", reason="GOOGLE_SHEET_ID / GOOGLE_CREDENTIALS_FILE not set")
        try:
            if not self._layout_checked:
                created = await self.client.ensure_layout()
                if created:
                    log.info("Blätter angelegt: %s", ", ".join(created))
                self._layout_checked = True
            if not await self.flush():  # erst Vorgemerktes schreiben, sonst fehlt z. B. eine gerade registrierte Allianz
                raise PendingSheetWrites()  # alter Sheet-Stand würde z. B. einen gerade entfernten Admiral zurückholen
            alliance_rows = await self.client.values(sheets.ALLIANCES)
            config_rows = await self.client.values(sheets.CONFIG)
        except Exception as exc:  # noqa: BLE001 - Netz, Rechte, gelöschtes Blatt: letzter Stand bleibt
            reason = type(exc).__name__
            log.warning("Sheet nicht lesbar: %s", exc)
            await self._report([t("sync_failed", reason=reason)])
            return t("sync_failed", reason=reason)
        problems: List[str] = []
        leaders_before = {tag: (a.admiral_id, a.deputy_id) for tag, a in self.alliances.items()}
        try:
            alliances, errors, broken = sheets.parse_alliances(alliance_rows)
            problems += errors
            have = {a.tag for a in alliances}
            alliances += [self.alliances[tag] for tag in broken if tag in self.alliances and tag not in have]
            for _row_id, tab, row in await db.pending_rows():   # registriert, aber noch nicht im Sheet
                if tab == sheets.ALLIANCES:
                    queued, _e, _b = sheets.parse_alliances([sheets.HEADERS[sheets.ALLIANCES], row])
                    alliances += [q for q in queued if q.tag not in {a.tag for a in alliances}]
            await db.save_alliances([(a.tag, a.name, a.admiral_name, a.admiral_id, a.deputy_name, a.deputy_id)
                                     for a in alliances])
        except ValueError:
            problems.append(f"{sheets.ALLIANCES}: the header row was changed - expected "
                            f"{', '.join(sheets.HEADERS[sheets.ALLIANCES])}. The last valid data is kept.")
        try:
            types, settings, errors = sheets.parse_config(config_rows)
            problems += errors
            if types:
                await db.save_config_sheet(types, settings)
        except ValueError:
            problems.append(f"{sheets.CONFIG}: the header row was changed - expected "
                            f"{', '.join(sheets.CONFIG_TYPES_HEADER)} and {', '.join(sheets.CONFIG_SETTINGS_HEADER)} "
                            f"(column E-F). The last valid data is kept.")
        await self._load_snapshot()
        await self._leaders_changed(leaders_before)
        await db.mark_synced(len(problems))
        minutes = self.settings.get("sync_minutes", 10)
        if self.loop.minutes != minutes:
            self.loop.change_interval(minutes=minutes)
        await self._report(problems)
        reply = t("sync_done", alliances=len(self.alliances), types=len(self.report_types))
        if problems:
            cap = problems[:15]
            full = reply + "\n" + "\n".join(f"• {p}" for p in cap)
            if len(full) <= 2000:
                reply = full
            else:
                shown: List[str] = []
                for p in cap:
                    line = f"• {p}"
                    more = len(problems) - (len(shown) + 1)
                    if len("\n".join([reply] + shown + [line, f"… and {more} more"])) <= 2000:
                        shown.append(line)
                    else:
                        break
                if shown:
                    more = len(problems) - len(shown)
                    reply = "\n".join([reply] + shown + ([f"… and {more} more"] if more else []))
                else:
                    reply = (reply + f"\n• {cap[0]}")[:1999] + "…"
        return reply

    async def _leaders_changed(self, before: Dict[str, tuple]):
        """Admiral oder Stellvertreter im Sheet geändert (z. B. Vize von den Admins eingetragen): Discord-Rollen Admiral/
        Vice Admiral der alten und neuen Personen angleichen."""
        rename = self.bot.get_cog("RenameCog")
        changed: Dict[str, set] = {}
        for tag in set(before) | set(self.alliances):
            a = self.alliances.get(tag)
            now = (a.admiral_id, a.deputy_id) if a else None
            if before.get(tag) != now:
                changed[tag] = {*(before.get(tag) or ()), *(now or ())}
        if rename is None or not changed:
            return
        for guild in self.bot.guilds:
            try:
                config = await db.get_config(guild.id)
                for tag, ids in sorted(changed.items()):
                    await rename.leader_roles(guild, config, tag, sorted(i for i in ids if i), guild.me)
            except Exception:  # noqa: BLE001 - beim nächsten Abgleich bzw. per Klick erneut
                log.exception("Führungsrollen nach Sheet-Änderung nicht angeglichen")

    async def _report(self, problems: List[str]):
        """Probleme im Admin-Kanal melden - nur wenn sich die Liste geändert hat (kein Spam alle 10 Minuten)."""
        digest = hashlib.sha256("\n".join(problems).encode()).hexdigest()[:16]
        state = await db.get_state()
        if state.get("problems_hash", "") == digest or (not problems and not state.get("problems_hash")):
            return
        await db.set_state(problems_hash=digest if problems else "")
        for guild in self.bot.guilds:
            channel = admin_channel(guild, await db.get_config(guild.id))
            if channel is None:
                continue
            if problems:
                embed = discord.Embed(title=t("sync_problems_title"), color=discord.Color.orange(),
                                      description="\n".join(f"• {p}" for p in problems)[:4000])
                embed.set_footer(text=t("sync_problems_footer", minutes=self.settings.get("sync_minutes", 10)))
            else:
                embed = discord.Embed(description=t("sync_problems_none"), color=discord.Color.green())
            try:
                await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException as exc:
                log.warning("Log-Kanal nicht beschreibbar: %s", exc)

    @tasks.loop(minutes=10)
    @loop_safe
    async def loop(self):
        await self.sync()

    @loop.before_loop
    async def _before_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="sync", description="Read the Google Sheet now (admins only)")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def sync_command(self, interaction: discord.Interaction):
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(fit_lines((await self.sync()).split("\n")), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(SheetCog(bot))
