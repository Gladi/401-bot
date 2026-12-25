"""Paket 2.6/2.7: Fehlbestand vorbeugen und Sackgasse.

- 2.6: Prüfung „bekommen alle Späteren noch ihre volle Zahl?“ mit Regel 4.2 (geltende Stufe) und Reihenfolge
  (TerritoryMap.can_fill_ordered, Zeitgrenze in der Suche selbst, immer in asyncio.to_thread). Stufe 1 lehnt Wahlen ab,
  die spätere Ränge um ihre volle Zahl bringen (Ausnahme: es gibt gar keine Wahl ohne Fehlbestand); Stufe 2 warnt
  wie bisher. „Call for help“ pausiert den Draft (Grund help) und legt eine Admin-Karte an.
- Unklares Ergebnis nach 3 Minuten (nur Stufe 1): Annahme unter Vorbehalt, Pause (unknown_check), Admin-Karte
  „Pick is fine – resume“ / „Undo pick“, Hintergrundprüfung bis 30 Minuten aktualisiert die Karte.
- 2.7: nach jedem geöffneten Zug wird gespeichert, ob alle noch ihre volle Zahl bekommen können (draft_events.feasible);
  daraus ergibt sich die verursachende Wahl für „Undo to [TAG]“. Volle Zahl nur noch mit 4.2-Verstoß: Hinweis und
  „Call for help“ auf der Zugkarte, keine Selbstbestätigung mehr (F11) - nur ein Admin hebt die Sperre auf (W12).
- Z55: Hilfe- und Prüfkarten werden bei undo/skip/verpasst als „überholt“ geschlossen, ihr Pausengrund entfällt.
"""
import asyncio
import json
import logging
import time
from typing import List, Optional, Tuple

import discord

from bot401 import db, logs
from bot401.cogs.setup import _role, admin_channel
from bot401.cogs.verify import is_admin
from bot401.texts import t, tu
from bot401.util import guarded

log = logging.getLogger(__name__)

CHECK_PREVIEW = 20           # s: Prüfung in der Vorschau (Ergebnis wird für „Confirm“ wiederverwendet)
CHECK_CONFIRM = 180          # s: Prüfung beim Bestätigen, danach Stufe 1: Annahme unter Vorbehalt [A, T5]
CHECK_BACKGROUND = 1800      # s: Hintergrundprüfung nach einer Annahme unter Vorbehalt [N, T5]
CHECK_FEASIBLE = 60          # s: Neuberechnung „alle noch voll?“ nach einem geöffneten Zug (2.7)
CHECK_SLOW_NOTICE = 8        # s: danach „Check is taking longer, please wait“
HELP_CARD_KINDS = ("help", "unknown_check")
# Ereignisse, an denen die Undo-Kette endet (2.7 [A]): 4.4-Tausch, Amend, Auflösung, Fusion, restore, skip
CHAIN_STOPS = ("slot:swap", "slot:amend", "slot:dissolved", "slot:merged", "slot:excluded", "slot:shift",
               "slot:unshift", "slot:skipped", "slot:picks")


def _d():
    from bot401.cogs import draft as _draft          # draft importiert dieses Modul
    return _draft


def upcoming_turns(draft: dict, slots: List[dict], rank: Optional[int], bands) -> List[Tuple[int, Optional[str]]]:
    """(Gebietszahl, Qoda-Rolle) der Züge nach diesem in der Reihenfolge des Bots. rank=None: alle offenen Züge
    einschließlich des laufenden (für die Neuberechnung 2.7)."""
    d = _d()
    rest = [dict(s, status="done" if s["rank"] == rank else ("waiting" if s["status"] == "active" else s["status"]))
            for s in slots]
    out = []
    while True:
        nxt = d.next_slot(draft, rest)
        if nxt is None:
            return out
        out.append((d.band_count(bands, d.pos(nxt)), d.qoda_role(draft, nxt["tag"])))
        nxt["status"] = "done"


def a_picks(slots: List[dict]) -> List[str]:
    return [tid for s in slots if s["qoda"] == "A" and s["status"] == "done" for tid in _d().picks_of(s)]


class HelpButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"b401:help:(?P<did>\d+):(?P<rank>\d+):(?P<rev>\d+):(?P<kind>[sd])"):
    """2.6 W11 / 2.7: „Call for help“ - s: auf der Ablehnung bzw. Fehlbestand-Warnung (trägt die Brett-Revision),
    d: auf der Zugkarte im Sackgassen-Fall."""

    def __init__(self, draft_id: int, rank: int, rev: int, kind: str, label: str = ""):
        super().__init__(discord.ui.Button(label=(label or t("draft_btn_help"))[:80], emoji="🆘",
                                           style=discord.ButtonStyle.danger,
                                           custom_id=f"b401:help:{draft_id}:{rank}:{rev}:{kind}"))
        self.draft_id, self.rank, self.rev, self.kind = draft_id, rank, rev, kind

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["did"]), int(match["rank"]), int(match["rev"]), match["kind"])

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").help_click(interaction, self.draft_id, self.rank, self.rev,
                                                                self.kind)


class HelpCardButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:card:help:(?P<act>full|fewer|undo|restart|repick):(?P<cid>\d+)"):
    """Admin-Karte nach „Call for help“ (2.6 V1/W11, 2.7 W12)."""

    def __init__(self, act: str, card_id: int, label: str = ""):
        style = {"full": discord.ButtonStyle.danger, "fewer": discord.ButtonStyle.primary,
                 "undo": discord.ButtonStyle.secondary, "restart": discord.ButtonStyle.danger,
                 "repick": discord.ButtonStyle.success}[act]
        super().__init__(discord.ui.Button(label=(label or act)[:80], style=style,
                                           custom_id=f"b401:card:help:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").help_card_click(interaction, self.card_id, self.act)


class CheckCardButton(discord.ui.DynamicItem[discord.ui.Button],
                      template=r"b401:card:check:(?P<act>fine|undo):(?P<cid>\d+)"):
    """Admin-Karte nach einer Annahme unter Vorbehalt (2.6 T5)."""

    def __init__(self, act: str, card_id: int):
        key, style = {"fine": ("draft_check_btn_fine", discord.ButtonStyle.success),
                      "undo": ("draft_check_btn_undo", discord.ButtonStyle.danger)}[act]
        super().__init__(discord.ui.Button(label=t(key)[:80], style=style,
                                           custom_id=f"b401:card:check:{act}:{card_id}"))
        self.act, self.card_id = act, card_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["cid"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("DraftCog").check_card_click(interaction, self.card_id, self.act)


class HelpMixin:
    """Teil von DraftCog (self.map, self.lock, self.search, self._admin, self.say, ... kommen von dort)."""

    # ---------- Prüfung ----------
    async def stage1(self, draft: dict) -> bool:
        """Regel 4.2 Stufe 1 (Proposal #2: „1*“) - dann lehnt 2.6 Fehlbestand ab, Stufe 2 warnt nur."""
        return int((await self.draft_values(draft)).get("min_tier", 2)) <= 1

    async def shortfall(self, draft: dict, slots: List[dict], rank: int, picks, limit: float = CHECK_PREVIEW
                        ) -> Optional[bool]:
        """2.6: True, wenn diese Wahl spätere Ränge um ihre volle Zahl bringt - aber nur, wenn es vorher eine Wahl der
        Allianz (1 bis volle Zahl, mit ihren Vorgaben) gab, bei der alle ihre volle Zahl behalten (Ausnahmetest;
        Nutzer 2026-12-24: gewarnt wird nur, wer es kippt). False = kein Fehlbestand durch diese Wahl. None = in der
        Zeitgrenze nicht entschieden."""
        d = _d()
        values = await self.draft_values(draft)
        later = upcoming_turns(draft, slots, rank, values.get("bands"))
        if not later:
            return False
        slot = next((s for s in slots if s["rank"] == rank), None)
        if slot is None:
            return False
        own, role = slot["count"], slot["qoda"] or d.qoda_role(draft, slot["tag"])
        taken, done_a, min_tier = d.taken_by(slots), a_picks(slots), int(values.get("min_tier", 2))
        key = (draft["id"], rank, frozenset(taken), tuple(later), own, role, min_tier)
        deadline = time.time() + limit
        async with self.search:
            before = self._fill_before.get(key)
            if before is None:
                before = await asyncio.to_thread(self.map.can_fill_ordered, [(own, role)] + later, taken, min_tier,
                                                 done_a, deadline, list(range(1, own + 1)))
                if before is not None:
                    self._fill_before = {key: before}        # nur den aktuellen Zug merken
            if before is False:
                return False
            after = await asyncio.to_thread(self.map.can_fill_ordered, later, set(taken) | set(picks), min_tier,
                                            list(picks) if role == "A" else done_a, deadline)
        if after is False:
            return True if before is True else None
        return None if after is None else False

    async def shortfall_with_notice(self, interaction: discord.Interaction, draft: dict, slots: List[dict], rank: int,
                                    picks, limit: float) -> Optional[bool]:
        """Wie shortfall; dauert es länger, sieht die Allianz „Check is taking longer, please wait“."""
        task = asyncio.ensure_future(self.shortfall(draft, slots, rank, picks, limit))
        done, _pending = await asyncio.wait({task}, timeout=CHECK_SLOW_NOTICE)
        if not done:
            try:
                await interaction.followup.send(tu(interaction, "draft_check_slow"), ephemeral=True)
            except discord.HTTPException:
                pass
        return await task

    async def fewer_count(self, draft: dict, slots: List[dict], slot: dict, kind: str) -> int:
        """„Fewer territories“: s (2.6) die größte Zahl ohne Fehlbestand (vom Bot berechnet, sonst 5.1.5 = größte
        mögliche Zahl ohne 4.2-Verstoß), d (2.7) die größte Zahl ohne 4.2-Verstoß. 0 = keine."""
        d = _d()
        values = await self.draft_values(draft)
        min_tier = int(values.get("min_tier", 2))
        taken = d.taken_by(slots)
        role = slot["qoda"] or d.qoda_role(draft, slot["tag"])
        strict_max = await asyncio.to_thread(self.map.max_possible, slot["count"], taken,
                                             reach=d.reach_of(slots, slot["rank"]), min_tier=min_tier, qoda=role,
                                             qoda_taken=a_picks(slots))
        if kind == "d":
            return strict_max
        later = upcoming_turns(draft, slots, slot["rank"], values.get("bands"))
        deadline = time.time() + CHECK_CONFIRM
        for k in range(min(slot["count"] - 1, strict_max), 0, -1):
            ok = await asyncio.to_thread(self.map.can_fill_ordered, [(slot["count"], role)] + later, taken, min_tier,
                                         a_picks(slots), deadline, [k])
            if ok:
                return k
        return strict_max

    # ---------- 2.7: Neuberechnung und Verursacher ----------
    async def record_feasible(self, draft_id: int):
        """Nach einem geöffneten Zug (und damit nach jeder Wahl, undo, amend, restore, Wegfall, Tausch ...): können alle
        offenen Züge noch ihre volle Zahl wählen? Ergebnis am letzten Ereignis (1/0/NULL)."""
        if self.map is None:
            return
        d = _d()
        try:
            seq = await db.last_event_seq(draft_id)
            draft = await db.get_draft(draft_id)
            if not draft or draft["status"] not in ("running", "paused"):
                return
            slots = await db.draft_slots(draft_id)
            values = await self.draft_values(draft)
            turns = upcoming_turns(draft, slots, None, values.get("bands"))
            result = await asyncio.to_thread(self.map.can_fill_ordered, turns, d.taken_by(slots),
                                             int(values.get("min_tier", 2)), a_picks(slots),
                                             time.time() + CHECK_FEASIBLE)
            await db.set_event_feasible(draft_id, seq, result)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - nur Hinweis-Grundlage, NULL = unbekannt
            log.exception("Neuberechnung (2.7) fehlgeschlagen")

    def _spawn(self, coro):
        """Hintergrund-Aufgabe mit Referenz (sonst kann der Garbage Collector sie beenden)."""
        bg = self.__dict__.setdefault("_bg", set())
        task = asyncio.ensure_future(coro)
        bg.add(task)
        task.add_done_callback(bg.discard)
        return task

    def spawn_feasible(self, draft_id: int):
        bg = self.__dict__.setdefault("_bg", set())     # Tests bauen die Cog teils ohne __init__
        task = asyncio.ensure_future(self.record_feasible(draft_id))
        bg.add(task)
        task.add_done_callback(bg.discard)

    async def find_cause(self, draft_id: int) -> Optional[dict]:
        """2.7: die Wahl, nach der nicht mehr alle ihre volle Zahl bekommen konnten (vorher 1, danach 0) - innerhalb
        der Undo-Kette (endet am letzten Ereignis, das keine Wahl ist). Nur Plätze, die jetzt noch gewählt haben."""
        events = await db.draft_events(draft_id)
        start = max((i for i, e in enumerate(events) if e["kind"] in CHAIN_STOPS), default=-1)
        chain = events[start + 1:]
        slots = {s["rank"]: s for s in await db.draft_slots(draft_id)}
        last_pick = {}
        for i, e in enumerate(chain):
            if e["kind"] == "slot:done":
                last_pick[e["slot"]] = i
        for i in sorted(last_pick.values(), reverse=True):
            e = chain[i]
            slot = slots.get(e["slot"])
            if slot is None or slot["status"] != "done":
                continue
            before = next((x["feasible"] for x in reversed(chain[:i]) if x["feasible"] is not None), None)
            after = None
            for x in chain[i + 1:]:
                if x["kind"] == "slot:done" and x is not e:
                    break
                if x["feasible"] is not None:
                    after = x["feasible"]
                    break
            if before == 1 and after == 0:
                return slot
        return None

    # ---------- Call for help ----------
    async def help_click(self, interaction: discord.Interaction, draft_id: int, rank: int, rev: int, kind: str):
        guild = interaction.guild
        d = _d()
        draft = await db.get_draft(draft_id)
        slot = next((s for s in await db.draft_slots(draft_id) if s["rank"] == rank), None) if draft else None
        if not draft or draft["status"] != "running" or not slot or slot["status"] != "active":
            await interaction.response.send_message(tu(interaction, d._inactive_key(draft, slot)), ephemeral=True)
            return
        if not await self.may_act(interaction.user, slot["tag"]):
            await interaction.response.send_message(tu(interaction, "draft_not_yours", tag=slot["tag"]), ephemeral=True)
            return
        cur_rev = draft["revision"]
        rejected = d._json_of(slot.get("rejected_json"), {})
        if kind == "s" and (cur_rev != rev or rejected.get("rev") != rev):
            await interaction.response.send_message(tu(interaction, "draft_help_outdated"), ephemeral=True)
            return
        if kind == "d" and not slot.get("deadend"):
            await interaction.response.send_message(tu(interaction, "draft_help_outdated"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        picks = rejected.get("picks") if rejected.get("rev") == cur_rev else []
        help_data = {"kind": kind, "picks": picks or [], "by": interaction.user.id, "rev": cur_rev, "at": time.time()}
        cause = await self.find_cause(draft_id)
        async with self.lock:
            fresh = await db.get_draft(draft_id)
            if fresh["status"] != "running" or fresh["revision"] != cur_rev:
                await interaction.followup.send(tu(interaction, "draft_help_outdated"), ephemeral=True)
                return
            await db.update_slot(draft_id, rank, help_json=json.dumps(help_data))
            if await db.pause_draft(draft_id, "help") is None:
                await interaction.followup.send(tu(interaction, "draft_recheck"), ephemeral=True)
                return
            cid = await db.open_card(guild.id, draft_id, "help", ref=str(rank), revision=cur_rev, data={
                "rank": rank, "tag": slot["tag"], "kind": kind, "stage1": await self.stage1(draft),
                "picks": help_data["picks"], "by": interaction.user.id, "count": slot["count"],
                "cause_rank": cause["rank"] if cause else None, "cause_tag": cause["tag"] if cause else None})
        await self.post_registered_card(guild, await db.get_card(cid))
        await self.say(guild, "draft_help_called", tag=slot["tag"])
        await self._admin(guild, t("draft_log_help_called", tag=slot["tag"], user=interaction.user.mention,
                                   kind=t(f"draft_help_kind_{kind}")))
        await interaction.followup.send(tu(interaction, "draft_help_sent"), ephemeral=True)

    async def _post_help_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        d = _d()
        data = card["data"] if isinstance(card["data"], dict) else d._json_of(card["data"], {})
        kind, tag, cause = data.get("kind"), data.get("tag", "?"), data.get("cause_tag")
        names = self.map.names(data.get("picks") or []) if self.map and data.get("picks") else "–"
        text = t(f"draft_help_card_{kind}", tag=tag, count=data.get("count", "?"), names=names)
        text += "\n\n" + (t("draft_help_card_cause", cause=cause) if cause else t("draft_help_card_nocause"))
        view = discord.ui.View(timeout=None)
        if kind == "d":
            view.add_item(HelpCardButton("full", card["id"], t("draft_help_btn_full_d")))
            view.add_item(HelpCardButton("fewer", card["id"], t("draft_help_btn_fewer_d")))
        else:
            if data.get("stage1") and data.get("picks"):
                view.add_item(HelpCardButton("full", card["id"], t("draft_help_btn_full_s")))
            view.add_item(HelpCardButton("fewer", card["id"], t("draft_help_btn_fewer")))
        view.add_item(HelpCardButton("repick", card["id"], t("draft_help_btn_repick", tag=tag)))   # R18-11 [N]
        if cause:
            view.add_item(HelpCardButton("undo", card["id"], t("draft_help_btn_undo", tag=cause)))
        elif kind == "d":
            view.add_item(HelpCardButton("restart", card["id"], t("draft_help_btn_restart")))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_help_card_t", tag=tag), logs.ORANGE, [], description=text),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def help_card_click(self, interaction: discord.Interaction, card_id: int, act: str):
        guild = interaction.guild
        d = _d()
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("running", "paused"))
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        data = d._json_of(card["data"], {})
        draft = await db.get_draft(card["draft_id"])
        slots = await db.draft_slots(draft["id"])
        slot = next((s for s in slots if s["rank"] == data.get("rank")), None)
        if slot is None or slot["status"] != "active":
            await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
            return
        help_data = d._json_of(slot.get("help_json"), {})
        same_board = draft["revision"] == card["revision"]
        count = 0
        if act == "fewer":
            count = await self.fewer_count(draft, slots, slot, data.get("kind", "s"))
            if not count:
                await interaction.response.send_message(t("draft_help_no_fewer"), ephemeral=True)
                return
        if act == "full" and data.get("kind") == "s" and not (same_board and help_data.get("picks")):
            await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
            return
        if act == "undo" and not data.get("cause_rank"):
            await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
            return
        if not await db.close_card(card_id, act):
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        user = interaction.user.mention
        full_again = act == "fewer" and count >= slot["count"]     # Review R17 N5: Sackgasse inzwischen überholt
        await self._admin(guild, t("draft_log_help_decided", user=user, tag=slot["tag"],
                                   act=t("draft_help_act_full_again" if full_again else f"draft_help_act_{act}",
                                         count=count, tag=data.get("cause_tag") or "?")))
        if act == "restart":
            await self.restart_by_admin(guild, draft)
            return
        if act == "undo":
            await self.undo_to(guild, draft["id"], data["cause_rank"], user)
            return
        if act == "full" and help_data.get("picks") and same_board:
            await self.accept_stored_pick(guild, draft["id"], slot, help_data)
            return
        if act == "repick":                                 # R18-11 [N]: Admins haben geholfen, die Allianz wählt neu
            await db.update_slot(draft["id"], slot["rank"], help_json=None, rejected_json=None)
            note = ("draft_turn_repick", {})
        elif act == "full":                                 # 2.7 W12 ohne passende Wahl: Sperre für diesen Zug auf
            await db.update_slot(draft["id"], slot["rank"], full_ok=1)
            note = ("draft_turn_full_ok", {})
        elif full_again:
            await db.update_slot(draft["id"], slot["rank"], deadend=0)
            note = ("draft_turn_full_again", {"count": slot["count"]})
        else:
            await db.update_slot(draft["id"], slot["rank"], count=count, deadend=0)
            note = ("draft_turn_fewer_set", {"count": count})
        result = await db.unpause_draft(draft["id"], ["help"])
        fresh_slots = await db.draft_slots(draft["id"])
        fresh = next(s for s in fresh_slots if s["rank"] == slot["rank"])
        await self._close_turn_message(guild, fresh)
        await self.post_turn(guild, await db.get_draft(draft["id"]), fresh, fresh_slots, note=note)
        if result and result.get("resumed"):
            await self.say(guild, "draft_help_resolved", tag=slot["tag"])

    async def accept_stored_pick(self, guild: discord.Guild, draft_id: int, slot: dict, help_data: dict):
        """„Full count …“: genau die mit der Hilfe-Anfrage gespeicherte Wahl bestätigen (W11(2), Y11); picked_by =
        Einreichende. Fehlbestand und (2.7) 4.2-Hinweis gelten als angenommen."""
        picks = list(help_data["picks"])
        async with self.lock:
            fresh = next((s for s in await db.draft_slots(draft_id) if s["rank"] == slot["rank"]), None)
            if fresh is None or fresh["status"] != "active" or set(picks) & _d().taken_by(await db.draft_slots(draft_id)):
                await self._admin(guild, t("draft_log_help_pick_gone", tag=slot["tag"]), ping=True)
                return
            bands = (await self.draft_values(await db.get_draft(draft_id)))["bands"]
            await db.update_slot(draft_id, slot["rank"], status="done", picks=json.dumps(picks), picked_at=time.time(),
                                 picked_by=help_data.get("by"), deadline=None, help_json=None,
                                 allowed=_d().band_count(bands, _d().pos(fresh)))
        await db.unpause_draft(draft_id, ["help"])
        user = f"<@{help_data['by']}>" if help_data.get("by") else "–"
        await self.after_pick(guild, draft_id, fresh, picks, user, (), True)

    async def undo_to(self, guild: discord.Guild, draft_id: int, cause_rank: int, user: str):
        """„Undo to [TAG]“: alle Wahlen bis einschließlich der verursachenden zurück; diese Allianz wählt neu (auch wenn
        ihre Wahl doppelt bestätigt war, R6)."""
        d = _d()
        async with self.lock:
            draft = await db.get_draft(draft_id)
            slots = await db.draft_slots(draft_id)
            cause = next((s for s in slots if s["rank"] == cause_rank), None)
            if cause is None or cause["status"] != "done":
                await self._admin(guild, t("draft_log_help_undo_gone"), ping=True)
                return
            bands = (await self.draft_values(draft))["bands"]
            back = [s for s in slots if s["status"] == "done" and (s["picked_at"] or 0) >= (cause["picked_at"] or 0)]
            active = next((s for s in slots if s["status"] == "active"), None)
            if active:
                await db.update_slot(draft_id, active["rank"], status="waiting", deadline=None, help_json=None,
                                     full_ok=0, deadend=0, count=d.band_count(bands, d.pos(active)))
            for s in back:
                await db.update_slot(draft_id, s["rank"], status="waiting", picks="[]", picked_at=None,
                                     picked_by=None, count=d.band_count(bands, d.pos(s)))
            for s in slots:
                if s["status"] == d.NO_T1:
                    await db.update_slot(draft_id, s["rank"], status="waiting", count=d.band_count(bands, d.pos(s)))
                if s.get("resume_left"):                    # R17-2: Restzeit nach einem Undo verworfen
                    await db.update_slot(draft_id, s["rank"], resume_left=None)
            closed_amends = await self._cancel_pending_amends(draft_id)
        if active:
            await self._close_turn_message(guild, active)
        await self._finish_cancelled_amends(guild, draft_id, closed_amends, "draft_amend_reason_undo")
        await self.outdate_turn_cards(guild, draft_id, "undo")
        await db.unpause_draft(draft_id, ["help"])
        await self.say(guild, "draft_undone_to", tags=", ".join(f"[{s['tag']}]" for s in back), tag=cause["tag"])
        await self.write_sheet(draft_id)
        await self.next_turn(guild, draft_id)

    # ---------- Z55: überholte Karten ----------
    async def outdate_turn_cards(self, guild: discord.Guild, draft_id: int, why: str):
        """Hilfe- und Prüfkarten mit Zugbezug bei undo/skip/verpasst als „überholt“ schließen (Knöpfe weg), ihr
        Pausengrund entfällt, Admin-Log (die Revision steigt durch das auslösende Ereignis)."""
        closed = []
        for kind in HELP_CARD_KINDS:
            for card in await db.open_cards(guild.id, draft_id, kind):
                if await db.close_card(card["id"], f"outdated:{why}"):
                    closed.append(card)
                    await self._strip_card(guild, card)
        if not closed:
            return
        result = await db.unpause_draft(draft_id, list(HELP_CARD_KINDS))
        await self._admin(guild, t("draft_log_cards_outdated", n=len(closed), why=why))
        if result and result.get("resumed"):
            await self.say(guild, "draft_help_resolved_outdated")

    # ---------- Annahme unter Vorbehalt (2.6 T5, nur Stufe 1) ----------
    async def reserve_pick(self, guild: discord.Guild, draft_id: int, slot: dict, picks: List[str], user_id: int,
                           left: Optional[float]):
        """Wahl ist gespeichert; Draft pausiert (unknown_check), Admin-Karte, Hintergrundprüfung bis 30 Minuten."""
        await db.pause_draft(draft_id, "unknown_check")
        cid = await db.open_card(guild.id, draft_id, "unknown_check", ref=str(slot["rank"]), data={
            "rank": slot["rank"], "tag": slot["tag"], "picks": list(picks), "by": user_id, "left": left,
            "state": "checking", "started": time.time()})
        await self.post_registered_card(guild, await db.get_card(cid))
        await self._admin(guild, t("draft_log_check_reserved", tag=slot["tag"]), ping=True)
        self.start_background_check(guild, cid, CHECK_BACKGROUND)

    def start_background_check(self, guild: discord.Guild, card_id: int, limit: float):
        self.__dict__.setdefault("_bg_checks", {})
        if card_id in self._bg_checks:
            return
        task = asyncio.ensure_future(self._background_check(guild, card_id, limit))
        self._bg_checks[card_id] = task
        task.add_done_callback(lambda _t: self._bg_checks.pop(card_id, None))

    async def _background_check(self, guild: discord.Guild, card_id: int, limit: float):
        d = _d()
        card = await db.get_card(card_id)
        if card is None or card["status"] != "open":
            return
        data = d._json_of(card["data"], {})
        draft = await db.get_draft(card["draft_id"])
        slots = await db.draft_slots(card["draft_id"])
        picks = list(data.get("picks") or [])
        slot = next((s for s in slots if s["rank"] == data.get("rank")), None)
        result: Optional[bool] = None
        if draft is not None and slot is not None and slot["status"] == "done" and set(d.picks_of(slot)) == set(picks):
            # Review R17 M6: wie beim Bestätigen mit Ausnahmetest - Zustand vor der Wahl, dann shortfall
            before = [dict(s, status="active", picks="[]") if s["rank"] == slot["rank"] else s for s in slots]
            try:
                short = await self.shortfall(draft, before, slot["rank"], picks, max(0.0, limit))
                result = None if short is None else not short
            except Exception:  # noqa: BLE001
                log.exception("Hintergrundprüfung (2.6) fehlgeschlagen")
        await self.finish_background_check(guild, card_id, result)

    async def finish_background_check(self, guild: discord.Guild, card_id: int, result: Optional[bool]):
        d = _d()
        card = await db.get_card(card_id)
        if card is None or card["status"] != "open":
            return
        data = d._json_of(card["data"], {})
        state = {True: "fine", False: "short", None: "unclear"}[result]
        data["state"] = state
        await db.update_card(card_id, data=json.dumps(data))
        if state == "fine":
            if await db.close_card(card_id, "check:fine"):
                await self._edit_check_card(guild, card, data, buttons=False)
                await self._admin(guild, t("draft_log_check_fine", tag=data.get("tag")))
                result = await db.unpause_draft(card["draft_id"], ["unknown_check"])
                if result and result.get("resumed"):
                    await self.say(guild, "draft_check_resumed")
                    await self.next_turn(guild, card["draft_id"])
            return
        await self._edit_check_card(guild, card, data, buttons=True)
        await self._admin(guild, t(f"draft_log_check_{state}", tag=data.get("tag")), ping=True)

    async def _edit_check_card(self, guild: discord.Guild, card: dict, data: dict, buttons: bool):
        channel = guild.get_channel(card["channel_id"]) if card.get("channel_id") else None
        if channel is None or not card.get("message_id"):
            return
        view = None
        if buttons:
            view = discord.ui.View(timeout=None)
            view.add_item(CheckCardButton("fine", card["id"]))
            view.add_item(CheckCardButton("undo", card["id"]))
        try:
            await channel.get_partial_message(card["message_id"]).edit(
                embed=logs.embed(t("draft_check_card_t", tag=data.get("tag", "?")), logs.ORANGE, [],
                                 description=self._check_card_text(data)), view=view)
        except discord.HTTPException:
            pass

    def _check_card_text(self, data: dict) -> str:
        names = self.map.names(data.get("picks") or []) if self.map and data.get("picks") else "–"
        return t("draft_check_card", tag=data.get("tag", "?"), names=names) + "\n\n" + \
            t(f"draft_check_state_{data.get('state', 'checking')}")

    async def _post_check_card(self, guild: discord.Guild, card: dict) -> Optional[discord.Message]:
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is None:
            return None
        data = card["data"] if isinstance(card["data"], dict) else _d()._json_of(card["data"], {})
        view = discord.ui.View(timeout=None)
        view.add_item(CheckCardButton("fine", card["id"]))
        view.add_item(CheckCardButton("undo", card["id"]))
        role = _role(guild, await db.get_config(guild.id), "admin")
        return await channel.send(content=role.mention if role else None,
                                  embed=logs.embed(t("draft_check_card_t", tag=data.get("tag", "?")), logs.ORANGE, [],
                                                   description=self._check_card_text(data)),
                                  view=view, allowed_mentions=discord.AllowedMentions(roles=True))

    async def check_card_click(self, interaction: discord.Interaction, card_id: int, act: str):
        guild = interaction.guild
        d = _d()
        if not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        card = await db.get_card(card_id)
        reason = await self.card_still_valid(card_id, card and card["draft_id"], statuses=("running", "paused"))
        if reason:
            await interaction.response.send_message(t(reason), ephemeral=True)
            return
        data = d._json_of(card["data"], {})
        draft_id = card["draft_id"]
        slot = next((s for s in await db.draft_slots(draft_id) if s["rank"] == data.get("rank")), None)
        if act == "undo" and (slot is None or slot["status"] != "done"):
            await interaction.response.send_message(t("card_state_changed"), ephemeral=True)
            return
        if not await db.close_card(card_id, f"check:{act}"):
            await interaction.response.send_message(t("card_closed"), ephemeral=True)
            return
        await interaction.response.edit_message(view=None)
        task = self.__dict__.setdefault("_bg_checks", {}).pop(card_id, None)
        if task is not None:
            task.cancel()                       # der Thread läuft bis zu seiner Zeitgrenze weiter, das Ergebnis entfällt
        await self._admin(guild, t(f"draft_log_check_{act}_by", user=interaction.user.mention, tag=data.get("tag")))
        if act == "fine":
            result = await db.unpause_draft(draft_id, ["unknown_check"])
            if result and result.get("resumed"):
                await self.say(guild, "draft_check_resumed")
                await self.next_turn(guild, draft_id)
            return
        async with self.lock:                   # „Undo pick“: Allianz wählt neu, ihre Restfrist läuft weiter
            await db.update_slot(draft_id, slot["rank"], status="active", picks="[]", picked_at=None, picked_by=None,
                                 deadline=time.time() + (data.get("left") or 0))
            await db.update_draft(draft_id, paused_left=data.get("left") or 0)
        result = await db.unpause_draft(draft_id, ["unknown_check"])
        slots = await db.draft_slots(draft_id)
        fresh = next(s for s in slots if s["rank"] == slot["rank"])
        await self.say(guild, "draft_check_undone", tag=slot["tag"])
        await self.post_turn(guild, await db.get_draft(draft_id), fresh, slots, note=("draft_turn_check_undone", {}))
        await self.write_sheet(draft_id)
        if result is not None and not result.get("resumed"):
            await self._admin(guild, t("draft_log_check_still_paused", reasons=", ".join(result.get("left") or [])))

    async def recover_background_checks(self, guild: discord.Guild):
        """Nach einem Bot-Neustart: offene Prüfkarten im Zustand „checking“ mit der Restzeit weiterrechnen."""
        for card in await db.open_cards(guild.id, None, "unknown_check"):
            data = _d()._json_of(card["data"], {})
            if data.get("state") != "checking" or card["id"] in self.__dict__.setdefault("_bg_checks", {}):
                continue
            left = CHECK_BACKGROUND - (time.time() - float(data.get("started") or 0))
            if left <= 0:
                await self.finish_background_check(guild, card["id"], None)
            else:
                self.start_background_check(guild, card["id"], left)

