"""Paket 5 (Draft-Seite) und X13/W7: Ausschluss je Season, Revoke-Wirkung, Allianz am Zug ohne Ansprechpartner.

- rankings.excluded: [{tag, stfc_id, reason, source (manual | revoked), by, at}] je Season. Gilt für Start, Neustart
  und cancel + start (start_plan_from lässt diese Einträge aus, die Reserve rückt nach). „dissolved/merged“ stehen
  nicht in dieser Liste - ein Neustart prüft sie ohnehin neu gegen stfc.pro.
- /draft exclude TAG reason (Admins, geloggt): vor dem Start nur der Eintrag; in qoda/running/paused nach Rückfrage
  wie eine Auflösung nach 4.1/4.2 (Status „excluded“).
- /draft exclude TAG undo: vor dem Start oder solange kein Aufgerückter gewählt hat (wie /draft restore).
- Revoke (5.3) nutzt exclude_alliance(source="revoked") - ohne Rückfrage, die Admins haben auf der Karte entschieden.
- 5.2/5.3: verliert die Allianz am Zug alle Ansprechpartner, Admin-Karte mit Ping und „Extend 8 h“, keine Automatik.
"""
import json
import logging
import time
from typing import List, Optional, Tuple

import discord
from discord import app_commands

from bot401 import db, logs
from bot401.cogs.setup import _role, admin_channel
from bot401.cogs.verify import is_admin
from bot401.texts import t
from bot401.util import SafeView, guarded

log = logging.getLogger(__name__)

NOCONTACT_EXTEND_HOURS = 8
EXCLUDE_SOURCES = ("manual", "revoked")


def _d():
    from bot401.cogs import draft as _draft          # draft importiert dieses Modul
    return _draft


def excluded_of(ranking: Optional[dict]) -> List[dict]:
    """Ausschlussliste eines Ranking-Datensatzes (fehlerhafte Einträge fallen weg)."""
    try:
        rows = json.loads((ranking or {}).get("excluded") or "[]")
    except (TypeError, ValueError):
        rows = []
    return [r for r in rows if isinstance(r, dict) and r.get("tag")]


def matches(entry: dict, item: dict) -> bool:
    """Gehört der Ausschluss `item` zu diesem Ranking-Eintrag? Über die stfc.pro-ID, wenn beide eine haben (eine
    Umbenennung ändert nichts), sonst über das Kürzel."""
    if entry.get("stfc_id") is not None and item.get("stfc_id") is not None:
        return int(entry["stfc_id"]) == int(item["stfc_id"])
    return str(entry.get("tag", "")).upper() == str(item.get("tag", "")).upper()


def without_excluded(entries: List[dict], excluded: List[dict]) -> Tuple[List[dict], List[str]]:
    """Ranking-Einträge ohne die ausgeschlossenen; zweites Feld: die ausgelassenen Kürzel."""
    kept, out = [], []
    for e in entries:
        if any(matches(e, x) for x in excluded):
            out.append(e["tag"])
        else:
            kept.append(e)
    return kept, out


class ExcludeConfirmView(SafeView):
    """X13: /draft exclude im laufenden Draft wirkt wie eine Auflösung - erst nach Rückfrage."""

    def __init__(self, cog, user_id: int, tag: str, reason: str):
        super().__init__(timeout=600)
        self.cog, self.user_id, self.tag, self.reason = cog, user_id, tag, reason

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await _d().still_admin(interaction, self.user_id)

    @discord.ui.button(label="Exclude now", style=discord.ButtonStyle.danger)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="⏳", view=None)
        res = await self.cog.exclude_alliance(interaction.guild, self.tag, self.reason, "manual", interaction.user)
        await interaction.edit_original_response(content=self.cog.exclude_reply(res))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="👍", view=None)


class NoContactButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:card:tnocontact:(?P<cid>\d+)"):
    """5.2/5.3 [N, R22]: Allianz am Zug hat niemanden mehr, der wählen darf - „Extend 8 h“ (nur auf Klick)."""

    def __init__(self, card_id: int):
        super().__init__(discord.ui.Button(label=t("draft_tnocontact_btn")[:80], style=discord.ButtonStyle.primary,
                                           custom_id=f"b401:card:tnocontact:{card_id}"))
        self.card_id = card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").nocontact_click(interaction, self.card_id)


class AllianceMixin:
    """Wird von DraftCog geerbt (self.lock, self.post, self._admin ...)."""

    # ---------- Ausschluss je Season (X13/W7) ----------
    async def exclusion_ranking(self, guild_id: int) -> Optional[dict]:
        """Ranking-Datensatz, für den ein Ausschluss gilt: der des aktuellen Drafts, sonst der neueste offene
        Datensatz, dessen Season noch nicht begonnen hat. None = nichts zu tun (Draft vorbei / keiner geplant)."""
        d = _d()
        draft = await db.current_draft(guild_id)
        if draft is not None and draft.get("ranking_id"):
            row = await db.get_ranking(draft["ranking_id"])
            if row is not None:
                return row
        for row in reversed(await db.open_rankings(guild_id)):
            if not await db.draft_started_for(guild_id, row["season_start"], d.STARTED):
                return row
        return None

    async def _set_excluded(self, ranking: dict, tag: str, stfc_id: Optional[int], reason: str, source: str,
                            by: Optional[int]) -> bool:
        """Eintrag anlegen (ein Kürzel nur einmal). False = schon ausgeschlossen."""
        rows = excluded_of(await db.get_ranking(ranking["id"]))
        item = {"tag": tag, "stfc_id": stfc_id}
        if any(matches(item, x) for x in rows):
            return False
        rows.append({"tag": tag, "stfc_id": stfc_id, "reason": reason, "source": source, "by": by,
                     "at": time.time()})
        await db.update_ranking(ranking["id"], excluded=json.dumps(rows))
        return True

    async def _unset_excluded(self, ranking: Optional[dict], tag: str) -> Optional[dict]:
        """Eintrag entfernen -> der entfernte Eintrag oder None."""
        if ranking is None:
            return None
        rows = excluded_of(await db.get_ranking(ranking["id"]))
        item = {"tag": tag, "stfc_id": (await db.alliance_id_map(applied=True)).get(tag.upper())}
        hit = next((x for x in rows if matches(item, x)), None)        # über die ID: auch nach einer Umbenennung
        if hit is None:
            return None
        await db.update_ranking(ranking["id"], excluded=json.dumps([x for x in rows if x is not hit]))
        return hit

    async def exclude_alliance(self, guild: discord.Guild, tag: str, reason: str, source: str,
                               user: Optional[discord.abc.User] = None) -> dict:
        """Allianz für die Season ausschließen (manual) bzw. ihr die Berechtigung entziehen (revoked).
        -> {"listed": bool, "dropped": bool, "season": str|None, "tag": tag}."""
        tag = tag.strip().strip("[]").upper()
        ranking = await self.exclusion_ranking(guild.id)
        draft = await db.current_draft(guild.id)
        running = draft is not None and draft["status"] in ("qoda", "running", "paused")
        season = ranking["season"] if ranking else (draft["season"] if running else None)
        out = {"tag": tag, "listed": False, "dropped": False, "season": season}
        if season is None:
            return out
        if ranking is not None:
            ident = await db.alliance_id_map(applied=True)
            out["listed"] = await self._set_excluded(ranking, tag, ident.get(tag), reason, source,
                                                     user.id if user is not None else None)
        if running:
            out["dropped"] = await self.drop_excluded(guild, draft["id"], tag)
        who = user.mention if user is not None else "the bot"
        await self._admin(guild, t("draft_log_excluded_listed", tag=tag, season=season, reason=reason or "–",
                                   source=source, user=who)
                          + ("\n" + t("draft_log_excluded_in_draft") if out["dropped"] else ""))
        return out

    async def drop_excluded(self, guild: discord.Guild, draft_id: int, tag: str) -> bool:
        """Ausschluss im laufenden Draft: wie eine Auflösung (4.1), Qoda-Halter wie 4.2. Auch in einer Pause."""
        async with self.lock:
            draft = await db.get_draft(draft_id)
            if draft is None or draft["status"] not in ("qoda", "running", "paused"):
                return False
            slots = await db.draft_slots(draft_id)
            slot = next((s for s in slots if s["tag"].upper() == tag.upper()), None)
            if slot is None or slot["status"] not in ("waiting", "active", "done"):
                return False
            init_rank = next((r for r, s in (await db.draft_snapshot(draft_id)).items()
                              if str(s.get("tag", "")).upper() == tag.upper()), None)
            qinfo = await self._qoda_lost_locked(draft, slots, slot)
            lost = await self._drop_slot_locked(draft, slots, slot, init_rank, "excluded")
        await self._after_drop(guild, draft, lost, "excluded")
        if qinfo is not None:
            await self._after_qoda_lost(guild, draft, qinfo, "excluded")
        return True

    async def undo_exclusion(self, guild: discord.Guild, tag: str, user: discord.abc.User) -> str:
        """/draft exclude TAG undo -> Antworttext. Im Draft über /draft restore (nur solange kein Aufgerückter
        gewählt hat), vorher nur der Eintrag."""
        tag = tag.strip().strip("[]").upper()
        draft = await db.current_draft(guild.id)
        if draft is not None and draft["status"] in ("qoda", "running", "paused"):
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["tag"].upper() == tag), None)
            if slot is not None and slot["status"] == "excluded":
                return await self.restore_slot(guild, tag, user)
        hit = await self._unset_excluded(await self.exclusion_ranking(guild.id), tag)
        if hit is None:
            return t("draft_exclude_undo_none", tag=tag)
        await self._admin(guild, t("draft_log_exclude_undone", tag=tag, user=user.mention,
                                   reason=hit.get("reason") or "–"))
        return t("draft_exclude_undo_done", tag=tag)

    def exclude_reply(self, res: dict) -> str:
        if res.get("season") is None:
            return t("draft_exclude_no_season", tag=res["tag"])
        if res.get("dropped"):
            return t("draft_exclude_done_draft", tag=res["tag"], season=res["season"])
        if not res.get("listed"):
            return t("draft_exclude_already", tag=res["tag"], season=res["season"])
        return t("draft_exclude_done", tag=res["tag"], season=res["season"])

    @app_commands.command(name="exclude", description="Exclude an alliance from this season's draft, or undo it")
    @app_commands.describe(tag="Alliance tag", reason="Why (logged, required to exclude)",
                           undo="Take a manual exclusion back (before the start, or while nobody moved up has picked)")
    async def exclude(self, interaction: discord.Interaction, tag: str, reason: str = "", undo: bool = False):
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        clean = tag.strip().strip("[]").upper()
        if undo:
            await interaction.response.defer(ephemeral=True, thinking=True)
            await interaction.followup.send(await self.undo_exclusion(interaction.guild, clean, interaction.user),
                                            ephemeral=True)
            return
        if not reason.strip():
            await interaction.response.send_message(t("draft_exclude_need_reason"), ephemeral=True)
            return
        draft = await db.current_draft(interaction.guild_id)
        if draft is not None and draft["status"] in ("qoda", "running", "paused") and any(
                s["tag"].upper() == clean and s["status"] in ("waiting", "active", "done")
                for s in await db.draft_slots(draft["id"])):
            await interaction.response.send_message(
                t("draft_exclude_confirm", tag=clean), ephemeral=True,
                view=ExcludeConfirmView(self, interaction.user.id, clean, reason.strip()))
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        res = await self.exclude_alliance(interaction.guild, clean, reason.strip(), "manual", interaction.user)
        await interaction.followup.send(self.exclude_reply(res), ephemeral=True)

    # ---------- Allianz am Zug ohne Ansprechpartner (5.2/5.3) ----------
    async def check_contacts_lost(self, guild: discord.Guild, tag: str) -> bool:
        """Nach einem Rollenentzug: hat die Allianz am Zug (bzw. eine offene Qoda-Frage) niemanden mehr, der handeln
        darf, bekommen die Admins eine Karte mit Ping und „Extend 8 h“. True = Karte angelegt."""
        draft = await db.current_draft(guild.id)
        if draft is None or draft["status"] not in ("qoda", "running", "paused") or await self.contacts(guild, tag):
            return False
        if draft["status"] == "qoda":                   # offene Qoda-Frage: die vorhandene R22-Karte
            for side in ("a", "b"):
                if draft.get(f"qoda_{side}") == tag and draft.get(f"{side}_choice") == "pending":
                    if not any(c["ref"] == side for c in await db.open_cards(guild.id, draft["id"], "qoda_nocontact")):
                        await self.open_qoda_card(guild, draft, "qoda_nocontact", side, tag)
                        return True
            return False
        slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
        if slot is None or slot["tag"] != tag:
            return False
        if any(c["ref"] == tag for c in await db.open_cards(guild.id, draft["id"], "turn_nocontact")):
            return False
        cid = await db.open_card(guild.id, draft["id"], "turn_nocontact", ref=tag,
                                 data={"tag": tag, "rank": slot["rank"], "season": draft["season"]})
        card = await db.get_card(cid)
        if card is not None:
            await self.post_registered_card(guild, card)
        return True

    async def _post_nocontact_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = card["data"] if isinstance(card["data"], dict) else _d()._json_of(card["data"], {})
        view = discord.ui.View(timeout=None)
        view.add_item(NoContactButton(card["id"]))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_tnocontact_card_t"), logs.ORANGE, [],
                                                   description=t("draft_tnocontact_card", tag=data.get("tag", "?"),
                                                                 hours=NOCONTACT_EXTEND_HOURS)),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def nocontact_click(self, interaction: discord.Interaction, card_id: int):
        """„Extend 8 h“: Frist des Zugs verlängern - nur, solange dieselbe Allianz am Zug ist und der Draft läuft."""
        d = _d()
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("running", "paused"))
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        tag = d._json_of(card["data"], {}).get("tag")
        async with self.lock:
            draft = await db.get_draft(card["draft_id"])
            slot = next((s for s in await db.draft_slots(draft["id"]) if s["status"] == "active"), None)
            if draft["status"] != "running" or slot is None or slot["tag"] != tag or not slot.get("deadline"):
                await interaction.response.send_message(t("draft_tnocontact_stale"), ephemeral=True)
                return
            deadline = slot["deadline"] + NOCONTACT_EXTEND_HOURS * d.HOUR
            remind = {"remind_at": slot["remind_at"] + NOCONTACT_EXTEND_HOURS * d.HOUR} if slot.get("remind_at") else {}
            await db.update_slot(draft["id"], slot["rank"], deadline=deadline, **remind)
            await db.close_card(card_id, "extend")
        await interaction.response.edit_message(view=None)
        await self.say(interaction.guild, "draft_extended", tag=tag, when=f"<t:{int(deadline)}:F>",
                       user=interaction.user.mention)
        await self._admin(interaction.guild, t("draft_log_tnocontact_extend", user=interaction.user.mention, tag=tag,
                                               when=f"<t:{int(deadline)}:F>"))
