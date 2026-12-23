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

from bot401 import db, ranking as rk, rule_values as rv, sheets
from bot401.cogs.setup import forum_map
from bot401.texts import t

log = logging.getLogger("bot401.draft")
LATE_GRACE = 3600            # Ranking später als 1 h nach dem Termin (Regel 2.2.2) -> Hinweis im Admin-Log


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
        return fresh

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
