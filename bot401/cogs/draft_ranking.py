"""
401-Bot - Ranking-Datensatz je Season (SPEC 2.3), Teil des DraftCog (Mixin, keine eigenen Befehle).

Einfrieren: stfc.pro-Rangliste der Allianzen mit RoE-Forum bis Rang 25 (Reserve), stfc.pro-IDs, Mitgliederlisten (für
Fusionen zwischen Ranking und Start), die für die Season gültigen Regelwerte (2.4, RulesCog.season_values) und der
Qoda-Vorschlag. Das Sheet zeigt die Rangliste nur noch an (T2). Ein erneutes Einfrieren derselben Season ersetzt den
Datensatz (geloggt); eine von Hand gesetzte Qoda-Wahl bleibt, solange beide in den Top stehen (W10).
"""
import json
import logging
import time
from typing import Dict, List, Optional, Tuple

import discord

from bot401 import db, logs, ranking as rk, rule_values as rv, sheets, snapshot, stfc
from bot401.cogs.setup import admin_channel, forum_map
from bot401.cogs.verify import is_admin
from bot401.texts import t, tl
from bot401.util import guarded

log = logging.getLogger("bot401.draft")


def dt_text(ts: float) -> str:
    """Zeitpunkt für Knopf-Beschriftungen (kein Discord-Zeitformat möglich): "2027-01-07 13:05 UTC"."""
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))
LATE_GRACE = 3600            # Ranking später als 1 h nach dem Termin (Regel 2.2.2) -> Hinweis im Admin-Log
MONITOR_EVERY = 24 * 3600    # W2: zwischen Ranking und Start einmal täglich ...
MONITOR_BEFORE = 3600        # ... und zusätzlich 1 h vor dem Start
MONITOR_RETRY = 600          # stfc.pro nicht erreichbar bei der Prüfung vor dem Start: nach 10 Minuten erneut
SNAPSHOT_EVERY = 600            # gespeicherte Serverseite höchstens alle 10 Minuten erneuern
LIVE_SOURCES = ("auto", "manual", "late")   # eingefroren mit frischem stfc.pro-Abruf -> Screenshot
CACHE_AUTO_AFTER_WAIT = 48 * 3600   # F2: nach „Keep waiting“ neue Karte nach 24 h, ohne Antwort darauf 24 h später Rückfall



def _json_of_list(text) -> list:
    try:
        value = json.loads(text or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []

class RankQodaButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:rank:qoda:(?P<rid>\d+)"):
    """Admin-Karte nach dem Einfrieren (2.3, U4): Qoda A/B des Datensatzes bis zum tatsächlichen Draftstart ändern."""

    def __init__(self, ranking_id: int):
        super().__init__(discord.ui.Button(label=t("rank_btn_qoda"), emoji="👑", style=discord.ButtonStyle.secondary,
                                           custom_id=f"b401:rank:qoda:{ranking_id}"))
        self.ranking_id = ranking_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["rid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").rank_qoda_open(interaction, self.ranking_id)


class RankProposalButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:rank:proposal:(?P<rid>\d+)"):
    """W9 [N]: wartender Neustart/Start - „Use proposal now“ beendet das Warten auf die Karte sofort."""

    def __init__(self, ranking_id: int):
        super().__init__(discord.ui.Button(label=t("rank_btn_proposal"), style=discord.ButtonStyle.primary,
                                           custom_id=f"b401:rank:proposal:{ranking_id}"))
        self.ranking_id = ranking_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["rid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").rank_proposal_now(interaction, self.ranking_id)


class RankQodaModal(discord.ui.Modal, title="Change Qoda"):
    """Beide Felder leer = keine Qoda-Phase in dieser Season (wie beim Start)."""

    def __init__(self, cog, ranking_id: int, a: str, b: str):
        super().__init__(timeout=900)
        self.cog, self.ranking_id = cog, ranking_id
        self.a = discord.ui.TextInput(label="Alliance A (tag)", required=False, max_length=8, default=a)
        self.b = discord.ui.TextInput(label="Alliance B (tag)", required=False, max_length=8, default=b)
        self.add_item(self.a)
        self.add_item(self.b)

    async def on_submit(self, interaction: discord.Interaction):
        a, b = (x.value.strip("[] ").upper() or None for x in (self.a, self.b))
        await self.cog.rank_qoda_submit(interaction, self.ranking_id, a, b)


class RankCacheButton(discord.ui.DynamicItem[discord.ui.Button],
                      template=r"b401:rank:cache:(?P<act>use|wait):(?P<rid>\d+)"):
    """X12: Ranking seit 24 h verzögert - mit dem gespeicherten stfc.pro-Stand einfrieren oder weiter warten."""

    def __init__(self, act: str, ranking_id: int, when: str = ""):
        label = t("rank_btn_cache_use", when=when) if act == "use" else t("rank_btn_cache_wait")
        super().__init__(discord.ui.Button(label=label[:80], emoji="🗄️" if act == "use" else "⏳",
                                           style=discord.ButtonStyle.danger if act == "use"
                                           else discord.ButtonStyle.secondary,
                                           custom_id=f"b401:rank:cache:{act}:{ranking_id}"))
        self.act, self.ranking_id = act, ranking_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["rid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").rank_cache(interaction, self.ranking_id, self.act)


class RankKeepButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:rank:keep:(?P<rid>\d+):(?P<sid>\d+)"):
    """U9 [N]: erkannte Fusion X + Y zwischen Ranking und Start - Admins lassen Y trotzdem im Ranking (erneut: zurück)."""

    def __init__(self, ranking_id: int, src_id: int, tag: str = "Y"):
        super().__init__(discord.ui.Button(label=t("rank_btn_merge_keep", tag=tag)[:80], emoji="🔀",
                                           style=discord.ButtonStyle.secondary,
                                           custom_id=f"b401:rank:keep:{ranking_id}:{src_id}"))
        self.ranking_id, self.src_id = ranking_id, src_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["rid"]), int(match["sid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").rank_keep(interaction, self.ranking_id, self.src_id)


def keep_view(ranking_id: int, merges: List[dict]) -> Optional[discord.ui.View]:
    """U9: je erkannter Fusion X + Y ein Knopf „Keep [Y] in the ranking“ - nur, solange Y auf stfc.pro steht (sonst
    fiele Y beim Start ohnehin als aufgelöst weg)."""
    items = [ev for ev in merges if ev.get("kind") == "into_draft" and isinstance(ev.get("src_id"), int)
             and ev.get("src_listed")]
    if not items:
        return None
    view = discord.ui.View(timeout=None)
    for ev in items[:20]:
        view.add_item(RankKeepButton(ranking_id, ev["src_id"], ev["src_tag"]))
    return view


class RankingMixin:
    # ---------- gespeicherter stfc.pro-Stand (X12) ----------
    async def save_server_page(self, server: int, ranking: list):
        if server != stfc.HOME_SERVER or time.time() - getattr(self, "_snapshot_at", 0.0) < SNAPSHOT_EVERY:
            return
        self._snapshot_at = time.time()
        payload = json.dumps([{"alliance_id": a.alliance_id, "tag": a.tag, "name": a.name, "server": a.server,
                               "power": a.power, "rank": a.rank, "players": a.players} for a in ranking])
        await db.save_stfc_snapshot(server, time.time(), payload)

    @staticmethod
    async def cached_server_page() -> Tuple[Optional[Dict[str, "stfc.AllianceInfo"]], Optional[float]]:
        row = await db.stfc_snapshot(stfc.HOME_SERVER)
        if row is None:
            return None, None
        try:
            ranking = [stfc.AllianceInfo(**a) for a in json.loads(row["payload"])]
        except (ValueError, TypeError):
            return None, None
        return (stfc.by_tag(ranking) if ranking else None), row["taken_at"]

    async def offer_cache(self, guild: discord.Guild, ranking: dict, now: float) -> bool:
        """Karte nach 24 h Verzug (einmal je 24 h), nur wenn ein gespeicherter Stand da ist. True = gepostet."""
        found, taken_at = await self.cached_server_page()
        if not found:
            return False
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return False
        when = f"<t:{int(taken_at)}:f>"
        view = discord.ui.View(timeout=None)
        stamp = dt_text(taken_at)
        view.add_item(RankCacheButton("use", ranking["id"], stamp))
        view.add_item(RankCacheButton("wait", ranking["id"]))
        auto_at = self.cache_auto_at(ranking)
        text = t("rank_cache_card", season=ranking["season"], when=when,
                 hours=int((now - (ranking.get("delayed_since") or ranking["ranking_at"])) // 3600))
        if auto_at is not None:                             # F2 [N]: ohne Antwort nimmt der Bot den Stand selbst
            text += "\n\n" + t("rank_cache_card_auto", auto=f"<t:{int(max(auto_at, now))}:F>")
        try:
            msg = await channel.send(embed=logs.embed(t("rank_cache_card_t"), logs.ORANGE, [], description=text),
                                     view=view)
        except discord.HTTPException as exc:
            log.warning("Cache-Karte nicht gepostet: %s", exc)
            return False
        await db.update_ranking(ranking["id"], cache_offer_id=msg.id, cache_offered_at=now)
        return True

    async def rank_cache(self, interaction: discord.Interaction, ranking_id: int, act: str):
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        row = await db.get_ranking(ranking_id)
        mid = getattr(interaction.message, "id", None)
        if row is None or row["status"] != "planned" or not row.get("cache_offer_id") or \
                (mid is not None and mid != row["cache_offer_id"]):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return
        if not await db.update_ranking(ranking_id, only_if={"cache_offer_id": row["cache_offer_id"]},
                                       cache_offer_id=None):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return
        if act == "wait":
            now = time.time()
            await db.update_ranking(ranking_id, cache_waited_at=now)            # F2: verschiebt den Rückfall
            auto_at = self.cache_auto_at(dict(row, cache_waited_at=now))
            await interaction.response.edit_message(view=None, content=t("rank_cache_waiting") + (
                " " + t("rank_cache_waiting_auto", auto=f"<t:{int(auto_at)}:F>") if auto_at is not None else ""))
            await self._admin(interaction.guild, t("rank_log_cache_wait", season=row["season"],
                                                   user=interaction.user.mention))
            return
        await interaction.response.defer()
        found, taken_at = await self.cached_server_page()
        frozen = await self.freeze_season(interaction.guild, row, "cache", by=interaction.user.id,
                                          found=found) if found else None
        if frozen is None:
            # Review R16 L2 (Sonnet): inzwischen eingefroren (z. B. automatischer Rückfall F2) - nicht noch einmal
            now_row = await db.get_ranking(ranking_id)
            if now_row is not None and now_row["status"] != "planned":
                await interaction.followup.send(t("rank_card_closed"), ephemeral=True)
                return
            await db.update_ranking(ranking_id, cache_offer_id=row["cache_offer_id"])
            await interaction.followup.send(t("rank_cache_gone"), ephemeral=True)
            return
        await interaction.edit_original_response(view=None, content=t("rank_cache_used",
                                                                      when=f"<t:{int(taken_at)}:f>"))
        await self._admin(interaction.guild, t("rank_log_cache", season=row["season"], user=interaction.user.mention,
                                               when=f"<t:{int(taken_at)}:f>"), ping=True)

    async def rank_keep(self, interaction: discord.Interaction, ranking_id: int, src_id: int):
        """U9 [N]: Y trotz erkannter Fusion im Ranking lassen (erneuter Klick: Fusion gilt wieder) - bis zum Start."""
        from bot401.cogs.draft import STARTED                # draft importiert dieses Modul
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        row = await db.get_ranking(ranking_id)
        if row is None or row["status"] != "frozen" or \
                await db.draft_started_for(row["guild_id"], row["season_start"], STARTED):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return
        entries, _r, _v = self.frozen(row)
        tag = next((e["tag"] for e in entries if e.get("stfc_id") == src_id), "?")
        try:
            keep = [x for x in json.loads(row.get("merge_keep") or "[]") if isinstance(x, int)]
        except (TypeError, ValueError):
            keep = []
        undo = src_id in keep
        keep = [x for x in keep if x != src_id] if undo else keep + [src_id]
        if not await db.update_ranking(ranking_id, only_if={"merge_keep": row.get("merge_keep")},
                                       merge_keep=json.dumps(keep)):
            await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
            return
        await interaction.response.send_message(t("rank_merge_keep_undone" if undo else "rank_merge_keep_done",
                                                  tag=tag), ephemeral=True)
        await self._admin(interaction.guild, t("rank_log_merge_keep_undo" if undo else "rank_log_merge_keep",
                                               season=row["season"], tag=tag, user=interaction.user.mention))

    @staticmethod
    def cache_auto_at(ranking: dict) -> Optional[float]:
        """F2 [N]: ab wann der Bot ohne Admin-Antwort selbst mit dem gespeicherten Stand einfriert und startet - der
        geplante Draftstart (ohne den W4-Verzug); nach „Keep waiting“ frühestens 48 h nach dem Klick (24 h bis zur
        neuen Karte, dann 24 h für eine Antwort). None = kein Draftstart geplant."""
        planned = ranking.get("draft_planned_at")
        if planned is None and ranking.get("draft_at") and ranking.get("ranking_at"):
            # ältere Datensätze: draft_at ist um denselben Verzug verschoben wie ranking_at
            planned = ranking["draft_at"] - (ranking["ranking_at"] - (ranking.get("delayed_since") or
                                                                      ranking["ranking_at"]))
        if planned is None:
            return None
        waited = ranking.get("cache_waited_at")
        return planned if waited is None else max(planned, waited + CACHE_AUTO_AFTER_WAIT)

    async def cache_fallback(self, guild: discord.Guild, ranking: dict, now: float) -> bool:
        """F2 [N] (bewusst gegen V9): stfc.pro ist bis zum geplanten Draftstart weg und kein Admin hat die Cache-Karte
        beantwortet - Einfrieren mit dem gespeicherten Stand (Quelle cache_auto), offene Karte schließen, der geplante
        Draft wird gleich fällig und startet ohne stfc.pro-Prüfung (launch). Lautes Admin-Log mit dem Alter des Stands.
        True = eingefroren."""
        auto_at = self.cache_auto_at(ranking)
        if auto_at is None or now < auto_at:
            return False
        found, taken_at = await self.cached_server_page()
        if not found:
            return False
        frozen = await self.freeze_season(guild, ranking, "cache_auto", found=found)
        if frozen is None:
            return False
        await db.update_ranking(ranking["id"], draft_at=now)
        draft = await db.scheduled_draft_for(ranking["id"])
        if draft is not None:
            await db.update_draft(draft["id"], only_if={"status": "scheduled"}, begin_at=now)
        when = f"<t:{int(taken_at)}:f>"
        mid = ranking.get("cache_offer_id")
        if mid and await db.update_ranking(ranking["id"], only_if={"cache_offer_id": mid}, cache_offer_id=None):
            channel = admin_channel(guild, await db.get_config(guild.id))
            if channel is not None:
                try:
                    msg = await channel.fetch_message(mid)
                    await msg.edit(view=None, content=t("rank_cache_auto_used", when=when))
                except discord.HTTPException as exc:
                    log.info("Cache-Karte %s nicht geschlossen: %s", mid, exc)
        since = ranking.get("delayed_since") or ranking.get("ranking_at") or now
        await self._admin(guild, t("rank_log_cache_auto", season=ranking["season"], when=when,
                                   age=int((now - taken_at) // 3600), hours=int((now - since) // 3600),
                                   start=t("rank_cache_auto_start") if draft is not None
                                   else t("rank_cache_auto_nostart")), ping=True)
        return True

    async def season_values(self, guild_id: int, season_start: float) -> Tuple[dict, Dict[str, int], List[str]]:
        rc = self.bot.get_cog("RulesCog")
        if rc is None:
            return dict(rv.DEFAULTS), {}, []
        return await rc.season_values(guild_id, season_start)

    async def without_revoked(self, guild: discord.Guild, entries: List[dict]) -> List[dict]:
        """R17-5 [N]: Allianzen mit „Revoke eligibility“ und ohne neue RoE-Bestätigung fallen aus dem Ranking (über
        Kürzel oder stfc.pro-ID); die übrigen rücken auf, Admin-Log."""
        revoked = await db.revoked(guild.id)
        if not revoked:
            return entries
        tags = {r["tag"].upper() for r in revoked}
        ids = {r["stfc_id"] for r in revoked if r.get("stfc_id") is not None}
        out, gone = [], []
        for e in entries:
            if e["tag"].upper() in tags or (e.get("stfc_id") is not None and e["stfc_id"] in ids):
                gone.append(e["tag"])
                continue
            out.append(dict(e, rank=len(out) + 1))
        if gone:
            await self._admin(guild, t("draft_log_ranking_revoked", tags=", ".join(f"[{x}]" for x in gone)))
        return out

    async def qoda_history(self) -> list:
        """Blatt Qoda History. Review R16 M4 (Sonnet): ein Lesefehler wird gemerkt (_qoda_history_failed), damit der
        Vorschlag ohne Rotation nicht still als normaler Vorschlag erscheint. Ohne Sheet-Anbindung kein Hinweis."""
        self.__dict__["_qoda_history_failed"] = False
        if not self.sheet or getattr(self.sheet, "client", None) is None:
            return []
        try:
            return sheets.parse_qoda_history(await self.sheet.client.values(sheets.QODA))
        except Exception:                                   # noqa: BLE001 - ohne Historie: Vorschlag nach Rang
            log.warning("Qoda-Historie nicht lesbar")
            self.__dict__["_qoda_history_failed"] = True
            return []

    async def freeze_season(self, guild: discord.Guild, ranking: dict, source: str,
                            by: Optional[int] = None, found: Optional[dict] = None,
                            force: bool = False) -> Optional[dict]:
        """Friert das Ranking dieser Season ein. None = stfc.pro nicht erreichbar (nichts geändert).
        source: auto (Termin), late (beim Planen nachgezogen), manual (/draft ranking), sheet (Rückfall)."""
        rename_cog = self.bot.get_cog("RenameCog")
        pro = getattr(rename_cog, "pro", None)
        if pro is None:
            return None
        if found is None:                                   # found: gespeicherter Stand (X12, nur auf Admin-Klick)
            try:
                found = await pro.alliances(stale_ok=False)
            except Exception:                               # noqa: BLE001
                found = None
        if not found:
            return None
        id_items = [(a.alliance_id, a.tag, a.name if isinstance(getattr(a, "name", None), str) else a.tag)
                    for a in found.values() if isinstance(getattr(a, "alliance_id", None), int)]
        if id_items:
            await db.upsert_alliance_identities(id_items)
        config = await db.get_config(guild.id)
        entries = rk.build_entries(found.values(), forum_map(guild, config), await self.bot_tags())
        entries = await self.without_revoked(guild, entries)        # R17-5: Revoke bis zur neuen Bestätigung
        empty = self.__dict__.setdefault("_freeze_empty", {})   # Review R12 N4 (Sonnet): Ursache in der Meldung
        if not entries:                                     # Review R9 M4: leeres Ranking wie „nicht erreichbar“
            log.warning("Ranking leer (keine Allianz aus der RoE-Kategorie auf stfc.pro gefunden)")
            empty[ranking["id"]] = True
            return None
        empty.pop(ranking["id"], None)
        rosters = await self._fetch_rosters(rename_cog, [e["stfc_id"] for e in entries if e["stfc_id"] is not None])
        missing = [e["tag"] for e in entries if e["stfc_id"] not in rosters]
        values, sources, notes = await self.season_values(guild.id, ranking["season_start"])
        slots_wanted = max((hi for _lo, hi, _n in values["bands"]), default=0)
        top = rk.top_tags(entries, values["qoda_top"])
        tag_of = {e["stfc_id"]: e["tag"] for e in entries if e["stfc_id"] is not None}
        id_of = {e["tag"]: e["stfc_id"] for e in entries}
        hand = bool(ranking.get("qoda_hand"))
        # Hand-Wahl bleibt, solange alle von Hand gesetzten Halter in den Top N sind; „keine Qoda-Phase“ (beide leer)
        # und ein einzelner Halter sind eigene Hand-Wahlen (Review R9 H1)
        holders = [x for x in (ranking.get("qoda_a_id"), ranking.get("qoda_b_id")) if x is not None]
        kept = hand and all(tag_of.get(x) in top for x in holders)
        # X14 [N] (wie W9 beim Neustart): fällt genau eine der beiden Hand-Allianzen aus den Top N, bleibt die andere;
        # die zweite Rolle kommt aus dem Vorschlag, Karte mit Frist, ein Start in dieser Frist wartet auf sie
        partly = hand and not kept and not force and len(holders) == 2 and \
            sum(1 for x in holders if tag_of.get(x) in top) == 1
        now = time.time()
        wait_until = None
        history_failed = False
        if kept:
            qa, qb = ranking["qoda_a_id"], ranking["qoda_b_id"]
        elif partly:
            from bot401.cogs.draft import start_qoda_pair
            pa, pb = start_qoda_pair(ranking, [e["tag"] for e in entries], tag_of, values["qoda_top"],
                                     await self.qoda_history())
            qa, qb = id_of.get(pa), id_of.get(pb)
            wait_until = rk.card_deadline(now)
            history_failed = self.__dict__.get("_qoda_history_failed", False)
        else:
            a, b = sheets.qoda_proposal(await self.qoda_history(), [e["tag"] for e in entries], values["qoda_top"])
            qa, qb = id_of.get(a), id_of.get(b)
            history_failed = self.__dict__.get("_qoda_history_failed", False)
        ok = await db.freeze_ranking(
            ranking["id"], None, planned_only=source in ("auto", "cache_auto", "cache"), force=force, taken_at=now,
            monitor_at=None, monitor_pre=0, monitor_seen="[]",           # Review R9 N5: Prüfzustand neu
            source=source, entries=json.dumps(entries),
            rosters=json.dumps({str(k): sorted(v) for k, v in rosters.items()}), missing_rosters=json.dumps(missing),
            rule_values=json.dumps(values), value_sources=json.dumps(sources), qoda_a_id=qa, qoda_b_id=qb,
            qoda_hand=1 if kept or partly else 0, qoda_by=ranking.get("qoda_by") if kept or partly else None,
            qoda_wait_until=wait_until, merge_keep="[]", merge_new_choice="{}",   # Review R16 L5: neue Lage
            qoda_unchecked=1 if history_failed else 0)       # P2 [N]: Start wartet dann auf die Karte
        if not ok:
            return None
        fresh = await db.get_ranking(ranking["id"])
        await self._show_ranking_in_sheet(entries, values["bands"])
        lines = [t("rank_log_frozen", season=ranking["season"], n=len(entries), source=t(f"rank_source_{source}"),
                   user=f"<@{by}>" if by else "–", day=f"<t:{int(ranking['season_start'])}:D>"),
                 t("rank_log_values", bands=rv.fmt("bands", values["bands"]), tier=rv.fmt("min_tier", values["min_tier"]),
                   hours=values["hours"]),
                 t("rank_log_qoda", a=tag_of.get(qa) or "–", b=tag_of.get(qb) or "–")]
        hint = ""
        if partly:
            stay = next(tag_of[x] for x in holders if tag_of.get(x) in top)
            gone = next((tag_of.get(x) or "?") for x in holders if tag_of.get(x) not in top)
            other = next((tag_of.get(x) for x in (qa, qb) if x is not None and tag_of.get(x) != stay), None) or "–"
            hint = t("rank_card_partly", gone=gone, stay=stay, other=other, until=f"<t:{int(wait_until)}:F>")
            lines.append(t("rank_log_hand_partly", gone=gone, stay=stay, other=other,
                           until=f"<t:{int(wait_until)}:F>"))
        elif hand and not kept:
            lines.append(t("rank_log_hand_dropped"))
        if _json_of_list(ranking.get("merge_keep")) or (ranking.get("merge_new_choice") or "{}") not in ("{}", ""):
            lines.append(t("rank_log_merge_choices_reset"))  # Review R16 L5 (Sonnet): galten für das alte Ranking
        if history_failed:                                  # Review R16 M4: Vorschlag ohne Rotation - laut sagen
            lines.append(t("rank_log_qoda_history_unreadable"))
            hint = (hint + "\n\n" if hint else "") + t("rank_card_history_unreadable")
        if missing:
            lines.append(t("rank_log_missing_rosters", tags=", ".join(f"[{x}]" for x in missing)))
        if len(entries) < slots_wanted:                      # Review R9 M4/F7: kürzer als die Bänder - prüfen
            lines.append(t("rank_log_short", n=len(entries), want=slots_wanted))
        planned = ranking["season_start"] - rk.RANKING_DAYS * 86400
        if now > planned + LATE_GRACE:
            lines.append(t("rank_log_late"))
        lines += notes
        shot = None
        if not force and source in LIVE_SOURCES:            # Screenshot nur, wenn stfc.pro gerade abgefragt wurde
            shot, why = await snapshot.take(fresh["id"])
            if shot is None:
                lines.append(t("rank_log_shot_failed", reason=why))
        if not force:                                       # Nutzer 2026-12-24: geräumt wird beim Einfrieren
            cleared = await self.clear_for_freeze(guild)
            if cleared:
                lines.append(t("draft_log_cleared", channels=", ".join(cleared)))
            try:                                            # Qoda-Karte gleich mit den Top 6 des neuen Rankings
                await self.refresh_qoda_history(guild, ranking=fresh)
            except Exception:                               # noqa: BLE001 - Karte ist Beiwerk
                log.warning("Qoda-Karte beim Einfrieren nicht aktualisiert", exc_info=True)
        await self._admin(guild, "\n".join(lines), ping=history_failed)
        if not force:                                       # nach dem Start keine Karte „Change Qoda“ (gilt bis zum Start)
            await self.post_qoda_card(guild, fresh, hint=hint)
            await self.post_frozen_ranking(guild, fresh, shot)   # P1 [N]: Rangliste gleich öffentlich (2.2.3)
        return fresh

    async def clear_for_freeze(self, guild: discord.Guild) -> List[str]:
        """Nutzer 2026-12-24: „Das Clearing passiert zum Rank Freeze“ - Territory-Kanal leer, im Qoda-Kanal bleiben die
        beiden Karten; danach kommt die Rangliste und bleibt bis zum nächsten Einfrieren stehen. Läuft gerade eine
        Gebietswahl (sollte beim normalen Einfrieren nie sein), wird nichts geräumt. Ein Fehler hält nichts auf."""
        try:
            cur = await db.current_draft(guild.id)
            if cur is not None and cur["status"] in ("launching", "qoda", "running", "paused"):
                log.warning("Einfrieren ohne Räumen: Gebietswahl %s läuft (%s)", cur["id"], cur["status"])
                return []
            return await self.reset_channels(guild, await db.get_config(guild.id))
        except Exception:                                   # noqa: BLE001 - Räumen ist Beiwerk
            log.warning("Kanäle beim Einfrieren nicht geräumt", exc_info=True)
            return []

    async def post_frozen_ranking(self, guild: discord.Guild, ranking: dict, shot: Optional[str] = None):
        """P1 [N] (Regel 2.2.3): beim Einfrieren die Rangliste als Tabelle (Rang, Platz auf dem Server, Kürzel, Name,
        Power, Gebiete) mit Qoda-Vorschlag und dem stfc.pro-Screenshot im Territory-Kanal posten - wie die Admins bisher
        von Hand (Nutzer 2026-12-24). Das Sheet „Territory Draft“ bekommt sie schon über _show_ranking_in_sheet. Beim
        Einfrieren räumt der Bot den Kanal vorher (clear_for_freeze); der Post bleibt beim Start stehen (seine ID steht
        am Ranking, der Start-Post verlinkt ihn). Ein Fehler hier hält das Einfrieren nicht auf."""
        try:
            entries, _r, values = self.frozen(ranking)
            bands = values.get("bands") or []
            tag_of = {e.get("stfc_id"): e["tag"] for e in entries if e.get("stfc_id") is not None}
            a, b = tag_of.get(ranking.get("qoda_a_id")), tag_of.get(ranking.get("qoda_b_id"))
            when = f"<t:{int(ranking['taken_at'])}:F>" if ranking.get("taken_at") else "?"
            start = f"<t:{int(ranking['draft_at'])}:F>" if ranking.get("draft_at") else "?"
            saved = ranking.get("source") in ("cache", "cache_auto")

            def build(lang):
                grid = snapshot.table(entries, bands, alliance=tl(lang, "rank_table_alliance"),
                                      power_head=tl(lang, "rank_table_power"))
                head = tl(lang, "rank_public_saved" if saved else "rank_public_source", when=when)
                embed = discord.Embed(title=tl(lang, "rank_public_title", season=ranking["season"]),
                                      color=discord.Color.blurple(),
                                      description=f"{head}\n```\n{grid[:3600]}\n```")
                if a or b:
                    embed.add_field(name="👑 Qoda", value=tl(lang, "rank_public_qoda", a=a or "–", b=b or "–"),
                                    inline=False)
                embed.add_field(name=tl(lang, "draft_ranking_how_title"),
                                value=tl(lang, "rank_public_note", when=when, start=start), inline=False)
                if shot:
                    embed.set_image(url=f"attachment://{snapshot.FILENAME}")
                    embed.set_footer(text=tl(lang, "rank_public_shot"))
                return None, embed
            image = discord.File(shot, filename=snapshot.FILENAME) if shot else None
            try:
                msg = await self.post(guild, build, image=image)
                if msg is not None:
                    await db.update_ranking(ranking["id"], public_message_id=msg.id)
            finally:                                        # ohne Senden (kein Kanal, Fehler) bleibt sie sonst offen
                if image is not None:
                    image.close()
        except Exception:                                   # noqa: BLE001 - Anzeige, der Datensatz zählt
            log.warning("Rangliste nicht im Territory-Kanal gepostet", exc_info=True)

    # ---------- Admin-Karte „Change Qoda“ (2.3, U4/U4.1, W10) ----------
    def qoda_card_text(self, ranking: dict) -> str:
        entries, _r, values = self.frozen(ranking)
        tag_of = {e.get("stfc_id"): e["tag"] for e in entries if e.get("stfc_id") is not None}
        a, b = tag_of.get(ranking.get("qoda_a_id")), tag_of.get(ranking.get("qoda_b_id"))
        if ranking.get("qoda_hand"):
            state = t("rank_card_hand", user=f"<@{ranking['qoda_by']}>" if ranking.get("qoda_by") else "–")
        else:
            state = t("rank_card_proposal")
        return t("rank_card", season=ranking["season"], a=a or "–", b=b or "–", state=state, top=values["qoda_top"])

    async def post_qoda_card(self, guild: discord.Guild, ranking: dict, hint: str = "",
                             reason: str = "rank_card_replaced"):
        """Neue Karte nach jedem Einfrieren; eine ältere derselben Season wird geschlossen (W10: erscheint neu).
        reason: Text auf der alten Karte (Überwachung/Vorschau: „a newer card follows“, Review R9 N3)."""
        await self.close_qoda_card(guild, ranking, reason)
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return
        view = discord.ui.View(timeout=None)
        view.add_item(RankQodaButton(ranking["id"]))
        if ranking.get("qoda_wait_until"):                  # W9: ein Start wartet auf diese Karte
            view.add_item(RankProposalButton(ranking["id"]))
        text = self.qoda_card_text(ranking) + (f"\n\n{hint}" if hint else "")
        try:
            msg = await channel.send(embed=logs.embed(t("rank_card_t"), logs.ORANGE if hint else logs.BLUE, [],
                                                      description=text), view=view)
        except discord.HTTPException as exc:
            log.warning("Qoda-Karte nicht gepostet: %s", exc)
            return
        await db.update_ranking(ranking["id"], card_message_id=msg.id)

    async def close_qoda_card(self, guild: discord.Guild, ranking: dict, reason: str) -> dict:
        """Karte schließen (only_if: genau einmal) - beim Start zuerst, danach wird die Hand-Qoda gelesen."""
        mid = ranking.get("card_message_id")
        if mid and await db.update_ranking(ranking["id"], only_if={"card_message_id": mid}, card_message_id=None):
            channel = admin_channel(guild, await db.get_config(guild.id))
            if channel is not None:
                try:
                    msg = await channel.fetch_message(mid)
                    await msg.edit(embed=logs.embed(t("rank_card_t"), logs.GREY, [],
                                                    description=self.qoda_card_text(ranking) + "\n\n" + t(reason)),
                                   view=None)
                except discord.HTTPException as exc:
                    log.info("Qoda-Karte %s nicht geschlossen: %s", mid, exc)
        return await db.get_ranking(ranking["id"]) or ranking

    async def _card_ranking(self, interaction: discord.Interaction, ranking_id: int) -> Optional[dict]:
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return None
        row = await db.get_ranking(ranking_id)
        clicked = getattr(getattr(interaction, "message", None), "id", None)
        if row is None or row["status"] != "frozen" or not row.get("card_message_id") or \
                (isinstance(clicked, int) and clicked != row["card_message_id"]):
            # Review R9 N4: Formular von einer inzwischen ersetzten Karte - nicht auf die neue Karte schreiben
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return None
        from bot401.cogs.draft import STARTED
        if await db.draft_started_for(interaction.guild_id, row["season_start"], STARTED):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)   # Review R10 N3
            return None
        return row

    async def rank_qoda_open(self, interaction: discord.Interaction, ranking_id: int):
        row = await self._card_ranking(interaction, ranking_id)
        if row is None:
            return
        entries, _r, _v = self.frozen(row)
        tag_of = {e.get("stfc_id"): e["tag"] for e in entries if e.get("stfc_id") is not None}
        await interaction.response.send_modal(RankQodaModal(self, ranking_id, tag_of.get(row.get("qoda_a_id"), ""),
                                                            tag_of.get(row.get("qoda_b_id"), "")))

    async def rank_qoda_submit(self, interaction: discord.Interaction, ranking_id: int, a: Optional[str],
                               b: Optional[str]):
        row = await self._card_ranking(interaction, ranking_id)
        if row is None:
            return
        entries, _r, values = self.frozen(row)
        by_fold = {e["tag"].casefold(): e["tag"] for e in entries}   # Review R15 N1: wie QodaModal (casefold)
        a, b = (by_fold.get(x.casefold(), x) if x else None for x in (a, b))
        if b and not a:                                     # Review R10 M3: ein einzelner Halter steht immer in A
            a, b = b, None
        top = rk.top_tags(entries, values["qoda_top"])
        bad = [x for x in (a, b) if x and x not in top]
        if bad or (a and a == b):
            await interaction.response.send_message(
                t("rank_qoda_not_top", tag=bad[0], top=values["qoda_top"]) if bad else t("draft_qoda_same"),
                ephemeral=True)
            return
        id_of = {e["tag"]: e.get("stfc_id") for e in entries}
        if (a and id_of.get(a) is None) or (b and id_of.get(b) is None):
            await interaction.response.send_message(t("rank_qoda_no_id"), ephemeral=True)
            return
        if not await db.update_ranking(ranking_id, only_if={"card_message_id": row["card_message_id"]},
                                       qoda_a_id=id_of.get(a), qoda_b_id=id_of.get(b), qoda_hand=1, qoda_unchecked=0,
                                       qoda_by=interaction.user.id):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return
        fresh = await db.get_ranking(ranking_id)
        await interaction.response.edit_message(embed=logs.embed(t("rank_card_t"), logs.BLUE, [],
                                                                 description=self.qoda_card_text(fresh)))
        await self._admin(interaction.guild, t("rank_log_qoda_hand", season=row["season"], a=a or "–", b=b or "–",
                                               user=interaction.user.mention))
        if row.get("qoda_wait_until") and await db.update_ranking(
                ranking_id, only_if={"qoda_wait_until": row["qoda_wait_until"]}, qoda_wait_until=None):
            await db.wake_waiting_start(ranking_id, time.time())     # X14: wartender Start geht gleich los

    async def rank_proposal_now(self, interaction: discord.Interaction, ranking_id: int):
        """W9 [N]: Vorschlag sofort übernehmen - der wartende Start geht gleich los (Hand-Qoda wie gespeichert,
        fehlende Halter füllt der Start nach 5.2)."""
        row = await self._card_ranking(interaction, ranking_id)
        if row is None:
            return
        until = row.get("qoda_wait_until")
        if not until or not await db.update_ranking(ranking_id, only_if={"qoda_wait_until": until},
                                                    qoda_wait_until=None):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return
        await interaction.response.defer()
        await self.close_qoda_card(interaction.guild, row, "rank_card_proposal_used")
        await db.wake_waiting_start(ranking_id, time.time())
        await self._admin(interaction.guild, t("rank_log_proposal_now", season=row["season"],
                                               user=interaction.user.mention))

    async def _show_ranking_in_sheet(self, entries: List[dict], bands: List[List[int]]):
        client = getattr(self.sheet, "client", None) if self.sheet else None
        if client is None:
            return
        try:
            await client.replace(sheets.TERRITORY, rk.sheet_rows(entries, bands))
        except Exception:                                   # noqa: BLE001 - Anzeige, der Datensatz zählt
            log.warning("Ranking nicht ins Sheet geschrieben", exc_info=True)

    @staticmethod
    def frozen(ranking: Optional[dict]) -> Tuple[List[dict], Dict[str, List[int]], dict]:
        """Datensatz -> (Rangliste, Mitgliederlisten je stfc.pro-ID als Text, eingefrorene Werte)."""
        if not ranking or ranking.get("status") not in ("frozen", "used"):   # used = Season begonnen (Z19)
            return [], {}, dict(rv.DEFAULTS)
        return (json.loads(ranking["entries"] or "[]"), json.loads(ranking["rosters"] or "{}"),
                dict(rv.DEFAULTS, **json.loads(ranking["rule_values"] or "{}")))

    # ---------- Überwachung zwischen Ranking und Start (W2) ----------
    async def monitor_rankings(self, guild: discord.Guild, now: Optional[float] = None):
        """Eingefrorene Rankings mit geplantem Draft: einmal täglich und 1 h vor dem Start gegen stfc.pro prüfen
        (Serverseite + Mitgliederlisten). Nur Meldung und Karte (V8) - geändert wird nichts; beim Start lässt der Bot
        Weggefallene aus, die Reserve rückt nach. Jede Beobachtung wird nur einmal gemeldet."""
        now = time.time() if now is None else float(now)
        for r in await db.open_rankings(guild.id):
            if r["status"] != "frozen":
                continue
            draft = await db.scheduled_draft_for(r["id"])
            if draft is None or not draft.get("begin_at") or draft["begin_at"] <= now:
                continue
            last = r.get("monitor_at") or r.get("taken_at") or 0
            pre = (draft["begin_at"] - now <= MONITOR_BEFORE and not r.get("monitor_pre")
                   and now - (r.get("monitor_at") or 0) >= MONITOR_RETRY)
            if not pre and now - last < MONITOR_EVERY:
                continue
            result = await self.check_frozen(r)
            if result is None:                                 # stfc.pro nicht erreichbar: später erneut
                await db.update_ranking(r["id"], monitor_at=now if pre else now - MONITOR_EVERY + 3600)
                continue
            fields = {"monitor_at": now, "monitor_seen": json.dumps(sorted(result["keys"]))}
            if pre:
                fields["monitor_pre"] = 1
            seen = set(json.loads(r.get("monitor_seen") or "[]"))
            await db.update_ranking(r["id"], **fields)
            new_keys = result["keys"] - seen
            if not new_keys:
                back = sorted(k.split(":", 1)[1] for k in seen - result["keys"])
                if back:                                       # Review R9 N9: Rückkehr einmal melden
                    await self._admin(guild, t("rank_monitor_back", season=r["season"],
                                               tags=", ".join(f"[{x}]" for x in back)))
                continue
            # nur neu betroffene Halter pingen und neue Karte (Review R9 N6)
            holders = [x for x in result["holders"] if f"gone:{x}" in new_keys or f"merge:{x}" in new_keys]
            lines = [t("rank_log_monitor", season=r["season"], start=f"<t:{int(draft['begin_at'])}:F>")]
            lines += [t("rank_monitor_gone", tag=tag) for tag in result["gone"]]
            for ev in result["merges"]:
                if ev["kind"] == "into_draft":
                    lines.append(t("rank_monitor_merge", src=ev["src_tag"], dst=ev["dst_tag"],
                                   pct=int(ev["ratio"] * 100)))
                else:
                    lines.append(t("rank_monitor_merge_new", src=", ".join(f"[{x[1]}]" for x in ev["sources"]),
                                   dst=ev["target_tag"]))
            conflicts = result.get("conflicts") or []
            lines += [t("rank_dup_line", tag=c["tag"], sid=c["stfc_id"], now=c.get("now_tag") or "?",
                        other=c["other_id"]) for c in conflicts]
            lines.append(t("rank_monitor_footer"))
            view = keep_view(r["id"], result["merges"])
            if view is not None:
                lines.append(t("rank_monitor_keep_hint"))
            if conflicts:                                      # Y7b [N]: Start hält sonst an - jetzt übernehmen?
                from bot401.cogs.rename import ApplyRenameButton
                lines.append(t("rank_monitor_dup_hint"))
                view = view or discord.ui.View(timeout=None)
                for c in [c for c in conflicts if c.get("now_tag")][:4]:
                    view.add_item(ApplyRenameButton(c["stfc_id"], t("btn_apply_rename_to", old=c["tag"],
                                                                     new=c["now_tag"])))
            await self._admin(guild, "\n".join(lines), ping=bool(holders) or bool(conflicts), view=view)
            if holders:
                a, b = result["next_pair"]
                await self.post_qoda_card(guild, await db.get_ranking(r["id"]), reason="rank_card_superseded",
                                          hint=t("rank_card_hint", tags=", ".join(f"[{x}]" for x in holders),
                                                 a=a or "–", b=b or "–"))

    async def check_frozen(self, ranking: dict) -> Optional[dict]:
        """Vergleich Ranking-Datensatz ↔ stfc.pro jetzt. None = stfc.pro nicht erreichbar oder unplausibel."""
        from bot401.cogs.draft import MERGE_SHRINK_MAX, detect_merges   # draft importiert dieses Modul
        rename_cog = self.bot.get_cog("RenameCog")
        pro = getattr(rename_cog, "pro", None)
        if pro is None:
            return None
        try:
            found = await pro.alliances(stale_ok=False)
        except Exception:                                   # noqa: BLE001
            found = None
        if not found:
            return None
        entries, rosters, values = self.frozen(ranking)
        live_by_id = {a.alliance_id: a for a in found.values() if isinstance(getattr(a, "alliance_id", None), int)}
        known = [e for e in entries if e.get("stfc_id") is not None]
        if not known or sum(1 for e in known if e["stfc_id"] in live_by_id) * 2 < len(known):
            return None
        snapshots = {e["rank"]: {"stfc_id": e["stfc_id"], "tag": e["tag"],
                                 "members": set(rosters.get(str(e["stfc_id"])) or ())} for e in known}
        live_rosters = await self._fetch_rosters(rename_cog, [e["stfc_id"] for e in known
                                                              if e["stfc_id"] in live_by_id])
        # Review R9 M4: fehlende Mitgliederlisten (Abruf gescheitert, Sheet-Ranking) nachtragen, solange die Allianz
        # noch besteht - sonst erkennt keine spätere Prüfung ihre Fusion
        fill = {str(sid): sorted(members) for sid, members in live_rosters.items()
                if members and not rosters.get(str(sid))}
        if fill and ranking.get("status") == "frozen":
            rosters = dict(rosters, **fill)
            tags_left = [e["tag"] for e in entries if not rosters.get(str(e.get("stfc_id")))]
            await db.update_ranking(ranking["id"], only_if={"status": "frozen"}, rosters=json.dumps(rosters),
                                    missing_rosters=json.dumps(tags_left))
            for e in known:
                if str(e["stfc_id"]) in fill:
                    snapshots[e["rank"]]["members"] = set(fill[str(e["stfc_id"])])
        merges = detect_merges(snapshots, live_by_id, live_rosters)
        # Review R9 M2: Stufe 2 wie check_draft_health - bei >= 2 geschrumpften/verschwundenen ohne Treffer auch die
        # übrigen Allianzen der Serverseite abfragen (Fall A + B -> neue Allianz)
        matched = {ev["src_rank"] for ev in merges if ev["kind"] == "into_draft"}
        shrunk = [e["rank"] for e in known if e["rank"] not in matched and (
            e["stfc_id"] not in live_by_id or int(getattr(live_by_id[e["stfc_id"]], "players", 0) or 0) <= MERGE_SHRINK_MAX)]
        if len(shrunk) >= 2:
            ids = {e["stfc_id"] for e in known}
            extra = [aid for aid, info in sorted(live_by_id.items())
                     if aid not in ids and int(getattr(info, "players", 0) or 0) > MERGE_SHRINK_MAX]
            live_rosters = dict(live_rosters)
            live_rosters.update(await self._fetch_rosters(rename_cog, extra))
            merges = detect_merges(snapshots, live_by_id, live_rosters)
        from bot401.cogs import draft as _draft          # Review R11 M4: dieselbe Wirkung wie beim Start
        # Review R12 M2: Reihenfolge und Qoda-Paar wie beim Start (plan_start_merges + start_qoda_pair), mit den
        # Admin-Entscheidungen U9 (Y bleibt) und F12 (Z oben / beide raus)
        after, pairs, _open_new, info = _draft.plan_start_merges(ranking, entries, merges)
        merged = {old for old, _new in pairs} | set(info["dropped"])
        reported = {ev["src_tag"] for ev in merges if ev["kind"] == "into_draft"}      # gemeldet, auch wenn behalten
        if _draft.MERGE_NEW_AT_START:
            reported |= {src[1] for ev in merges if ev["kind"] == "into_new" for src in ev["sources"]}
        gone = [e["tag"] for e in known if e["stfc_id"] not in live_by_id and e["tag"] not in merged | reported]
        lost = set(gone) | merged
        keys = {f"gone:{x}" for x in gone} | {f"merge:{x}" for x in reported}    # je Beobachtung, nicht je Entscheidung
        keys |= {f"new:{src[1]}" for ev in merges if ev["kind"] == "into_new" for src in ev["sources"]}   # gemeldet
        tag_of = {e["stfc_id"]: e["tag"] for e in known}
        holders = [x for x in (tag_of.get(ranking.get("qoda_a_id")), tag_of.get(ranking.get("qoda_b_id"))) if x]
        after = [e for e in after if e["tag"] not in set(gone)]
        kept = [e["tag"] for e in after]
        tag_by_id = _draft.holder_tags(after, {e["stfc_id"]: e["tag"] for e in after if e.get("stfc_id") is not None},
                                       ranking)        # wie beim Start (4.3, V3)
        a, b = _draft.start_qoda_pair(ranking, kept, tag_by_id, values["qoda_top"], await self.qoda_history())
        conflicts = _draft.tag_conflicts(entries, found, await self.bot_tags())    # Y7b [N]
        keys |= {f"dup:{c['tag']}" for c in conflicts}
        return {"gone": gone, "merges": merges, "lost": lost, "keys": keys, "holders": holders,
                "next_pair": (a, b), "conflicts": conflicts}

