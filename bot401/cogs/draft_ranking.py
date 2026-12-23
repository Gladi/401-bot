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

from bot401 import db, logs, ranking as rk, rule_values as rv, sheets
from bot401.cogs.setup import admin_channel, forum_map
from bot401.cogs.verify import is_admin
from bot401.texts import t
from bot401.util import guarded

log = logging.getLogger("bot401.draft")
LATE_GRACE = 3600            # Ranking später als 1 h nach dem Termin (Regel 2.2.2) -> Hinweis im Admin-Log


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


class RankingMixin:
    async def season_values(self, guild_id: int, season_start: float) -> Tuple[dict, Dict[str, int], List[str]]:
        rc = self.bot.get_cog("RulesCog")
        if rc is None:
            return dict(rv.DEFAULTS), {}, []
        return await rc.season_values(guild_id, season_start)

    async def qoda_history(self) -> list:
        if not self.sheet or getattr(self.sheet, "client", None) is None:
            return []
        try:
            return sheets.parse_qoda_history(await self.sheet.client.values(sheets.QODA))
        except Exception:                                   # noqa: BLE001 - ohne Historie: Vorschlag nach Rang
            log.warning("Qoda-Historie nicht lesbar")
            return []

    async def freeze_season(self, guild: discord.Guild, ranking: dict, source: str,
                            by: Optional[int] = None) -> Optional[dict]:
        """Friert das Ranking dieser Season ein. None = stfc.pro nicht erreichbar (nichts geändert).
        source: auto (Termin), late (beim Planen nachgezogen), manual (/draft ranking), sheet (Rückfall)."""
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
        id_items = [(a.alliance_id, a.tag, a.name if isinstance(getattr(a, "name", None), str) else a.tag)
                    for a in found.values() if isinstance(getattr(a, "alliance_id", None), int)]
        if id_items:
            await db.upsert_alliance_identities(id_items)
        config = await db.get_config(guild.id)
        entries = rk.build_entries(found.values(), forum_map(guild, config), await self.bot_tags())
        rosters = await self._fetch_rosters(rename_cog, [e["stfc_id"] for e in entries if e["stfc_id"] is not None])
        missing = [e["tag"] for e in entries if e["stfc_id"] not in rosters]
        values, sources, notes = await self.season_values(guild.id, ranking["season_start"])
        top = rk.top_tags(entries, values["qoda_top"])
        tag_of = {e["stfc_id"]: e["tag"] for e in entries if e["stfc_id"] is not None}
        id_of = {e["tag"]: e["stfc_id"] for e in entries}
        hand = bool(ranking.get("qoda_hand"))
        kept = hand and tag_of.get(ranking.get("qoda_a_id")) in top and tag_of.get(ranking.get("qoda_b_id")) in top
        if kept:
            qa, qb = ranking["qoda_a_id"], ranking["qoda_b_id"]
        else:
            a, b = sheets.qoda_proposal(await self.qoda_history(), [e["tag"] for e in entries], values["qoda_top"])
            qa, qb = id_of.get(a), id_of.get(b)
        now = time.time()
        ok = await db.freeze_ranking(
            ranking["id"], None, taken_at=now, source=source, entries=json.dumps(entries),
            rosters=json.dumps({str(k): sorted(v) for k, v in rosters.items()}), missing_rosters=json.dumps(missing),
            rule_values=json.dumps(values), value_sources=json.dumps(sources), qoda_a_id=qa, qoda_b_id=qb,
            qoda_hand=1 if kept else 0, qoda_by=ranking.get("qoda_by") if kept else None)
        if not ok:
            return None
        fresh = await db.get_ranking(ranking["id"])
        await self._show_ranking_in_sheet(entries, values["bands"])
        lines = [t("rank_log_frozen", season=ranking["season"], n=len(entries), source=t(f"rank_source_{source}"),
                   user=f"<@{by}>" if by else "–", day=f"<t:{int(ranking['season_start'])}:D>"),
                 t("rank_log_values", bands=rv.fmt("bands", values["bands"]), tier=rv.fmt("min_tier", values["min_tier"]),
                   hours=values["hours"]),
                 t("rank_log_qoda", a=tag_of.get(qa) or "–", b=tag_of.get(qb) or "–")]
        if hand and not kept:
            lines.append(t("rank_log_hand_dropped"))
        if missing:
            lines.append(t("rank_log_missing_rosters", tags=", ".join(f"[{x}]" for x in missing)))
        planned = ranking["season_start"] - rk.RANKING_DAYS * 86400
        if now > planned + LATE_GRACE:
            lines.append(t("rank_log_late"))
        lines += notes
        await self._admin(guild, "\n".join(lines))
        await self.post_qoda_card(guild, fresh)
        return fresh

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

    async def post_qoda_card(self, guild: discord.Guild, ranking: dict):
        """Neue Karte nach jedem Einfrieren; eine ältere derselben Season wird geschlossen (W10: erscheint neu)."""
        await self.close_qoda_card(guild, ranking, "rank_card_replaced")
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return
        view = discord.ui.View(timeout=None)
        view.add_item(RankQodaButton(ranking["id"]))
        try:
            msg = await channel.send(embed=logs.embed(t("rank_card_t"), logs.BLUE, [],
                                                      description=self.qoda_card_text(ranking)), view=view)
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
        if row is None or row["status"] != "frozen" or not row.get("card_message_id"):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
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
                                       qoda_a_id=id_of.get(a), qoda_b_id=id_of.get(b), qoda_hand=1,
                                       qoda_by=interaction.user.id):
            await interaction.response.send_message(t("rank_card_closed"), ephemeral=True)
            return
        fresh = await db.get_ranking(ranking_id)
        await interaction.response.edit_message(embed=logs.embed(t("rank_card_t"), logs.BLUE, [],
                                                                 description=self.qoda_card_text(fresh)))
        await self._admin(interaction.guild, t("rank_log_qoda_hand", season=row["season"], a=a or "–", b=b or "–",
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
        if not ranking or ranking.get("status") != "frozen":
            return [], {}, dict(rv.DEFAULTS)
        return (json.loads(ranking["entries"] or "[]"), json.loads(ranking["rosters"] or "{}"),
                dict(rv.DEFAULTS, **json.loads(ranking["rule_values"] or "{}")))
