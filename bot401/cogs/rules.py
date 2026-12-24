"""
401-Bot - Regelsätze aus der DB (Paket 9b): /rules import, publish, edit, restore, show, language (nur Admins).

- import: liest die heutigen Beiträge eines Kanals (z. B. #🇬🇧〢roe), zeigt die erkannten Abschnitte, speichert nach
  Bestätigung Fassung 1. Der Kanal bleibt unverändert, bis ein Admin /rules publish ausführt.
- publish: postet die neueste Fassung als Beiträge des Bots und löscht danach die alten (auch die der Admins).
- edit / restore: neue Fassung ohne Abstimmung (Tippfehler bzw. Rückgängig), Vermerk im Admin-Kanal und im Archiv.
- Nach einer angenommenen Regeländerung (Abstimmung) übernimmt apply_vote die Änderung, wenn der Abschnitt seit dem
  Vorschlag unverändert ist.
- Übersetzungen: je Sprache ein Kanal (/rules language); der Bot übersetzt selbst über Gemini, prüft den Aufbau und
  versucht es bei einem Fehler stündlich erneut - bis dahin bleibt die alte Übersetzung stehen.
"""
import asyncio
import datetime as dt
import json
import logging
import time
from typing import Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import ai, db, logs, rule_values as rv, rules as rl
from bot401.cogs.setup import _channel, _role, admin_channel
from bot401.cogs.verify import is_admin
from bot401.texts import t
from bot401.util import loop_safe, plain

log = logging.getLogger("bot401.rules")
NONE = discord.AllowedMentions.none()
RULESET_CHOICES = [app_commands.Choice(name=name, value=key) for key, (name, _f) in rl.RULESETS.items()]
LANG_CHOICES = [app_commands.Choice(name=n, value=v) for v, n in
                (("de", "Deutsch"), ("fr", "Français"), ("es", "Español"), ("it", "Italiano"), ("ru", "Русский"),
                 ("off", "off"))]
RETRY = 3600                    # fehlgeschlagene Übersetzung frühestens nach einer Stunde erneut
ARCHIVE_TAG = "Rules"
DAY = 86400
STALE_SEASON = 7 * DAY          # Draft-Season-Start länger vorbei: nicht mehr die kommende Season (2.4)
STARTED = ("launching", "qoda", "running", "paused", "done", "failed")


def when_ts(when: str) -> Optional[float]:
    """drafts.start_date (JJJJMMTTHHMM, UTC) -> Zeitstempel."""
    try:
        return dt.datetime.strptime(when, "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def source_of(row: dict) -> Tuple[str, Optional[int]]:
    """Herkunft einer Fassung aus ihrem Vermerk: (import/vote/edit/restore, Vorschlags-ID)."""
    reason = row.get("reason") or ""
    if row["version"] == 1:
        return "import", None
    if reason.startswith("vote #"):
        number = reason[6:].split(":", 1)[0]
        return "vote", int(number) if number.isdigit() else None
    if reason.startswith("restore of"):
        return "restore", None
    return "edit", None


class ApplyNowButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:rules:now:(?P<rs>[a-z]+):(?P<v>\d+)"):
    """Admin-Log "applies from the next season": Knopf "Apply now (rule 1.4)" (nur Admins, geloggt)."""

    def __init__(self, ruleset: str, version: int):
        super().__init__(discord.ui.Button(label=t("rules_btn_apply_now"), style=discord.ButtonStyle.danger,
                                           custom_id=f"b401:rules:now:{ruleset}:{version}"))
        self.ruleset, self.version = ruleset, version

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["rs"], int(match["v"]))

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("RulesCog").apply_now(interaction, self.ruleset, self.version)


def split_text(text: str, limit: int) -> List[str]:
    """Text an Zeilengrenzen (bevorzugt Leerzeilen) in Teile unter limit teilen."""
    parts, lines = [], text.split("\n")
    while lines:
        if len("\n".join(lines)) <= limit:
            parts.append("\n".join(lines))
            break
        size, cut, best = 0, 0, 0
        for i, line in enumerate(lines):
            size += len(line) + 1
            if size > limit:
                break
            cut = i + 1
            if not line.strip():
                best = i + 1
        cut = best or cut or 1
        parts.append("\n".join(lines[:cut]).rstrip("\n"))
        lines = lines[cut:]
        while lines and not lines[0].strip():
            lines.pop(0)
    return [p for p in parts if p.strip()]


class Confirm(discord.ui.View):
    """Bestätigen/Abbrechen für genau eine Person (kurzlebig, ephemeral)."""

    def __init__(self, user_id: int, action):
        super().__init__(timeout=600)
        self.user_id, self.action = user_id, action

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=t("rules_working"), embed=None, view=None)
        text = await self.action(interaction)
        await interaction.edit_original_response(content=text)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=t("rules_cancelled"), embed=None, view=None)


class EditModal(discord.ui.Modal):
    def __init__(self, cog: "RulesCog", ruleset: str, block: dict, version: int):
        super().__init__(title=t("rules_edit_title", section=block["key"])[:45], timeout=1800)
        self.cog, self.ruleset, self.key, self.version = cog, ruleset, block["key"], version
        self.wording = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=block["text"],
                                            max_length=rl.BLOCK_MAX)
        self.reason = discord.ui.TextInput(max_length=200, placeholder=t("rules_reason_hint"))
        self.add_item(discord.ui.Label(text=t("rules_f_wording"), component=self.wording))
        self.add_item(discord.ui.Label(text=t("rules_f_reason"), component=self.reason))

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.save_edit(interaction, self.ruleset, self.key, self.version, self.wording.value,
                                 self.reason.value.strip())


@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
class RulesCog(commands.GroupCog, group_name="rules", group_description="Rule sets of the server (admins)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._busy: Dict[Tuple[int, str], asyncio.Lock] = {}
        super().__init__()

    async def cog_load(self):
        self.bot.add_dynamic_items(ApplyNowButton)
        self.retry_translations.start()
        self.reconcile.start()

    async def cog_unload(self):
        self.retry_translations.cancel()
        self.reconcile.cancel()

    def lock(self, guild_id: int, ruleset: str) -> asyncio.Lock:
        return self._busy.setdefault((guild_id, ruleset), asyncio.Lock())

    async def current(self, guild_id: int, ruleset: str) -> Optional[Tuple[int, List[dict]]]:
        row = await db.rule_version(guild_id, ruleset)
        return (row["version"], rl.loads(row["blocks"])) if row else None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return False
        return True

    # ---------- veröffentlichen ----------
    async def publish(self, guild: discord.Guild, ruleset: str) -> Tuple[bool, str]:
        """Neueste Fassung posten, danach die alten Beiträge löschen. (ok, Hinweistext)."""
        async with self.lock(guild.id, ruleset):
            rows = await db.rule_posts(guild.id, ruleset)
            cur = await self.current(guild.id, ruleset)
            if "en" not in rows or cur is None:
                return False, t("rules_not_imported")
            channel = guild.get_channel(rows["en"]["channel_id"])
            if channel is None:
                return False, t("rules_channel_gone")
            version, blocks = cur
            try:
                posts = rl.render(ruleset, blocks)
            except ValueError as exc:
                return False, t("rules_render_failed", reason=str(exc))
            sent = []
            try:
                for post in posts:
                    sent.append(await channel.send(post, allowed_mentions=NONE, suppress_embeds=True))
            except discord.HTTPException as exc:
                for m in sent:
                    try:
                        await m.delete()
                    except discord.HTTPException:
                        pass
                return False, t("rules_post_failed", reason=str(exc)[:200])
            failed = await self._delete(channel, json.loads(rows["en"]["message_ids"]))
            await db.set_rule_posts(guild.id, ruleset, "en", message_ids=json.dumps([m.id for m in sent]),
                                    version=version, status="ok")
            for lang in rows:
                if lang != "en":
                    await db.set_rule_posts(guild.id, ruleset, lang, status="pending", tried_at=None)
        if len(rows) > 1:
            asyncio.create_task(self.translate(guild, ruleset))
        text = t("rules_published", version=version, channel=channel.mention, n=len(sent))
        if failed:
            text += "\n" + t("rules_delete_failed", n=len(failed))
        return True, text

    @staticmethod
    async def _delete(channel, ids: List[int]) -> List[int]:
        failed = []
        for mid in ids:
            try:
                await channel.get_partial_message(int(mid)).delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                failed.append(mid)
        return failed

    # ---------- Übersetzungen ----------
    async def translate(self, guild: discord.Guild, ruleset: str):
        """Alle Sprachkanäle auf den veröffentlichten Stand bringen (nur die, deren Stand fehlt oder veraltet ist)."""
        async with self.lock(guild.id, ruleset):
            rows = await db.rule_posts(guild.id, ruleset)
            en = rows.get("en")
            if not en or en["version"] is None:
                return
            row = await db.rule_version(guild.id, ruleset, en["version"])
            blocks = rl.loads(row["blocks"])
            sources = [rl.unwrap(ruleset, p) for p in rl.render(ruleset, blocks)]
            for lang, target in rows.items():
                if lang == "en" or (target["status"] == "ok" and target["version"] == en["version"]):
                    continue
                ok = await self._translate_lang(guild, ruleset, lang, target, sources, en["version"])
                if not ok and target["status"] != "failed":
                    await self._admin(guild, logs.embed(t("ruleslog_t_translation"), logs.ORANGE, [
                        (t("ruleslog_f_ruleset"), rl.RULESETS[ruleset][0], True), (t("ruleslog_f_lang"), lang, True)],
                        t("rules_translation_failed", key="GOOGLE_AI_KEY" if not ai.key() else "-")))

    async def _translate_lang(self, guild: discord.Guild, ruleset: str, lang: str, target: dict, sources: List[str],
                              version: int) -> bool:
        channel = guild.get_channel(target["channel_id"])
        try:
            if channel is None:
                raise ai.AIError("channel")
            posts = []
            for source in sources:
                translated = None
                for _attempt in range(2):
                    nonce = ai.nonce()
                    answer = await ai.ask_json(*rl.translate_input(ruleset, source, lang, nonce), effort="none")
                    candidate = str(answer.get("text") or "").strip("\n")
                    if rl.translation_ok(source, candidate):
                        translated = candidate
                        break
                if translated is None:
                    raise ai.AIError("bad_answer")
                limit = rl.POST_MAX - len(rl.wrap(ruleset, ""))
                posts += [rl.wrap(ruleset, part) for part in split_text(translated, limit)]
            sent = []
            try:
                for post in posts:
                    sent.append(await channel.send(post, allowed_mentions=NONE, suppress_embeds=True))
            except discord.HTTPException:
                for m in sent:
                    try:
                        await m.delete()
                    except discord.HTTPException:
                        pass
                raise ai.AIError("post")
            await self._delete(channel, json.loads(target["message_ids"]) + json.loads(target["replace"]))
            await db.set_rule_posts(guild.id, ruleset, lang, message_ids=json.dumps([m.id for m in sent]),
                                    version=version, status="ok", replace="[]", tried_at=time.time())
            return True
        except ai.AIError as exc:
            log.warning("Übersetzung %s/%s fehlgeschlagen: %s", ruleset, lang, exc.reason)
            await db.set_rule_posts(guild.id, ruleset, lang, status="failed", tried_at=time.time())
            return False

    @tasks.loop(minutes=15)
    @loop_safe
    async def retry_translations(self):
        now = time.time()
        for guild in self.bot.guilds:
            for ruleset in rl.RULESETS:
                rows = await db.rule_posts(guild.id, ruleset)
                if any(lang != "en" and r["status"] in ("failed", "pending") and now - (r["tried_at"] or 0) >= RETRY
                       for lang, r in rows.items()):
                    try:
                        await self.translate(guild, ruleset)
                    except Exception:  # noqa: BLE001 - nächster Durchlauf
                        log.exception("Übersetzung %s nicht nachgeholt", ruleset)

    @retry_translations.before_loop
    async def _before_retry(self):
        await self.bot.wait_until_ready()

    # ---------- neue Fassung ----------
    async def new_version(self, guild: discord.Guild, ruleset: str, blocks: List[dict], by: Optional[int],
                          reason: str) -> Tuple[int, bool, str]:
        version = await db.add_rule_version(guild.id, ruleset, rl.dumps(blocks), by, reason)
        ok, text = await self.publish(guild, ruleset)
        await self.watch(guild, ruleset)
        return version, ok, text

    # ---------- Regelwerte (2.1) und Gültigkeit (2.4) ----------
    async def season_estimate(self, guild_id: int) -> Optional[float]:
        """Season-Start (2.4): aus der geplanten/laufenden Gebietswahl; sonst aus einem offenen Ranking-Datensatz
        (2.3); sonst letzter Season-Start + 12 Wochen. None = nichts bekannt."""
        current, last = await db.season_dates(guild_id)
        if current and (ts := when_ts(current)):
            if ts < time.time() - STALE_SEASON:      # R8: z. B. „failed“ aus einer vergangenen Season
                return rv.next_season(ts, time.time())
            return ts
        starts = [r["season_start"] for r in await db.open_rankings(guild_id)
                  if r.get("season_start") and r["season_start"] > time.time()]
        if starts:
            return min(starts)
        if last and (ts := when_ts(last)):
            return rv.next_season(ts, time.time())
        return None

    @staticmethod
    def _values(row: Optional[dict]) -> Optional[dict]:
        if not row or not row.get("rule_values"):
            return None
        try:
            return json.loads(row["rule_values"])
        except ValueError:
            return None

    async def annotate(self, guild: discord.Guild, ruleset: str, row: dict, previous: Optional[dict],
                       report: bool = True) -> dict:
        """Eine Fassung auswerten (Herkunft, Abstimmungsbeginn, gelesene Werte, Urteil) und - wenn report - die
        Änderung gegenüber der vorigen im Admin-Log melden. Gibt die gespeicherten Felder zurück."""
        source, proposal = source_of(row)
        vote_id, vote_start = (await db.proposal_vote_start(guild.id, proposal)) if proposal else (None, None)
        if vote_start is None:
            vote_start = row["created_at"]          # /rules edit, restore: zählt wie eine Abstimmung ab jetzt (R12)
        fields = {"source": source, "vote_id": vote_id, "vote_start": vote_start, "checked": 1}
        blocks, before = rl.loads(row["blocks"]), rl.loads(previous["blocks"]) if previous else []
        changes, unreadable = [], []
        if ruleset == "territory":
            old = self._values(previous) if previous else None
            values, unreadable = rv.read_all(blocks, old)
            fields.update(rule_values=json.dumps(values), unreadable=json.dumps(unreadable),
                          vote_days=(old or rv.DEFAULTS)["vote_days"])
            if old is not None:
                changes = [(n, old.get(n, rv.DEFAULTS[n]), values[n]) for n in rv.KEY_OF if old.get(n) != values[n]]
            if changes and source != "import":
                season = rv.next_season(await self.season_estimate(guild.id), row["created_at"])
                fields["season_start"] = season
                if season is not None:
                    fields["verdict"] = "season" if rv.in_time(vote_start, season, fields["vote_days"]) else "next"
        await db.update_rule_version(guild.id, ruleset, row["version"], **fields)
        row.update(fields)
        if report and previous is not None:
            await self.report_change(guild, ruleset, row, before, blocks, changes, unreadable)
        return fields

    async def report_change(self, guild: discord.Guild, ruleset: str, row: dict, before: List[dict],
                            blocks: List[dict], changes: List[tuple], unreadable: List[str]):
        """Admin-Log zu einer neuen Fassung (2.1/2.4). Angenommene Abstimmung: andere Änderungen mit Admin-Ping
        "check whether the bot needs an update"; /rules edit und restore: nur Info."""
        keys = [k for k in rv.changed_keys(before, blocks)
                if not rl.admin_only(ruleset, blocks, k) and not rl.admin_only(ruleset, before, k)]
        if not keys:
            return
        old_text = {b["key"]: b["text"] for b in before}
        new_text = {b["key"]: b["text"] for b in blocks}
        changed_names = {n for n, *_ in changes}
        unreadable = [n for n in unreadable if rv.KEY_OF[n] in keys]       # nur in geänderten Abschnitten melden
        lines, other, loud = [], [], row["source"] == "vote"
        for key in keys:
            name = rv.WATCHED.get(key) if ruleset == "territory" else None
            if name and name in unreadable and key in new_text:
                lines.append(t("rules_value_unreadable", rule=key, what=t(f"rules_value_{name}"),
                               old=rv.fmt(name, (self._values(row) or rv.DEFAULTS)[name])))
                loud = True
                continue
            if name and key in old_text and key in new_text and \
                    rv.residue(name, old_text[key]) == rv.residue(name, new_text[key]) and name in changed_names:
                continue                                  # nur der gelesene Wert hat sich geändert
            other.append(key)
        for name, old, new in changes:
            if name in unreadable:
                continue
            lines.append(t("rules_value_changed", rule=rv.KEY_OF[name], what=t(f"rules_value_{name}"),
                           old=rv.fmt(name, old), new=rv.fmt(name, new)) + " " + self.verdict_text(row))
        if other:
            lines.append(t("rules_check_update" if row["source"] == "vote" else "rules_changed_info",
                           keys=", ".join(other)))
        view = None
        if row.get("verdict") == "next":
            view = discord.ui.View(timeout=None)
            view.add_item(ApplyNowButton(ruleset, row["version"]))
        await self._admin_text(guild, "\n".join(lines), ping=loud and (bool(other) or bool(unreadable)) or
                               row.get("verdict") == "next", view=view, version=row["version"], ruleset=ruleset)

    @staticmethod
    def verdict_text(row: dict) -> str:
        season = row.get("season_start")
        if row.get("verdict") == "season":
            return t("rules_applies_season", day=f"<t:{int(season)}:D>")
        if row.get("verdict") == "next":
            return t("rules_applies_next", start=f"<t:{int(row['vote_start'])}:D>", days=row.get("vote_days"),
                     day=f"<t:{int(season)}:D>")
        return t("rules_applies_unknown")

    async def _admin_text(self, guild: discord.Guild, text: str, ping: bool = False, view=None,
                          version: Optional[int] = None, ruleset: str = "territory"):
        config = await db.get_config(guild.id)
        channel = admin_channel(guild, config)
        if channel is None or not text:
            return
        role = _role(guild, config, "admin") if ping else None
        title = t("ruleslog_t_values", ruleset=rl.RULESETS[ruleset][0], version=version or "?")
        try:
            kwargs = {"view": view} if view is not None else {}
            await channel.send(content=role.mention if role is not None else None,
                               embed=logs.embed(title, logs.ORANGE if ping else logs.BLUE, [], description=text[:4000]),
                               allowed_mentions=discord.AllowedMentions(roles=True) if role is not None else NONE,
                               **kwargs)
        except discord.HTTPException as exc:
            log.warning("Admin-Kanal nicht beschreibbar: %s", exc)

    async def watch(self, guild: discord.Guild, ruleset: str):
        """Alle noch nicht ausgewerteten Fassungen der Reihe nach auswerten (nach jeder neuen Fassung und beim Start,
        damit auch Fassungen älteren Codes erfasst werden). Erster Lauf überhaupt: still, danach eine Übersicht."""
        async with self.lock(guild.id, "watch:" + ruleset):
            rows = await db.rule_versions_full(guild.id, ruleset)
            if not rows:
                return
            first = all(not r.get("checked") for r in rows)
            for i, row in enumerate(rows):
                if row.get("checked"):
                    continue
                await self.annotate(guild, ruleset, row, rows[i - 1] if i else None, report=not first)
            if first and ruleset == "territory":
                await self._admin_text(guild, await self.overview(guild.id, rows), version=rows[-1]["version"])
                await self.first_run_late(guild, ruleset)
            self.bot.dispatch("rule_values_changed", guild, ruleset)

    async def first_run_late(self, guild: discord.Guild, ruleset: str):
        """Erstlauf (R8): Fassungen, die erst ab der nächsten Season gelten und deren Season noch nicht begonnen hat,
        bekommen trotzdem je eine Meldung mit „Apply now“ - ohne Ping (die Übersicht ersetzt nur die Einzelmeldungen)."""
        for row in await db.rule_versions_full(guild.id, ruleset):
            season = row.get("season_start")
            if row.get("verdict") != "next" or row.get("apply_now_at") or not season or season <= time.time():
                continue
            if await db.draft_started_for(guild.id, season, STARTED):
                continue
            view = discord.ui.View(timeout=None)
            view.add_item(ApplyNowButton(ruleset, row["version"]))
            await self._admin_text(guild, t("rules_first_run_next", version=row["version"]) + " " +
                                   self.verdict_text(row), view=view, version=row["version"], ruleset=ruleset)

    async def overview(self, guild_id: int, rows: Optional[List[dict]] = None) -> str:
        rows = rows or await db.rule_versions_full(guild_id, "territory")
        latest = self._values(rows[-1]) or rv.DEFAULTS
        lines = [t("rules_values_read"), *(f"- {rv.KEY_OF[n]} {t(f'rules_value_{n}')}: {rv.fmt(n, latest[n])}"
                                           for n in rv.KEY_OF)]
        season = await self.season_estimate(guild_id)
        if season is not None:
            values, _src, notes = await self.season_values(guild_id, season, rows)
            lines.append(t("rules_values_season", day=f"<t:{int(season)}:D>"))
            lines += [f"- {rv.KEY_OF[n]} {t(f'rules_value_{n}')}: {rv.fmt(n, values[n])}" for n in rv.KEY_OF
                      if values[n] != latest[n]] or [t("rules_values_same")]
            lines += notes
        return "\n".join(lines)

    async def season_values(self, guild_id: int, season_start: Optional[float] = None,
                            rows: Optional[List[dict]] = None) -> Tuple[dict, Dict[str, int], List[str]]:
        """Für die Season gültige Werte (2.4): (Werte, Wert -> Fassung, Hinweise für Admins). Ohne Season-Start
        (nichts bekannt): die Werte des aktuellen Texts."""
        rows = rows if rows is not None else await db.rule_versions_full(guild_id, "territory")
        versions = [dict(r, values=self._values(r) or {}) for r in rows]
        if not versions:
            return dict(rv.DEFAULTS), {}, []
        if season_start is None:
            return dict(rv.DEFAULTS, **versions[-1]["values"]), {n: versions[-1]["version"] for n in rv.KEY_OF}, []
        values, source = rv.effective(versions, season_start)
        notes = [t("rules_kept_valid", version=v["version"], day=f"<t:{int(season_start)}:D>")
                 for v in versions[1:] if v.get("verdict") == "season" and not v.get("apply_now_at")
                 and v["created_at"] < season_start and v.get("vote_start") is not None
                 and not rv.in_time(v["vote_start"], season_start, v.get("vote_days") or rv.DEFAULTS["vote_days"])]
        return values, source, notes

    async def value(self, guild_id: int, name: str):
        """Ein für die kommende/laufende Season gültiger Wert (Schätzung des Season-Starts nach 2.4)."""
        values, _src, _notes = await self.season_values(guild_id, await self.season_estimate(guild_id))
        return values[name]

    async def apply_now(self, interaction: discord.Interaction, ruleset: str, version: int):
        """"Apply now (rule 1.4)": eine zu spät begonnene Änderung gilt schon für die kommende Season. Nur Admins;
        gesperrt ab dem ersten tatsächlichen Start der Gebietswahl dieser Season bis zum Season-Start."""
        guild = interaction.guild
        if guild is None or not is_admin(interaction.user, await db.get_config(guild.id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        row = await db.rule_version(guild.id, ruleset, version)
        if row is None or row.get("verdict") != "next" or row.get("apply_now_at"):
            await interaction.response.send_message(t("rules_apply_now_gone"), ephemeral=True)
            return
        season = row.get("season_start")
        if season and time.time() >= season:
            await interaction.response.send_message(t("rules_apply_now_gone"), ephemeral=True)
            return
        if season and await db.draft_started_for(guild.id, season, STARTED):
            await interaction.response.send_message(t("rules_apply_now_locked"), ephemeral=True)
            return
        if not await db.update_rule_version(guild.id, ruleset, version, only_if={"apply_now_at": None},
                                            apply_now_at=time.time(), apply_now_by=interaction.user.id):
            await interaction.response.send_message(t("rules_apply_now_gone"), ephemeral=True)
            return
        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else None
        if embed is not None:
            logs.add_status(embed, t("rules_apply_now_done", user=interaction.user.mention))
        await interaction.response.edit_message(embed=embed, view=None)
        await self._admin_text(guild, t("rules_apply_now_log", user=interaction.user.mention, version=version,
                                        day=f"<t:{int(season)}:D>" if season else "?"), version=version,
                               ruleset=ruleset)
        self.bot.dispatch("rule_values_changed", guild, ruleset)

    @tasks.loop(count=1)
    @loop_safe
    async def reconcile(self):
        """Beim Start: Fassungen, die noch niemand ausgewertet hat (z. B. vom alten Code übernommen), abgleichen."""
        for guild in self.bot.guilds:
            for ruleset in rl.RULESETS:
                try:
                    await self.watch(guild, ruleset)
                except Exception:                                   # noqa: BLE001 - ein Server darf nicht stören
                    log.exception("Regel-Abgleich fehlgeschlagen (%s, %s)", guild.id, ruleset)

    @reconcile.before_loop
    async def _before_reconcile(self):
        await self.bot.wait_until_ready()

    async def apply_vote(self, guild: discord.Guild, change: dict, title: str, proposal_id: int) -> Tuple[bool, str]:
        """Angenommene Regeländerung übernehmen. (ok, Text für Archiv/Admins)."""
        cur = await self.current(guild.id, change["ruleset"])
        if cur is None:
            return False, t("rules_not_imported")
        version, blocks = cur
        if rl.admin_only(change["ruleset"], blocks, change["key"]) or (
                not change.get("moves") and rl.admin_only(change["ruleset"], blocks, change.get("new_key"))):
            return False, error_text(ValueError("admin_section"))         # Abschnitt der Admins: nie per Abstimmung
        try:
            new_blocks = rl.apply(blocks, change)
            rl.render(change["ruleset"], new_blocks)
        except ValueError as exc:
            reason = t("rules_outdated") if str(exc) == "outdated" else str(exc)
            return False, reason
        new, ok, text = await self.new_version(guild, change["ruleset"], new_blocks, None,
                                               f"vote #{proposal_id}: {title}"[:200])
        return ok, t("rules_applied", version=new) + ("" if ok else f" - {text}")

    async def channel_link(self, guild: discord.Guild, ruleset: str) -> str:
        rows = await db.rule_posts(guild.id, ruleset)
        if "en" not in rows:
            return "–"
        ids = json.loads(rows["en"]["message_ids"])
        if ids:
            return f"https://discord.com/channels/{guild.id}/{rows['en']['channel_id']}/{ids[0]}"
        return f"<#{rows['en']['channel_id']}>"

    # ---------- Admin-Kanal, Archiv ----------
    async def _admin(self, guild: discord.Guild, entry: discord.Embed):
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is not None:
            try:
                await channel.send(embed=entry, allowed_mentions=NONE)
            except discord.HTTPException as exc:
                log.warning("Admin-Kanal nicht beschreibbar: %s", exc)

    async def archive_note(self, guild: discord.Guild, ruleset: str, title: str, lines: List[str]):
        forum = _channel(guild, await db.get_config(guild.id), "vote_archive")
        votes = self.bot.get_cog("VotesCog")
        if not isinstance(forum, discord.ForumChannel) or votes is None:
            return
        from bot401.cogs.votes import chunks
        tags = await votes._tags(forum, [ARCHIVE_TAG])
        date = dt.datetime.now(dt.timezone.utc).strftime("%Y/%m/%d")
        parts = chunks(lines)
        try:
            created = await forum.create_thread(name=f"{date} - [Rules] {rl.RULESETS[ruleset][0]}: {title}"[:100],
                                                content=parts[0], applied_tags=tags, allowed_mentions=NONE)
            for part in parts[1:]:
                await created.thread.send(part, allowed_mentions=NONE)
        except discord.HTTPException as exc:
            log.warning("Archiv-Vermerk nicht anlegbar: %s", exc)

    @staticmethod
    def diff_block(change: dict, limit: int = 1500) -> str:
        text = rl.diff(change)
        if len(text) > limit:
            text = text[:limit].rsplit("\n", 1)[0] + "\n…"
        return f"```diff\n{text}\n```"

    # ---------- /rules ----------
    async def _section_complete(self, interaction: discord.Interaction, current: str):
        ruleset = getattr(interaction.namespace, "ruleset", None)
        cur = await self.current(interaction.guild_id, ruleset) if ruleset in rl.RULESETS else None
        if cur is None:
            return []
        needle = current.casefold()
        return [app_commands.Choice(name=rl.label(b), value=b["key"]) for b in rl.editable(cur[1])
                if needle in rl.label(b).casefold()][:25]

    async def _version_complete(self, interaction: discord.Interaction, current: str):
        ruleset = getattr(interaction.namespace, "ruleset", None)
        if ruleset not in rl.RULESETS:
            return []
        out = []
        for v in await db.rule_versions(interaction.guild_id, ruleset):
            date = dt.datetime.fromtimestamp(v["created_at"], dt.timezone.utc).strftime("%Y-%m-%d")
            name = f"{v['version']} · {date} · {v['reason']}"[:100]
            if current in str(v["version"]) or current.casefold() in name.casefold():
                out.append(app_commands.Choice(name=name, value=v["version"]))
        return out[:25]

    @app_commands.command(name="import", description="Read the current rule posts of a channel (nothing is changed)")
    @app_commands.choices(ruleset=RULESET_CHOICES)
    @app_commands.describe(channel="Channel with today's English rule posts")
    async def import_(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str],
                      channel: discord.TextChannel):
        await interaction.response.defer(ephemeral=True, thinking=True)
        messages = [m async for m in channel.history(limit=50, oldest_first=True)
                    if m.author.id != self.bot.user.id and m.webhook_id is None and m.content.strip() and m.type in
                    (discord.MessageType.default, discord.MessageType.reply)]
        posts = [m.content for m in messages]
        try:
            blocks = rl.parse(ruleset.value, posts)
            same = rl.render(ruleset.value, blocks) == posts
        except ValueError as exc:
            await interaction.followup.send(t("rules_import_failed", reason=str(exc)), ephemeral=True)
            return
        if not same:
            await interaction.followup.send(t("rules_import_differs"), ephemeral=True)
            return
        e = discord.Embed(title=t("rules_import_title", ruleset=ruleset.name), color=discord.Color.blue(),
                          description=t("rules_import_text", n=len(posts), channel=channel.mention))
        names = "\n".join(f"• {plain(rl.label(b))}" for b in rl.editable(blocks))
        e.add_field(name=t("rules_f_sections", n=len(rl.editable(blocks))), value=names[:1024], inline=False)
        if await self.current(interaction.guild_id, ruleset.value):
            e.add_field(name="⚠️", value=t("rules_import_again"), inline=False)

        async def run(i: discord.Interaction) -> str:
            version = await db.add_rule_version(i.guild_id, ruleset.value, rl.dumps(blocks), i.user.id,
                                                f"import from #{channel.name}")
            await db.set_rule_posts(i.guild_id, ruleset.value, "en", channel_id=channel.id,
                                    message_ids=json.dumps([m.id for m in messages]), version=None, status="ok")
            await self._admin(i.guild, logs.embed(t("ruleslog_t_import"), logs.BLUE, [
                (t("ruleslog_f_ruleset"), ruleset.name, True), (t("ruleslog_f_version"), str(version), True),
                (t("rolelog_f_by"), i.user.mention, True)]))
            await self.watch(i.guild, ruleset.value)
            return t("rules_imported", version=version, ruleset=ruleset.name)
        await interaction.followup.send(embed=e, view=Confirm(interaction.user.id, run), ephemeral=True)

    @app_commands.command(name="publish", description="Replace the rule posts with the bot's own (deletes the old ones)")
    @app_commands.choices(ruleset=RULESET_CHOICES)
    async def publish_cmd(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str]):
        cur = await self.current(interaction.guild_id, ruleset.value)
        if cur is None:
            await interaction.response.send_message(t("rules_not_imported"), ephemeral=True)
            return

        async def run(i: discord.Interaction) -> str:
            ok, text = await self.publish(i.guild, ruleset.value)
            if ok:
                await self._admin(i.guild, logs.embed(t("ruleslog_t_publish"), logs.BLUE, [
                    (t("ruleslog_f_ruleset"), ruleset.name, True), (t("ruleslog_f_version"), str(cur[0]), True),
                    (t("rolelog_f_by"), i.user.mention, True)]))
            return text
        await interaction.response.send_message(t("rules_publish_confirm", ruleset=ruleset.name, version=cur[0]),
                                                view=Confirm(interaction.user.id, run), ephemeral=True)

    @app_commands.command(name="edit", description="Correct one section without a vote (typos)")
    @app_commands.choices(ruleset=RULESET_CHOICES)
    @app_commands.autocomplete(section=_section_complete)
    async def edit(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str], section: str):
        cur = await self.current(interaction.guild_id, ruleset.value)
        block = rl.find(cur[1], section) if cur else None
        if block is None:
            await interaction.response.send_message(t("rules_no_section") if cur else t("rules_not_imported"),
                                                    ephemeral=True)
            return
        await interaction.response.send_modal(EditModal(self, ruleset.value, block, cur[0]))

    async def save_edit(self, interaction: discord.Interaction, ruleset: str, key: str, version: int, wording: str,
                        reason: str):
        cur = await self.current(interaction.guild_id, ruleset)
        if cur is None or cur[0] != version:
            await interaction.response.send_message(t("rules_changed_meanwhile"), ephemeral=True)
            return
        try:
            change = rl.make_change(ruleset, cur[1], "change", key, wording)
            blocks = rl.apply(cur[1], change)
            rl.render(ruleset, blocks)
        except ValueError as exc:
            await interaction.response.send_message(t("rules_invalid", reason=error_text(exc)), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        new, ok, text = await self.new_version(interaction.guild, ruleset, blocks, interaction.user.id,
                                               f"edit {key}: {reason}"[:200])
        name = rl.RULESETS[ruleset][0]
        await self._admin(interaction.guild, logs.embed(t("ruleslog_t_edit"), logs.ORANGE, [
            (t("ruleslog_f_ruleset"), f"{name} · {key}", True), (t("ruleslog_f_version"), str(new), True),
            (t("rolelog_f_by"), interaction.user.mention, True), (t("rules_f_reason"), plain(reason), False),
            (t("ruleslog_f_diff"), self.diff_block(change, 950), False)]))
        await self.archive_note(interaction.guild, ruleset, t("rules_arch_edit_title", section=key), [
            t("rules_arch_edit", user=interaction.user.mention, version=new, reason=plain(reason)), "",
            self.diff_block(change)])
        await interaction.followup.send(text if ok else t("rules_saved_not_published", version=new, reason=text),
                                        ephemeral=True)

    @app_commands.command(name="remove", description="Take out a section set by the admins (not a rule) without a vote")
    @app_commands.choices(ruleset=RULESET_CHOICES)
    @app_commands.autocomplete(section=_section_complete)
    @app_commands.describe(section="Admin section - a chapter takes its points with it", reason="Why (archive and log)")
    async def remove(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str], section: str,
                     reason: app_commands.Range[str, 1, 200]):
        cur = await self.current(interaction.guild_id, ruleset.value)
        block = rl.find(cur[1], section) if cur else None
        if block is None:
            await interaction.response.send_message(t("rules_no_section") if cur else t("rules_not_imported"),
                                                    ephemeral=True)
            return
        try:
            blocks, gone = rl.remove_admin(ruleset.value, cur[1], section)
            rl.render(ruleset.value, blocks)
        except ValueError as exc:
            await interaction.response.send_message(t("rules_invalid", reason=error_text(exc)), ephemeral=True)
            return
        version, reason = cur[0], reason.strip()
        names = ", ".join(plain(rl.label(b)) for b in gone)

        async def run(i: discord.Interaction) -> str:
            now = await self.current(i.guild_id, ruleset.value)
            if now is None or now[0] != version:
                return t("rules_changed_meanwhile")
            new, ok, text = await self.new_version(i.guild, ruleset.value, blocks, i.user.id,
                                                   f"remove {section}: {reason}"[:200])
            diff = rl.diff({"action": "remove", "old": "\n".join(b["text"] for b in gone), "text": ""})
            short = diff if len(diff) <= 940 else diff[:940].rsplit("\n", 1)[0] + "\n…"
            await self._admin(i.guild, logs.embed(t("ruleslog_t_remove"), logs.ORANGE, [
                (t("ruleslog_f_ruleset"), f"{ruleset.name} · {section}", True),
                (t("ruleslog_f_version"), str(new), True), (t("rolelog_f_by"), i.user.mention, True),
                (t("rules_f_reason"), plain(reason), False), (t("ruleslog_f_diff"), f"```diff\n{short}\n```", False)]))
            await self.archive_note(i.guild, ruleset.value, t("rules_arch_remove_title", section=section), [
                t("rules_arch_remove", user=i.user.mention, version=new, reason=plain(reason)), "",
                f"```diff\n{diff}\n```"])
            return text if ok else t("rules_saved_not_published", version=new, reason=text)
        await interaction.response.send_message(
            t("rules_remove_confirm", section=section, ruleset=ruleset.name, version=version, names=names,
              reason=plain(reason))[:1900], view=Confirm(interaction.user.id, run), ephemeral=True)

    @app_commands.command(name="restore", description="Bring back an earlier version as the newest one")
    @app_commands.choices(ruleset=RULESET_CHOICES)
    @app_commands.autocomplete(version=_version_complete)
    async def restore(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str], version: int):
        old = await db.rule_version(interaction.guild_id, ruleset.value, version)
        cur = await self.current(interaction.guild_id, ruleset.value)
        if old is None or cur is None:
            await interaction.response.send_message(t("rules_no_version"), ephemeral=True)
            return

        async def run(i: discord.Interaction) -> str:
            new, ok, text = await self.new_version(i.guild, ruleset.value, rl.loads(old["blocks"]), i.user.id,
                                                   f"restore of version {version}")
            await self._admin(i.guild, logs.embed(t("ruleslog_t_restore"), logs.ORANGE, [
                (t("ruleslog_f_ruleset"), ruleset.name, True), (t("ruleslog_f_version"), f"{version} → {new}", True),
                (t("rolelog_f_by"), i.user.mention, True)]))
            await self.archive_note(i.guild, ruleset.value, t("rules_arch_restore_title", version=version),
                                    [t("rules_arch_restore", user=i.user.mention, version=version, new=new)])
            return text if ok else t("rules_saved_not_published", version=new, reason=text)
        await interaction.response.send_message(t("rules_restore_confirm", ruleset=ruleset.name, version=version,
                                                  current=cur[0]),
                                                view=Confirm(interaction.user.id, run), ephemeral=True)

    @app_commands.command(name="show", description="Versions, sections and posting status of a rule set")
    @app_commands.choices(ruleset=RULESET_CHOICES)
    async def show(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str]):
        cur = await self.current(interaction.guild_id, ruleset.value)
        if cur is None:
            await interaction.response.send_message(t("rules_not_imported"), ephemeral=True)
            return
        rows = await db.rule_posts(interaction.guild_id, ruleset.value)
        e = discord.Embed(title=t("rules_show_title", ruleset=ruleset.name), color=discord.Color.blue())
        e.add_field(name=t("rules_f_sections", n=len(rl.editable(cur[1]))), inline=False,
                    value="\n".join(f"• {plain(rl.label(b))}" for b in rl.editable(cur[1]))[:1024])
        e.add_field(name=t("rules_f_versions"), inline=False, value="\n".join(
            f"**{v['version']}** · <t:{int(v['created_at'])}:d> · {plain(v['reason'])}"
            for v in (await db.rule_versions(interaction.guild_id, ruleset.value))[:8])[:1024])
        e.add_field(name=t("rules_f_posts"), inline=False, value="\n".join(
            f"{lang}: <#{r['channel_id']}> · " + (t("rules_state_version", version=r["version"]) if r["version"]
                                                   else t("rules_state_unpublished")) +
            ("" if r["status"] == "ok" else f" · {r['status']}") for lang, r in sorted(rows.items()))[:1024] or "–")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="language", description="Channel for the bot's own translation of a rule set")
    @app_commands.choices(ruleset=RULESET_CHOICES, language=LANG_CHOICES)
    @app_commands.describe(channel="Channel of this language (language off removes it)",
                           replace="IDs of existing posts in that channel to delete on the first publish (comma)")
    async def language(self, interaction: discord.Interaction, ruleset: app_commands.Choice[str],
                       language: app_commands.Choice[str], channel: discord.TextChannel,
                       replace: Optional[str] = None):
        if language.value == "off":
            removed = [lang for lang, r in (await db.rule_posts(interaction.guild_id, ruleset.value)).items()
                       if r["channel_id"] == channel.id and lang != "en"]
            for lang in removed:
                await db.delete_rule_posts(interaction.guild_id, ruleset.value, lang)
            await interaction.response.send_message(t("rules_language_off", channel=channel.mention), ephemeral=True)
            return
        ids = [int(x) for x in (replace or "").replace(" ", "").split(",") if x.isdigit()]
        await db.set_rule_posts(interaction.guild_id, ruleset.value, language.value, channel_id=channel.id,
                                replace=json.dumps(ids), status="pending", version=None)
        await interaction.response.send_message(t("rules_language_set", ruleset=ruleset.name, language=language.name,
                                                  channel=channel.mention, n=len(ids)), ephemeral=True)


def error_text(exc: Exception) -> str:
    from bot401.texts import T
    key = f"rules_err_{exc}"
    return T[key] if key in T else str(exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(RulesCog(bot))
