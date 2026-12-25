"""
401-Bot - Senat- und Admiral-Abstimmungen (Paket 9a, Design Abschnitt 4c).

Ablauf je Art (senate / admiral), jeweils mit eigenem Vorschlags- und Abstimmungskanal, gemeinsames Archiv-Forum:
1. Vorschlag (öffentlich): Button "📝 New proposal" -> Thema (RoE / Territory / Other) -> Formular (jede Sprache)
   -> KI-Vorschau nur für den Urheber (englische Fassung, Abgleich mit den Regeln, bot401/proposals.py) -> Karte mit 👍 I support this / 👎 Against (Namen
   sichtbar). Der Urheber bearbeitet (Zähler auf 0) oder zieht zurück. Nach der festen Diskussionszeit startet der
   Bot die Abstimmung, wenn die Unterstützung reicht (Werte im Blatt Config) - der Urheber kann sie nicht früher
   starten (Nutzer 2026-12-12).
2. Abstimmung (geheim, startet automatisch, sobald keine Regel blockiert): ein Button je Option, Stimme änderbar bis
   zum Ende, sichtbar nur die Beteiligung. Dauer genau 3 Tage, Erinnerung 24 h vorher.
3. Ergebnis nach #voting 1.5, bei Gleichstand (mehr als 2 Optionen) einmal automatische Stichwahl; Archiv-Beitrag,
   Zeile im Blatt Votes, Notizen in den Diskussionskanälen (je Sprache), Zuordnung Person -> Wahl wird gelöscht.

Stimmberechtigt: Senat - Senatoren (Rollenvergabe Senate, mit der Allianz verknüpft) berechtigter Allianzen, höchstens
2 je Allianz; Admirale - nur der Admiral laut Sheet (die Stimme gehört der Allianz, ein neuer Admiral sieht und ändert
sie). Vice Admirals stimmen nicht ab. Berechtigt sind Allianzen mit genug verifizierten Mitgliedern (Blatt Config) und
bestätigter RoE, festgelegt beim Start; Sitzwechsel während der Abstimmung verfolgt der Bot (Stimme fällt weg).
"""
import asyncio
import datetime as dt
import functools
import json
import logging
import time
from typing import Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot401 import access, ai, db, logs, sheets, stfc, votes as vt
from bot401 import proposals as pr
from bot401 import settings as st
from bot401.cogs.setup import _channel, _role, admin_channel
from bot401.cogs.verify import is_admin
from bot401.panels import HANDLERS
from bot401.stfc import HOME_SERVER
from bot401.texts import T, lang_of, t, tl, tu
from bot401.util import fit_embed, fit_lines, guarded, loop_safe, plain, trim_list

log = logging.getLogger("bot401.votes")
NONE = discord.AllowedMentions.none()
CHANNELS = {"senate": ("senate_proposals", "senate_voting"), "admiral": ("admiral_proposals", "admiral_voting")}
SEAT_ROLE = {"senate": "senate", "admiral": "admiral"}
KIND_LABEL = dict(st.VOTE_KINDS, admin="Admin")
ADMIN_MAX_DAYS = 14
SEAT_CHECK = 600                # Sitzwechsel alle 10 Minuten prüfen (und bei jeder Auswertung)
KEY_NOTICE_GAP = 6 * 3600       # Hinweis "Schlüssel fehlt" höchstens alle 6 Stunden
ERROR_NOTICE_GAP = 3600         # Hinweis "Schritt gescheitert" je Vorschlag/Abstimmung höchstens stündlich
SIZES_EVERY = 6 * 3600          # Mitgliederzahlen der Allianzen (stfc.pro) für die Berechtigung
SIZES_RETRY = 30 * 60           # nach einem Fehlschlag
SIZES_NOTICE_GAP = 24 * 3600
SUPPORT_RETRY_MAX = 3           # verdächtiger Unterstützer-Check (leer / >50 % weg): so oft neu versuchen, dann Fallback
CHUNK = 1900
OPEN_PROPOSAL = ("discussion", "queued", "voting")
PER_PERSON = ("senate", "role", "everyone")                 # eine Stimme je Person (Admirale: je Allianz)
NO_ALLIANCES = ("role", "everyone")
SWEEP_EVERY = 600               # Paket 7: Aufräumliste alter Karten alle 10 Minuten abarbeiten                         # Wählergruppe ohne Allianz-Berechtigung

PROPOSAL_BUTTONS = {
    "yes": ("vote_b_second", "👍", discord.ButtonStyle.success),
    "no": ("vote_b_against", "👎", discord.ButtonStyle.danger),
    "edit": ("vote_b_edit", "✏️", discord.ButtonStyle.secondary),
    "withdraw": ("vote_b_withdraw", "↩️", discord.ButtonStyle.secondary),
}


async def _delete_quietly(channel, message_id: Optional[int]):
    if message_id:
        pm = channel.get_partial_message(message_id)
        try:
            await pm.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException:
            try:
                await pm.edit(view=None)
            except discord.HTTPException:
                pass


def _ts(value: float, style: str = "f") -> str:
    return f"<t:{int(value)}:{style}>"


def _date(value: float) -> str:
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).strftime("%Y/%m/%d")


def chunks(lines: List[str], size: int = CHUNK) -> List[str]:
    """Zeilen zu Nachrichten unter der Discord-Grenze bündeln (überlange Zeilen werden geteilt)."""
    out, cur = [], ""
    for line in lines:
        while len(line) > size:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


# ----------------- Buttons (überleben Neustarts) -----------------
class ProposalButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"b401:vp:(?P<act>yes|no|request|edit|withdraw):(?P<id>\d+)"):
    def __init__(self, act: str, pid: int, count: Optional[int] = None):
        label, emoji, style = PROPOSAL_BUTTONS[act]
        text = t(label) + (f" ({count})" if count is not None else "")
        super().__init__(discord.ui.Button(label=text, emoji=emoji, style=style, custom_id=f"b401:vp:{act}:{pid}"))
        self.act, self.pid = act, pid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["act"], int(match["id"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("VotesCog").on_proposal_button(interaction, self.act, self.pid)


class BallotButton(discord.ui.DynamicItem[discord.ui.Button], template=r"b401:vv:(?P<vote>\d+):(?P<opt>\d|m)"):
    def __init__(self, vote_id: int, opt: str, label: str = "?"):
        style = discord.ButtonStyle.secondary if opt == "m" else discord.ButtonStyle.primary
        super().__init__(discord.ui.Button(label=label[:80], style=style, emoji="🔍" if opt == "m" else None,
                                           custom_id=f"b401:vv:{vote_id}:{opt}"))
        self.vote_id, self.opt = vote_id, opt

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["vote"]), match["opt"])

    @guarded
    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("VotesCog").on_ballot(interaction, self.vote_id, self.opt)


TOPIC_EMOJI = {"roe": "📜", "territory": "🚩", "other": "💬"}


class TopicPick(discord.ui.View):
    """Erster Schritt bei "New proposal": Worum geht es? (RoE / Territory / Other)."""

    def __init__(self, cog: "VotesCog", user_id: int, kind: str, tag: str, lang: str = "en"):
        super().__init__(timeout=600)
        self.user_id = user_id
        for topic in pr.TOPICS:
            button = discord.ui.Button(label=pr.topic_name(topic), emoji=TOPIC_EMOJI[topic],
                                       style=discord.ButtonStyle.primary)

            async def pick(interaction: discord.Interaction, topic=topic):
                await interaction.response.send_modal(ProposalModal(cog, kind, tag, topic=topic, lang=lang))
            button.callback = pick
            self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id


class ProposalModal(discord.ui.Modal):
    """Neuer Vorschlag (topic), Karte bearbeiten (proposal) oder Vorschau bearbeiten (draft_view)."""

    def __init__(self, cog: "VotesCog", kind: str, tag: str, proposal: Optional[dict] = None,
                 topic: Optional[str] = None, draft_view: Optional["ProposalDraftView"] = None, lang: str = "en"):
        edit = proposal is not None or draft_view is not None
        lang = draft_view.draft.lang if draft_view is not None else lang
        super().__init__(title=tl(lang, "vote_modal_edit" if edit else f"vote_modal_{kind}")[:45], timeout=1800)
        self.cog, self.kind, self.tag, self.topic, self.view_ = cog, kind, tag, topic, draft_view
        self.pid = proposal["id"] if proposal else None
        if draft_view is not None:
            d = draft_view.draft
            title, text, options = d.title, d.text, d.options
        elif proposal is not None:
            title, text, options = proposal["title"], proposal["text"], json.loads(proposal["options"])
        else:
            title, text, options = None, None, []
        self.name = discord.ui.TextInput(max_length=100, default=title)
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=3000, default=text)
        self.options = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=450,
                                            placeholder=tl(lang, "vote_f_options_hint"),
                                            default="\n".join(options) if options and not vt.is_yes_no(options)
                                            else None)
        self.add_item(discord.ui.Label(text=tl(lang, "vote_f_title"), component=self.name))
        self.add_item(discord.ui.Label(text=tl(lang, "vote_f_text"), component=self.text,
                                       description=tl(lang, "vote_f_text_hint_ai" if ai.key()
                                                      else "vote_f_text_hint")))
        self.add_item(discord.ui.Label(text=tl(lang, "vote_f_options"), description=tl(lang, "vote_f_options_desc"),
                                       component=self.options))

    async def on_submit(self, interaction: discord.Interaction):
        title, text = " ".join(self.name.value.split()), self.text.value.strip()
        if self.view_ is not None:
            await self.view_.edited(interaction, title, text, self.options.value or "")
            return
        await self.cog.save_proposal(interaction, self.kind, self.tag, self.pid, title, text,
                                     self.options.value or "", self.topic)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Vorschlag nicht gespeichert", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tl(lang_of(interaction.locale), "error"), ephemeral=True)


class ProposalDraft:
    """Vorschlag bis "Propose"/"Save" (nur im Speicher): Original des Urhebers, aktuelle Fassung, KI-Prüfung."""

    def __init__(self, kind: str, tag: str, topic: str, pid: Optional[int], title: str, text: str,
                 options: List[str], lang: str = "en"):
        self.kind, self.tag, self.topic, self.pid, self.lang = kind, tag, topic, pid, lang
        self.original = {"title": title, "text": text, "options": options}
        self.title, self.text, self.options = title, text, options
        self.ai_wording = False
        self.rule_change, self.ruleset, self.sections, self.notes = False, "", [], []
        self.notes_local: List[str] = []     # Hinweise in der Sprache des Urhebers (nur Vorschau; Karte englisch)
        self.ai_error: Optional[str] = None
        self.can_switch = False         # Wechsel nach "Rule change" möglich (Abstimmungsart darf den Regelsatz ändern)

    @property
    def is_original(self) -> bool:
        return (self.title, self.text, self.options) == (self.original["title"], self.original["text"],
                                                         self.original["options"])

    def review(self) -> dict:
        """Gespeichert am Vorschlag (Spalte review, JSON)."""
        return {"topic": self.topic, "ai": self.ai_wording, "original": self.original,
                "rule_change": self.rule_change, "ruleset": self.ruleset, "sections": self.sections,
                "notes": self.notes}


class ProposalDraftView(discord.ui.View):
    def __init__(self, cog: "VotesCog", user_id: int, draft: ProposalDraft):
        super().__init__(timeout=1800)
        self.cog, self.user_id, self.draft = cog, user_id, draft
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    def tx(self, key: str, **kw) -> str:
        """Text in der Sprache des Urhebers (Discord-Sprache beim Öffnen)."""
        return tl(self.draft.lang, key, **kw)

    def build(self):
        self.clear_items()
        d = self.draft
        buttons = [("propose" if d.pid is None else "save", "✅", discord.ButtonStyle.success, False, "on_propose"),
                   ("edit", "✏️", discord.ButtonStyle.primary, False, "on_edit"),
                   ("ai", "✨", discord.ButtonStyle.secondary, not ai.key(), "on_ai"),
                   ("original", "↩️", discord.ButtonStyle.secondary, d.is_original, "on_original"),
                   ("cancel", "✖️", discord.ButtonStyle.secondary, False, "on_cancel")]
        if d.can_switch and d.pid is None:
            buttons.append(("rule", "📜", discord.ButtonStyle.primary, False, "on_rule"))
        for name, emoji, style, disabled, handler in buttons:
            button = discord.ui.Button(label=self.tx(f"prop_b_{name}"), emoji=emoji, style=style,
                                       disabled=disabled, row=0 if name != "rule" else 1)
            button.callback = getattr(self, handler)
            self.add_item(button)

    def embed(self) -> discord.Embed:
        d = self.draft
        e = discord.Embed(title=self.tx("prop_preview_title", title=plain(d.title))[:256],
                          color=discord.Color.gold(), description=plain(d.text)[:3500])
        e.add_field(name=self.tx("vote_f_options"), value="\n".join(f"• {plain(o)}" for o in d.options),
                    inline=True)
        e.add_field(name=self.tx("prop_f_topic"), value=f"{TOPIC_EMOJI[d.topic]} {pr.topic_name(d.topic)}",
                    inline=True)
        if d.ai_error:
            key = f"prop_ai_{d.ai_error}"
            e.add_field(name="ℹ️", value=self.tx(key if key in T else "prop_ai_unavailable"), inline=False)
        if d.rule_change:
            key = "prop_rule_switch" if d.can_switch and d.pid is None else (
                "prop_rule_edit" if d.pid is not None else "prop_rule_other_kind")
            e.add_field(name=self.tx("prop_f_rule"), inline=False,
                        value=self.tx(key, rules=pr.rule_hint(d.review())) + "\n" + self.tx("prop_rule_note"))
        notes = d.notes_local if len(d.notes_local) == len(d.notes) else d.notes
        if notes:
            e.add_field(name=self.tx("vote_card_ai_notes"), value="\n".join(f"• {plain(n)}" for n in notes)[:1024],
                        inline=False)
        if not d.is_original:
            o = d.original
            original = f"**{plain(o['title'])}**\n{plain(o['text'])}"
            if not vt.is_yes_no(o["options"]):
                original += "\n" + " · ".join(plain(x) for x in o["options"])
            e.add_field(name=self.tx("prop_f_original"), value=original[:1000], inline=False)
        e.set_footer(text=self.tx("prop_preview_footer_ai" if d.ai_wording else "prop_preview_footer_author"))
        return fit_embed(e, prose_names={self.tx("vote_card_ai_notes"), self.tx("prop_f_original")},
                         protect_names={self.tx("vote_f_options"), self.tx("prop_f_topic"), self.tx("prop_f_rule")})

    async def refresh(self, interaction: discord.Interaction, deferred: bool = False):
        self.build()
        if deferred:
            await interaction.edit_original_response(embed=self.embed(), view=self)
        else:
            await interaction.response.edit_message(embed=self.embed(), view=self)

    async def on_propose(self, interaction: discord.Interaction):
        await interaction.response.defer()
        if await self.cog.submit_draft(interaction, self.draft):
            self.stop()

    async def on_edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ProposalModal(self.cog, self.draft.kind, self.draft.tag,
                                                            draft_view=self))

    async def edited(self, interaction: discord.Interaction, title: str, text: str, options_raw: str):
        """Eigene Fassung des Urhebers: gilt so, die KI prüft nur noch (Hinweise)."""
        try:
            options = vt.parse_options(options_raw)
        except ValueError as exc:
            await interaction.response.send_message(self.tx(f"vote_options_{exc}"), ephemeral=True)
            return
        if not title or not text:
            await interaction.response.send_message(self.tx("vote_empty"), ephemeral=True)
            return
        await interaction.response.defer()
        d = self.draft
        if (title, text, options) != (d.title, d.text, d.options):
            d.title, d.text, d.options, d.ai_wording = title, text, options, False
            await self.cog.review(interaction.guild, d, check_only=True)
        await self.refresh(interaction, deferred=True)

    async def on_ai(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.review(interaction.guild, self.draft)
        await self.refresh(interaction, deferred=True)

    async def on_original(self, interaction: discord.Interaction):
        d = self.draft
        d.title, d.text, d.options = d.original["title"], d.original["text"], list(d.original["options"])
        d.ai_wording = False
        await self.refresh(interaction)

    async def on_cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content=self.tx("prop_cancelled"), embed=None, view=None)

    async def on_rule(self, interaction: discord.Interaction):
        rc = self.cog.bot.get_cog("RuleChangeCog")
        d = self.draft
        if rc is None or not d.ruleset:
            await interaction.response.send_message(self.tx("error"), ephemeral=True)
            return
        self.stop()
        await interaction.response.edit_message(content=self.tx("prop_switched"), embed=None, view=None)
        description = f"{d.title}\n\n{d.text}"[:1500]
        await rc.send_draft(interaction, d.kind, d.tag, d.ruleset, description, d.lang)


# ----------------- Admin-Abstimmung: Menü -----------------
DURATIONS = [3600, 6 * 3600, 12 * 3600, 86400, 2 * 86400, 3 * 86400, 5 * 86400, 7 * 86400, 10 * 86400,
             14 * 86400]
DEFAULT_DURATION = 3 * 86400


def duration_text(seconds: int) -> str:
    seconds = int(seconds)
    return t("vote_hours", n=seconds // 3600) if seconds < 86400 else t("vote_days", n=seconds // 86400)


class QueueView(discord.ui.View):
    """Warteschleife (Paket 9, nur für den Admin sichtbar): Vorschlag wählen -> „Start now“ mit Rückfrage."""

    def __init__(self, cog: "VotesCog", user_id: int, proposals: List[dict]):
        super().__init__(timeout=900)
        self.cog, self.user_id = cog, user_id
        if proposals:
            select = discord.ui.Select(placeholder=t("vote_queue_pick"), options=[
                discord.SelectOption(label=f"{vt.prop_ref(p['id'])} · {KIND_LABEL.get(p['kind'], p['kind'])}"[:100],
                                     description=plain(p["title"])[:100], value=str(p["id"])) for p in proposals[:25]])
            select.callback = self.pick
            self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def pick(self, interaction: discord.Interaction):
        await self.cog.queue_start_prompt(interaction, int(interaction.data["values"][0]))


class QueueConfirm(discord.ui.View):
    """Rückfrage vor „Start now“ (bei der RoE-Sperre die zweite, nach der Begründung)."""

    def __init__(self, cog: "VotesCog", user_id: int, pid: int, reason: Optional[str] = None):
        super().__init__(timeout=600)
        self.cog, self.user_id, self.pid, self.reason = cog, user_id, pid, reason

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Start now", style=discord.ButtonStyle.danger, emoji="▶️")
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await self.cog.start_queued_now(interaction, self.pid, self.reason)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=t("vote_queue_cancelled"), embed=None, view=None)


class RoeOverrideModal(discord.ui.Modal):
    """Pflichtbegründung, bevor eine RoE-Abstimmung die 30-Tage-Sperre überspringt."""

    def __init__(self, cog: "VotesCog", pid: int):
        super().__init__(title=t("vote_queue_roe_modal")[:45], timeout=900)
        self.cog, self.pid = cog, pid
        self.reason = discord.ui.TextInput(style=discord.TextStyle.paragraph, min_length=10, max_length=500,
                                           placeholder=t("vote_queue_roe_hint")[:100])
        self.add_item(discord.ui.Label(text=t("vote_queue_roe_reason"), component=self.reason))

    async def on_submit(self, interaction: discord.Interaction):
        reason = self.reason.value.strip()
        await interaction.response.send_message(t("vote_queue_roe_really", ref=vt.prop_ref(self.pid)),
                                                view=QueueConfirm(self.cog, interaction.user.id, self.pid, reason),
                                                ephemeral=True)


class AdminVoteMenu(discord.ui.View):
    """Kurzlebiges Menü (nur für den Admin sichtbar): Variante, Wähler, Rolle, Kanal; dann das Formular."""

    def __init__(self, cog: "VotesCog", user_id: int):
        super().__init__(timeout=900)
        self.cog, self.user_id = cog, user_id
        self.mode, self.voters, self.role, self.channel = "secret", "senate", None, None
        self.build()

    def build(self):
        self.clear_items()
        mode = discord.ui.Select(placeholder=t("vote_menu_mode"), row=0, options=[
            discord.SelectOption(label=t("vote_mode_secret"), value="secret", emoji="🔒",
                                 description=t("vote_mode_secret_desc")[:100], default=self.mode == "secret"),
            discord.SelectOption(label=t("vote_mode_open"), value="open", emoji="🔓",
                                 description=t("vote_mode_open_desc")[:100], default=self.mode == "open")])
        mode.callback = self.on_mode
        voters = discord.ui.Select(placeholder=t("vote_menu_voters"), row=1, options=[
            discord.SelectOption(label=t(f"vote_voters_{k}"), value=k, emoji=e,
                                 description=t(f"vote_voters_{k}_desc")[:100], default=self.voters == k)
            for k, e in (("senate", "🏛️"), ("admiral", "⚓"), ("role", "👥"), ("everyone", "🌐"))])
        voters.callback = self.on_voters
        role = discord.ui.RoleSelect(placeholder=t("vote_menu_role"), row=2, disabled=self.voters != "role",
                                     default_values=[discord.Object(self.role)] if self.role else [])
        role.callback = self.on_role
        channel = discord.ui.ChannelSelect(placeholder=t("vote_menu_channel"), row=3,
                                           channel_types=[discord.ChannelType.text],
                                           default_values=[discord.Object(self.channel)] if self.channel else [])
        channel.callback = self.on_channel
        go = discord.ui.Button(label=t("vote_menu_next"), emoji="📝", style=discord.ButtonStyle.success, row=4)
        go.callback = self.on_next
        stop = discord.ui.Button(label=t("vote_menu_cancel"), style=discord.ButtonStyle.secondary, row=4)
        stop.callback = self.on_cancel
        for item in (mode, voters, role, channel, go, stop):
            self.add_item(item)

    def embed(self, problem: str = "") -> discord.Embed:
        e = discord.Embed(title=t("vote_menu_title"), description=t("vote_menu_text"), color=discord.Color.gold())
        e.add_field(name=t("vote_menu_mode"), value=t(f"vote_mode_{self.mode}"), inline=True)
        who = t(f"vote_voters_{self.voters}") + (f": <@&{self.role}>" if self.voters == "role" and self.role else "")
        e.add_field(name=t("vote_menu_voters"), value=who, inline=True)
        e.add_field(name=t("vote_menu_channel"), value=f"<#{self.channel}>" if self.channel else "–", inline=True)
        if problem:
            e.add_field(name="⚠️", value=problem, inline=False)
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    async def _show(self, interaction: discord.Interaction, problem: str = ""):
        self.build()
        await interaction.response.edit_message(embed=self.embed(problem), view=self)

    @guarded
    async def on_mode(self, interaction: discord.Interaction):
        self.mode = interaction.data["values"][0]
        await self._show(interaction)

    @guarded
    async def on_voters(self, interaction: discord.Interaction):
        self.voters = interaction.data["values"][0]
        await self._show(interaction)

    @guarded
    async def on_role(self, interaction: discord.Interaction):
        self.role = int(interaction.data["values"][0])
        await self._show(interaction)

    @guarded
    async def on_channel(self, interaction: discord.Interaction):
        self.channel = int(interaction.data["values"][0])
        await self._show(interaction)

    @guarded
    async def on_cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content=t("vote_menu_closed"), embed=None, view=None)

    @guarded
    async def on_next(self, interaction: discord.Interaction):
        problem = await self.cog.admin_vote_problem(interaction.guild, self.settings())
        if problem:
            await self._show(interaction, problem)
            return
        await interaction.response.send_modal(AdminVoteModal(self.cog, self))

    def settings(self) -> dict:
        return {"mode": self.mode, "voters": self.voters, "role": self.role if self.voters == "role" else None,
                "channel": self.channel}


class AdminVoteModal(discord.ui.Modal):
    def __init__(self, cog: "VotesCog", menu: AdminVoteMenu):
        super().__init__(title=t("vote_modal_admin")[:45], timeout=1800)
        self.cog, self.menu = cog, menu
        self.name = discord.ui.TextInput(max_length=100)
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=3000)
        self.options = discord.ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=450,
                                            placeholder=t("vote_f_options_hint"))
        self.duration = discord.ui.Select(options=[
            discord.SelectOption(label=duration_text(d), value=str(d), default=d == DEFAULT_DURATION)
            for d in DURATIONS])
        self.quorum = discord.ui.Checkbox(default=False)
        self.add_item(discord.ui.Label(text=t("vote_f_title"), component=self.name))
        self.add_item(discord.ui.Label(text=t("vote_f_text"), component=self.text))
        self.add_item(discord.ui.Label(text=t("vote_f_options"), description=t("vote_f_options_desc"),
                                       component=self.options))
        self.add_item(discord.ui.Label(text=t("vote_f_duration"), description=t("vote_f_duration_desc"),
                                       component=self.duration))
        self.add_item(discord.ui.Label(text=t("vote_f_quorum"), description=t("vote_f_quorum_desc"),
                                       component=self.quorum))

    async def on_submit(self, interaction: discord.Interaction):
        duration = int(self.duration.values[0]) if self.duration.values else DEFAULT_DURATION
        settings = self.menu.settings() | {"duration": duration, "quorum": bool(self.quorum.value)}
        await self.cog.start_admin_vote(interaction, settings, " ".join(self.name.value.split()),
                                        self.text.value.strip(), self.options.value or "", self.menu)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("Admin-Abstimmung nicht gestartet", exc_info=error)
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(tu(interaction, "error"), ephemeral=True)


REMINDER_RETRY = 3600            # nicht löschbare Erinnerung: höchstens stündlich erneut (Review R7)
REMINDER_GIVE_UP = 24 * 3600     # einen Tag nach dem Ende und dem ersten Fehlversuch aufgeben, einmal Admin-Log


CLEANUP_GIVE_UP = 144               # alle 10 min ein Versuch: nach etwa einem Tag aufgeben (Rechte fehlen dauerhaft)


async def sweep_cleanup(guild: discord.Guild) -> int:
    """Paket 7: alte Karten aus der Aufräumliste löschen. Erst nach bestätigtem Löschen (oder wenn es Nachricht bzw.
    Kanal nicht mehr gibt) verlässt ein Eintrag die Liste; sonst beim nächsten Durchlauf erneut. -> Zahl gelöschter."""
    done = 0
    for row in await db.cleanups(guild.id):
        channel = guild.get_channel(row["channel_id"])
        try:
            if channel is None:
                channel = await guild.fetch_channel(row["channel_id"])
            await channel.get_partial_message(row["message_id"]).delete()
        except discord.NotFound:
            pass                                         # Nachricht oder Kanal schon weg
        except discord.HTTPException as exc:
            if row["tries"] + 1 < CLEANUP_GIVE_UP:
                log.warning("Alte Karte %s nicht löschbar: %s", row["message_id"], exc)
                await db.bump_cleanup(row["channel_id"], row["message_id"])
                continue
            log.warning("Alte Karte %s nach %s Versuchen aufgegeben: %s", row["message_id"], CLEANUP_GIVE_UP, exc)
            await db.drop_cleanup(row["channel_id"], row["message_id"])
            continue
        await db.drop_cleanup(row["channel_id"], row["message_id"])
        done += 1
    return done


def reminder_refs(v: dict) -> List[Tuple[Optional[int], int]]:
    """Alle gespeicherten Erinnerungsnachrichten einer Abstimmung als (Kanal-ID oder None, Nachrichten-ID). Neue
    Einträge tragen den Kanal beim Posten (R8: nach einem Kanalwechsel nicht im falschen Kanal „gelöscht“); ältere
    sind nur Nachrichten-IDs (Liste + ältere Einzelspalte)."""
    refs = [(e[0], e[1]) if isinstance(e, list) else (None, e) for e in json.loads(v.get("reminder_ids") or "[]")]
    if v.get("reminder_id") and v["reminder_id"] not in [mid for _c, mid in refs]:
        refs.append((None, v["reminder_id"]))
    return refs


def reminder_ids(v: dict) -> List[int]:
    return [mid for _cid, mid in reminder_refs(v)]


def _dump_refs(refs: List[Tuple[Optional[int], int]]) -> Optional[str]:
    return json.dumps([[cid, mid] if cid else mid for cid, mid in refs]) if refs else None


# ----------------- Modul -----------------
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
class VotesCog(commands.GroupCog, group_name="votes", group_description="Senate and Admiral votes (admins)"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._seat_check: Dict[int, float] = {}
        self._reminder_retry: Dict[int, float] = {}      # Abstimmung -> nächster Löschversuch übriger Erinnerungen
        self._reminder_failed: Dict[int, float] = {}     # Abstimmung -> erster fehlgeschlagener Löschversuch (R8)
        self._key_notice = 0.0
        self._error_notice: Dict[Tuple[str, int], float] = {}
        self.pro = stfc.StfcPro()
        self._sizes_at, self._sizes_notice = 0.0, 0.0
        self._sizes_task: Optional[asyncio.Task] = None
        self._support_retry: Dict[int, int] = {}
        self._seat_lock = asyncio.Lock()
        self._queue_lock = asyncio.Lock()   # Review R17: Minutentakt und „Start now“ starten nie dieselbe Frage zweimal
        self._card_locks: Dict[Tuple[str, int], asyncio.Lock] = {}
        self._channel_missing: set = set()
        self._pending_refresh: set = set()
        self._sweep_at: Dict[int, float] = {}
        super().__init__()

    async def cog_load(self):
        HANDLERS["admin"] = self.open_admin_menu
        HANDLERS["admin:queue"] = self.open_queue
        for kind in vt.KINDS:
            HANDLERS[kind] = functools.partial(self.open_proposal, kind=kind)
        self.bot.add_dynamic_items(ProposalButton, BallotButton)
        self.tick.start()

    async def cog_unload(self):
        self.tick.cancel()
        if self._sizes_task:
            self._sizes_task.cancel()
        await self.pro.close()
        for kind in vt.KINDS:
            HANDLERS.pop(kind, None)

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    @staticmethod
    async def support_rule() -> Tuple[int, int]:
        """(mindestens 👍, so viele 👍 mehr als 👎) aus dem Blatt Config."""
        _types, settings = await db.load_config_sheet()
        return settings.get("vote_min_support", vt.MIN_SUPPORT), settings.get("vote_min_margin", vt.MIN_MARGIN)

    @staticmethod
    async def discussion_end(p: dict) -> float:
        """Ende der Diskussion (feste Dauer aus dem Blatt Config, gezählt ab dem Vorschlag)."""
        _types, settings = await db.load_config_sheet()
        return p["created_at"] + settings.get("vote_discussion_days", vt.DISCUSSION_DAYS) * vt.DAY

    # ---------- wer sitzt ----------
    async def eligible(self, guild: discord.Guild) -> List[str]:
        alliances = self.sheet.alliances if self.sheet else {}
        _types, settings = await db.load_config_sheet()
        minimum = settings.get("vote_min_members", 10)
        confirmed = list(set(await db.confirmed_tags(guild.id)) | set(await db.pending_roe_tags(guild.id)))
        return vt.eligible_alliances(alliances, await db.alliance_sizes(), confirmed, minimum)

    async def refresh_sizes(self, guild: discord.Guild):
        """Mitgliederzahlen im Spiel (stfc.pro) für alle Allianzen im Sheet speichern - nur die Zahl. Nicht
        erreichbar: die zuletzt bekannten Zahlen bleiben, Hinweis an die Admins höchstens einmal am Tag."""
        alliances = self.sheet.alliances if self.sheet else {}
        if not alliances:                               # Neuinstallation / Sheet noch nicht geladen: sofort bereit
            self._sizes_at = 0.0
            return
        found = await self.pro.alliances(stale_ok=False)
        if found is None:
            self._sizes_at = time.time() - SIZES_EVERY + SIZES_RETRY
            if time.time() - self._sizes_notice > SIZES_NOTICE_GAP:
                self._sizes_notice = time.time()
                await self._admin(guild, logs.embed(t("votelog_t_sizes"), logs.ORANGE, [], t("vote_sizes_unavailable")))
            return
        matched, saved, failed = 0, 0, 0
        for tag in alliances:
            info = found.get(tag)
            if info:
                matched += 1
                players = await self.pro.players(info.alliance_id, stale_ok=False)
                if players is not None:
                    await db.save_alliance_size(tag, len(players))
                    saved += 1
                else:
                    failed += 1
            await asyncio.sleep(1)                      # stfc.pro schonen
        if failed > 0 or matched == 0:
            self._sizes_at = time.time() - SIZES_EVERY + SIZES_RETRY
        if saved == 0 and time.time() - self._sizes_notice > SIZES_NOTICE_GAP:
            self._sizes_notice = time.time()
            await self._admin(guild, logs.embed(t("votelog_t_sizes"), logs.ORANGE, [], t("vote_sizes_unavailable")))

    async def seats(self, guild: discord.Guild, kind: str, eligible: List[str],
                    since: Optional[float] = None) -> Dict[str, str]:
        """Senat: {Person: Allianz}; Admirale: {Allianz: Person} - IDs als Text (so stehen sie im JSON).
        Bei laufenden Admiral-Abstimmungen wird ein umbenanntes Kürzel über alliance_tag_history (ab since) auf den
        aktuellen Sheet-Eintrag aufgelöst, während der Sitz-Schlüssel (owner = Start-Kürzel) für AES-GCM AAD stabil bleibt."""
        if kind == "senate":
            grants = await db.active_grants(guild.id, role="senate")
            links = {}
            for g in grants:
                link = await db.get_member(guild.id, g["user_id"])
                if guild.get_member(g["user_id"]) and link and link.get("server") in (None, HOME_SERVER):
                    links[g["user_id"]] = link.get("tag")
            return {str(u): tag for u, tag in vt.senate_seats(grants, links, eligible).items()}
        sheet_alliances = self.sheet.alliances if self.sheet else {}
        admirals = {}
        for tag in eligible:
            a = sheet_alliances.get(tag)
            if a is None:
                cur_tag = await db.current_tag_for(tag, since=since)
                if cur_tag != tag:
                    a = sheet_alliances.get(cur_tag)
            if a is not None and a.admiral_id and guild.get_member(a.admiral_id) and \
                    access.leads(a, a.admiral_id, await db.get_member(guild.id, a.admiral_id)):
                admirals[tag] = a.admiral_id
        return {tag: str(uid) for tag, uid in vt.admiral_seats(admirals, eligible).items()}

    @staticmethod
    def opts(v: dict) -> dict:
        """Einstellungen einer Abstimmung. Admin: aus der DB; Senat/Admirale: geheim, 51-%-Regel, Sitze der Art."""
        if v.get("settings"):
            return json.loads(v["settings"])
        return {"voters": v["kind"], "mode": "secret", "quorum": True}

    async def seats_for(self, guild: discord.Guild, o: dict, eligible: List[str],
                        since: Optional[float] = None) -> Dict[str, str]:
        """Sitze nach Wählergruppe; Rolle: {Person: Allianz oder "–"} aller Mitglieder mit der Rolle (keine Bots);
        alle: wer den Abstimmungskanal sehen kann (keine Bots) - nur beim Start, danach bleibt der Stand (Nutzer
        2026-12-20: Basis = Stand beim Start, wer später Zugang bekommt, darf trotzdem abstimmen)."""
        if o["voters"] == "everyone":
            channel = guild.get_channel(int(o.get("channel") or 0))
            people = [m for m in guild.members if channel is not None and channel.permissions_for(m).view_channel]
        elif o["voters"] != "role":
            return await self.seats(guild, o["voters"], eligible, since=since)
        else:
            role = guild.get_role(int(o.get("role") or 0))
            people = role.members if role else []
        out = {}
        for m in people:
            if not m.bot:
                link = await db.get_member(guild.id, m.id)
                out[str(m.id)] = (link or {}).get("tag") or "–"
        return out

    def vote_channel(self, guild: discord.Guild, v: dict, config: Dict[str, str]):
        if v["kind"] == "admin":
            return guild.get_channel(int(self.opts(v).get("channel") or 0))
        return _channel(guild, config, CHANNELS[v["kind"]][1])

    @staticmethod
    def seat_of(kind: str, seats: Dict[str, str], user_id: int) -> Optional[Tuple[str, str]]:
        """(Sitz, Allianz) der Person - Sitz = Person (Senat, Rolle) bzw. Allianz (Admirale)."""
        if kind in PER_PERSON:
            tag = seats.get(str(user_id))
            return (str(user_id), tag) if tag else None
        tag = next((tag for tag, uid in seats.items() if uid == str(user_id)), None)
        return (tag, tag) if tag else None

    async def current_seat(self, guild: discord.Guild, kind: str, user_id: int,
                           eligible: Optional[List[str]] = None) -> Optional[Tuple[str, str]]:
        eligible = eligible if eligible is not None else await self.eligible(guild)
        return self.seat_of(kind, await self.seats(guild, kind, eligible), user_id)

    def _configured(self, guild: discord.Guild, config: Dict[str, str], kind: str) -> bool:
        keys = CHANNELS[kind] + ("vote_archive",)
        return all(_channel(guild, config, k) is not None for k in keys)

    # ---------- Vorschlag ----------
    async def open_proposal(self, interaction: discord.Interaction, kind: str):
        lang = lang_of(interaction.locale)
        guild = interaction.guild
        if not self._configured(guild, await db.get_config(guild.id), kind):
            await interaction.response.send_message(tl(lang, "vote_not_configured"), ephemeral=True)
            return
        seat = await self.current_seat(guild, kind, interaction.user.id)
        if seat is None:
            await interaction.response.send_message(tl(lang, f"vote_no_seat_{kind}"), ephemeral=True)
            return
        await interaction.response.send_message(tl(lang, "prop_pick_topic_ai" if ai.key() else "prop_pick_topic"),
                                                ephemeral=True, view=TopicPick(self, interaction.user.id, kind, seat[1], lang))

    @staticmethod
    def topic_of(p: dict) -> str:
        review = json.loads(p["review"]) if p.get("review") else {}
        return review.get("topic") or ("roe" if p["roe"] else "other")

    async def review(self, guild: discord.Guild, d: ProposalDraft, check_only: bool = False):
        """KI-Fassung (bzw. nur Prüfung) in den Entwurf übernehmen. Fehler -> d.ai_error, der Text bleibt."""
        d.ai_error = None
        rules_cog = self.bot.get_cog("RulesCog")
        rules: Dict[str, List[dict]] = {}
        for ruleset in pr.TOPIC_RULESETS[d.topic]:
            cur = await rules_cog.current(guild.id, ruleset) if rules_cog else None
            if cur is not None:
                rules[ruleset] = cur[1]
        try:
            answer = await ai.ask_json(*pr.review_input(d.kind, d.topic, rules, d.title, d.text, d.options,
                                                        ai.nonce(), check_only, d.lang))
            result = pr.read_review(answer, d.options, rules, check_only)
        except ai.AIError as exc:
            d.ai_error = exc.reason
            return
        except ValueError as exc:
            log.info("KI-Fassung verworfen: %s", exc)
            d.ai_error = "bad_answer"
            return
        if not check_only:
            d.title, d.text, d.options, d.ai_wording = result["title"], result["text"], result["options"], True
        d.rule_change, d.ruleset, d.sections, d.notes = (result["rule_change"], result["ruleset"],
                                                         result["sections"], result["notes"])
        d.notes_local = result["notes_local"]
        rc = self.bot.get_cog("RuleChangeCog")
        d.can_switch = bool(d.rule_change and d.ruleset and rc and d.ruleset in await rc.allowed(guild.id, d.kind))

    async def save_proposal(self, interaction: discord.Interaction, kind: str, tag: str, pid: Optional[int],
                            title: str, text: str, options_raw: str, topic: Optional[str]):
        lang = lang_of(interaction.locale)
        try:
            options = vt.parse_options(options_raw)
        except ValueError as exc:
            await interaction.response.send_message(tl(lang, f"vote_options_{exc}"), ephemeral=True)
            return
        if not title or not text:
            await interaction.response.send_message(tl(lang, "vote_empty"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if pid is not None:
            p = await db.get_proposal(pid)
            if p is None or p["author_id"] != interaction.user.id or p["status"] != "discussion":
                await interaction.followup.send(tl(lang, "vote_edit_closed"), ephemeral=True)
                return
            topic = self.topic_of(p)
        d = ProposalDraft(kind, tag, topic or "other", pid, title, text, options, lang)
        if not ai.key():                                    # ohne KI wie bisher: direkt so übernehmen
            await self.submit_draft(interaction, d)
            return
        await self.review(interaction.guild, d)
        view = ProposalDraftView(self, interaction.user.id, d)
        await interaction.followup.send(embed=view.embed(), view=view, ephemeral=True)

    async def submit_draft(self, interaction: discord.Interaction, d: ProposalDraft) -> bool:
        """Vorschlag anlegen bzw. Änderung speichern (Vorschau wird ersetzt). False = Hinweis geschickt, Vorschau
        bleibt."""
        lang = lang_of(interaction.locale)
        guild, user = interaction.guild, interaction.user
        if d.pid is not None:
            return await self._edit(interaction, d.pid, d.title, d.text, d.options, d.review())
        seat = await self.current_seat(guild, d.kind, user.id)            # könnte sich inzwischen geändert haben
        if seat is None:
            await interaction.followup.send(tl(lang, f"vote_no_seat_{d.kind}"), ephemeral=True)
            return False
        p, message, note = await self.create_proposal(guild, user, d.kind, seat[1], d.title, d.text, d.options,
                                                      d.topic == "roe", review=d.review())
        n, m = await self.support_rule()
        lines = [tl(lang, "vote_posted", link=message.jump_url, until=_ts(await self.discussion_end(p)), n=n, m=m)]
        if note:
            lines.append(note)
        await interaction.edit_original_response(content="\n".join(lines), embed=None, view=None)
        return True

    async def create_proposal(self, guild: discord.Guild, user: discord.abc.User, kind: str, tag: str, title: str,
                              text: str, options: List[str], roe: bool, rule_change: Optional[dict] = None,
                              review: Optional[dict] = None):
        """Vorschlag anlegen, Karte posten, Notizen schreiben. -> (Vorschlag, Karte, Warnhinweis)."""
        declined = []
        for v in await db.votes(guild.id, status="done"):
            result = json.loads(v["result"] or "{}")
            p = await db.get_proposal(v["proposal_id"])
            if v["kind"] == kind and p and result.get("tag") in (vt.TAG_DECLINED, vt.TAG_QUORUM):
                declined.append({"title": p["title"], "text": p["text"], "at": v["end_at"]})
        same = vt.similar_declined(title, text, declined)
        note = t("vote_similar", date=_date(same["at"]), title=plain(same["title"])) if same else ""
        pid = await db.create_proposal(guild.id, kind, user.id, tag, title, text, json.dumps(options), roe)
        if note or rule_change or review:
            await db.update_proposal(pid, note=note, rule_change=json.dumps(rule_change) if rule_change else None,
                                     review=json.dumps(review) if review else None)
        p = await db.get_proposal(pid)
        channel = _channel(guild, await db.get_config(guild.id), CHANNELS[kind][0])
        embed, view = await self.card(guild, p)
        message = await channel.send(embed=embed, view=view, allowed_mentions=NONE)
        await db.update_proposal(pid, message_id=message.id)
        await self.notes(guild, kind, "proposal", title=title, channel=channel.mention)
        return await db.get_proposal(pid), message, note

    async def _edit(self, interaction: discord.Interaction, pid: int, title: str, text: str, options: List[str],
                    review: dict) -> bool:
        lang = lang_of(interaction.locale)
        p = await db.get_proposal(pid)
        if p is None or p["author_id"] != interaction.user.id or p["status"] != "discussion":
            await interaction.followup.send(tl(lang, "vote_edit_closed"), ephemeral=True)
            return False
        history = json.loads(p["history"]) + [{"at": time.time(), "title": p["title"], "text": p["text"],
                                               "options": json.loads(p["options"])}]
        await db.update_proposal(pid, title=title, text=text, options=json.dumps(options), review=json.dumps(review),
                                 edits=p["edits"] + 1, history=json.dumps(history))
        await db.clear_support(pid)
        await self.refresh_card(interaction.guild, pid)
        await interaction.edit_original_response(content=tl(lang, "vote_edited"), embed=None, view=None)
        return True

    @staticmethod
    def describe(p: dict, limit: int = 4000) -> str:
        """Text des Vorschlags; bei einer Regeländerung dazu der genaue Unterschied (darüber wird abgestimmt)."""
        change = json.loads(p["rule_change"]) if p.get("rule_change") else None
        if not change:
            return plain(p["text"])[:limit]
        from bot401.cogs.rules import RulesCog
        from bot401 import rules as rl
        block = f"\n\n**📜 {rl.summary(change)}**\n" + RulesCog.diff_block(change, 2200)
        return plain(p["text"])[:max(200, limit - len(block))] + block

    @staticmethod
    def rule_fields(e: discord.Embed, p: dict):
        change = json.loads(p["rule_change"]) if p.get("rule_change") else None
        if not change:
            return
        e.add_field(name=t("vote_card_wording"), inline=False,
                    value=t("vote_wording_ai") if change.get("ai") else t("vote_wording_author"))
        if change.get("conflicts"):
            e.add_field(name=t("vote_card_ai_notes"), inline=False,
                        value="\n".join(f"• {plain(c)}" for c in change["conflicts"])[:1024])

    @staticmethod
    def review_fields(e: discord.Embed, p: dict):
        """KI-Prüfung eines normalen Vorschlags: Herkunft des Wortlauts, mögliche Regeländerung, Hinweise."""
        review = json.loads(p["review"]) if p.get("review") else None
        if not review:
            return
        e.add_field(name=t("vote_card_wording"), inline=False,
                    value=t("prop_wording_ai") if review.get("ai") else t("vote_wording_author"))
        if review.get("rule_change"):
            e.add_field(name=t("prop_f_rule"), inline=False,
                        value=t("prop_card_rule", rules=pr.rule_hint(review)) + "\n" + t("prop_rule_note"))
        if review.get("notes"):
            e.add_field(name=t("vote_card_ai_notes"), inline=False,
                        value="\n".join(f"• {plain(n)}" for n in review["notes"])[:1024])

    async def card(self, guild: discord.Guild, p: dict):
        """(Embed, View) der Vorschlagskarte."""
        support = await db.support(p["id"])
        pro = [s for s in support if s["side"] == "for" and s.get("valid", 1)]
        contra = [s for s in support if s["side"] == "against" and s.get("valid", 1)]
        dropped = [s for s in support if not s.get("valid", 1)]
        options = json.loads(p["options"])
        e = discord.Embed(title=t("prop_card_title", title=plain(p["title"]))[:256], description=self.describe(p),
                          color=discord.Color.gold() if p["status"] == "discussion" else discord.Color.dark_grey())
        self.rule_fields(e, p)
        self.review_fields(e, p)
        e.add_field(name=t("vote_f_options"), value="\n".join(f"• {plain(o)}" for o in options), inline=True)
        e.add_field(name=t("vote_card_author"), value=f"<@{p['author_id']}> [{p['author_tag']}]", inline=True)
        if p.get("review"):
            topic = self.topic_of(p)
            e.add_field(name=t("prop_f_topic"), value=f"{TOPIC_EMOJI[topic]} {pr.topic_name(topic)}", inline=True)
        elif p["roe"]:
            e.add_field(name=t("vote_card_roe"), value=t("yes"), inline=True)
        e.add_field(name=t("vote_card_for", n=len(pro)), inline=True,
                    value=", ".join(f"<@{s['user_id']}>" for s in pro)[:1024] or "–")
        e.add_field(name=t("vote_card_against", n=len(contra)), inline=True,
                    value=", ".join(f"<@{s['user_id']}>" for s in contra)[:1024] or "–")
        if dropped:
            e.add_field(name=t("vote_card_not_counted", n=len(dropped)), inline=False,
                        value=", ".join(f"<@{s['user_id']}>" for s in dropped)[:1024])
        if p["edits"]:
            e.add_field(name=t("vote_card_edited"), value=t("vote_card_edited_value", n=p["edits"]), inline=False)
        if p["note"]:
            e.add_field(name="⚠️", value=p["note"][:1024], inline=False)
        e.add_field(name=t("vote_card_status"), value=await self._status(guild, p), inline=False)
        e.set_footer(text=t("vote_card_footer", id=vt.prop_ref(p["id"]), kind=st.VOTE_KINDS[p["kind"]]))
        fit_embed(e, prose_names={t("vote_card_ai_notes"), "⚠️"},
                  protect_names={t("vote_card_author"), t("vote_f_options"), t("vote_card_status"),
                                 t("vote_card_wording"), t("vote_card_edited"), t("prop_f_topic"),
                                 t("prop_f_rule"), t("vote_card_roe")})
        if p["status"] != "discussion":
            return e, None
        view = discord.ui.View(timeout=None)
        view.add_item(ProposalButton("yes", p["id"], len(pro)))
        view.add_item(ProposalButton("no", p["id"], len(contra)))
        view.add_item(ProposalButton("edit", p["id"]))
        view.add_item(ProposalButton("withdraw", p["id"]))
        return e, view

    async def _status(self, guild: discord.Guild, p: dict) -> str:
        status = p["status"]
        if status == "discussion":
            n, m = await self.support_rule()
            return t("vote_status_discussion", until=_ts(await self.discussion_end(p), "R"), n=n, m=m)
        if status == "queued":
            return t("vote_status_queued_at", when=_ts(p["queued_until"], "R")) if p["queued_until"] \
                else t("vote_status_queued")
        if status == "voting":
            v = await db.get_vote(p["vote_id"])
            channel = _channel(guild, await db.get_config(guild.id), CHANNELS[p["kind"]][1])
            return t("vote_status_voting", channel=channel.mention if channel else "#?", end=_ts(v["end_at"], "R"))
        link = ""
        if p["archive_id"]:
            thread = guild.get_channel_or_thread(p["archive_id"])
            link = thread.mention if thread else ""
        text = t(f"vote_status_{status}", link=link or "–", note=p["note"] or "")
        if p.get("closed_at") and status in vt.CLOSED:
            text += "\n" + t("vote_card_removed", when=_ts(p["closed_at"] + vt.CARD_KEEP, "R"))
        return text

    def _card_lock(self, kind_key: str, item_id: int) -> asyncio.Lock:
        return self._card_locks.setdefault((kind_key, item_id), asyncio.Lock())

    async def refresh_card(self, guild: discord.Guild, pid: int):
        async with self._card_lock("prop", pid):
            p = await db.get_proposal(pid)
            if p is None or p["kind"] not in CHANNELS:              # Admin-Abstimmung: keine Vorschlagskarte
                return
            channel = _channel(guild, await db.get_config(guild.id), CHANNELS[p["kind"]][0])
            if channel is None:
                if p["message_id"] and p["status"] in vt.CLOSED:
                    self._pending_refresh.add(("prop", pid))
                return
            if not p["message_id"]:
                return
            embed, view = await self.card(guild, p)
            try:
                await channel.get_partial_message(p["message_id"]).edit(embed=embed, view=view)
            except discord.NotFound:
                if p["status"] in OPEN_PROPOSAL:
                    await self._card_missing_locked(guild, p, None, expected_mid=p["message_id"])
                else:
                    await db.update_proposal(pid, message_id=None)
            except discord.HTTPException as exc:
                log.warning("Vorschlagskarte %s nicht aktualisierbar: %s", pid, exc)

    async def _repost_card_locked(self, guild: discord.Guild, pid: int, expected_mid: Optional[int] = None,
                                  delete_old: bool = True) -> Optional[discord.Message]:
        p = await db.get_proposal(pid)
        if p is None or p["kind"] not in CHANNELS:
            return None
        if expected_mid is not None and p["message_id"] != expected_mid:
            return None
        channel = _channel(guild, await db.get_config(guild.id), CHANNELS[p["kind"]][0])
        if channel is None:
            return None
        embed, view = await self.card(guild, p)
        message = await channel.send(embed=embed, view=view, allowed_mentions=NONE)
        await db.update_proposal(p["id"], message_id=message.id)
        if delete_old:
            await _delete_quietly(channel, p["message_id"])
        return message

    async def repost_card(self, guild: discord.Guild, p: dict) -> Optional[discord.Message]:
        """Vorschlagskarte neu posten (Buttons hängen an der ID, nicht an der Nachricht); alte Karte löschen."""
        async with self._card_lock("prop", p["id"]):
            return await self._repost_card_locked(guild, p["id"], expected_mid=p["message_id"])

    async def _repost_vote_locked(self, guild: discord.Guild, vid: int, expected_mid: Optional[int] = None,
                                  delete_old: bool = True) -> Optional[discord.Message]:
        v = await db.get_vote(vid)
        if v is None:
            return None
        if expected_mid is not None and v["message_id"] != expected_mid:
            return None
        channel = self.vote_channel(guild, v, await db.get_config(guild.id))
        if channel is None:
            return None
        embed, view = await self.vote_message(guild, v, await db.get_proposal(v["proposal_id"]),
                                              json.loads(v["result"]) if v["result"] else None)
        message = await channel.send(embed=embed, view=view, allowed_mentions=NONE)
        await db.update_vote(v["id"], message_id=message.id)
        if delete_old:
            await _delete_quietly(channel, v["message_id"])
        return message

    async def repost_vote(self, guild: discord.Guild, v: dict) -> Optional[discord.Message]:
        """Abstimmungskarte neu posten (Stimmen, Frist und Buttons bleiben); alte Karte löschen."""
        async with self._card_lock("vote", v["id"]):
            return await self._repost_vote_locked(guild, v["id"], expected_mid=v["message_id"])

    async def _card_missing_locked(self, guild: discord.Guild, p: dict, v: Optional[dict],
                                   expected_mid: Optional[int] = None):
        message = await (self._repost_vote_locked(guild, v["id"], expected_mid=expected_mid) if v is not None
                         else self._repost_card_locked(guild, p["id"], expected_mid=expected_mid))
        if message is None:
            return
        ref = vt.vote_ref(v["id"]) if v is not None else vt.prop_ref(p["id"])
        await self._admin(guild, logs.embed(t("votelog_t_card_missing"), logs.ORANGE, [
            (t("votelog_f_vote"), f"{ref} {plain((v or p)['title'])}", False)],
            f"{t('vote_card_missing')}\n{message.jump_url}"))

    async def card_missing(self, guild: discord.Guild, p: dict, v: Optional[dict]):
        """Karte in Discord gelöscht: neu posten und die Admins informieren."""
        kind_key, item_id = ("vote", v["id"]) if v is not None else ("prop", p["id"])
        expected_mid = (v if v is not None else p)["message_id"]
        async with self._card_lock(kind_key, item_id):
            await self._card_missing_locked(guild, p, v, expected_mid=expected_mid)

    async def check_card(self, guild: discord.Guild, p: dict, v: Optional[dict]):
        """Gibt es die Karte noch? (alle 10 Minuten für offene Vorschläge und laufende Abstimmungen)"""
        kind_key, item_id = ("vote", v["id"]) if v is not None else ("prop", p["id"])
        async with self._card_lock(kind_key, item_id):
            if v is not None:
                v = await db.get_vote(v["id"])
                if v is None or v["status"] != "running":
                    return
                p = await db.get_proposal(v["proposal_id"])
                channel = self.vote_channel(guild, v, await db.get_config(guild.id))
                item = v
            else:
                p = await db.get_proposal(p["id"])
                if p is None or p["status"] not in OPEN_PROPOSAL or p["kind"] not in CHANNELS:
                    return
                channel = _channel(guild, await db.get_config(guild.id), CHANNELS[p["kind"]][0])
                item = p
            if channel is None:
                return
            if item["message_id"]:
                try:
                    await channel.fetch_message(item["message_id"])
                    return
                except discord.NotFound:
                    pass
                except discord.HTTPException as exc:          # z. B. fehlende Rechte: nicht raten, nichts posten
                    log.warning("Karte %s nicht prüfbar: %s", item["id"], exc)
                    return
            await self._card_missing_locked(guild, p, v, expected_mid=item["message_id"])

    async def on_proposal_button(self, interaction: discord.Interaction, act: str, pid: int):
        lang = lang_of(interaction.locale)
        p = await db.get_proposal(pid)
        if p is None or p["guild_id"] != interaction.guild_id:
            await interaction.response.send_message(tl(lang, "vote_gone"), ephemeral=True)
            return
        user, guild = interaction.user, interaction.guild
        if act in ("yes", "no"):
            if p["status"] != "discussion":
                await interaction.response.send_message(tl(lang, "vote_support_closed"), ephemeral=True)
                return
            if user.id == p["author_id"]:
                await interaction.response.send_message(tl(lang, "vote_own"), ephemeral=True)
                return
            seat = await self.current_seat(guild, p["kind"], user.id)
            if seat is None:
                await interaction.response.send_message(tl(lang, f"vote_no_seat_{p['kind']}"), ephemeral=True)
                return
            side = "for" if act == "yes" else "against"
            mine = next((s for s in await db.support(pid) if s["user_id"] == user.id), None)
            await db.set_support(pid, user.id, seat[1], None if mine and mine["side"] == side else side)
            fresh_p = await db.get_proposal(pid)
            embed, view = await self.card(guild, fresh_p)
            stale_msg = getattr(interaction, "message", None)
            if stale_msg is not None and fresh_p and fresh_p["message_id"] and stale_msg.id != fresh_p["message_id"]:
                await interaction.response.edit_message(embed=embed, view=None)
                await self.refresh_card(guild, pid)
            else:
                await interaction.response.edit_message(embed=embed, view=view)
            return
        if user.id != p["author_id"]:
            await interaction.response.send_message(tl(lang, "vote_author_only"), ephemeral=True)
            return
        if act == "edit":
            if p["status"] != "discussion":
                await interaction.response.send_message(tl(lang, "vote_edit_closed"), ephemeral=True)
                return
            if p["rule_change"] and self.bot.get_cog("RuleChangeCog"):
                await interaction.response.send_modal(self.bot.get_cog("RuleChangeCog").edit_modal(p, lang))
            else:
                await interaction.response.send_modal(ProposalModal(self, p["kind"], p["author_tag"], p, lang=lang))
        elif act == "withdraw":
            if p["status"] not in ("discussion", "queued"):
                await interaction.response.send_message(tl(lang, "vote_withdraw_closed"), ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.close_proposal(guild, p, "withdrawn")
            await interaction.followup.send(tl(lang, "vote_withdrawn"), ephemeral=True)

    async def recheck_support(self, guild: discord.Guild, p: dict) -> Optional[Tuple[int, int]]:
        """Unterstützer (👍) und Gegner (👎) am Diskussionsende mit derselben Sitz-Quelle wie beim Klick neu prüfen.
        Fail-safe gegen kurzfristig leere Quellen: ist eligible leer oder würden >50 % wegfallen, erst erneut
        versuchen (mit Admin-Hinweis), nach SUPPORT_RETRY_MAX Versuchen Fallback ohne Streichung. Zeilen werden nie
        gelöscht, sondern nur als valid=0 markiert (Nachvollziehbarkeit in Karte und Archiv)."""
        support = await db.support(p["id"])
        if not support:
            return 0, 0
        eligible = await self.eligible(guild)
        seats = await self.seats(guild, p["kind"], eligible)
        valid_rows, dropped_rows = [], []
        for s in support:
            seat = self.seat_of(p["kind"], seats, s["user_id"])
            if seat is None:
                dropped_rows.append(s)
            else:
                valid_rows.append((s, seat[1]))
        retries = self._support_retry
        suspicious = (not eligible) or (len(dropped_rows) > len(support) / 2)
        if suspicious:
            tries = retries.get(p["id"], 0) + 1
            reason = "eligible list is empty" if not eligible else f"{len(dropped_rows)}/{len(support)} clicks would drop"
            if tries < SUPPORT_RETRY_MAX:
                retries[p["id"]] = tries
                key = ("support_retry", p["id"])
                if time.time() - self._error_notice.get(key, 0) >= ERROR_NOTICE_GAP:
                    self._error_notice[key] = time.time()
                    await self._admin(guild, logs.embed(
                        t("votelog_t_support_retry"), logs.ORANGE, [],
                        t("vote_support_retry", id=vt.prop_ref(p["id"]), title=plain(p["title"]), reason=reason,
                          attempt=tries, max_tries=SUPPORT_RETRY_MAX)))
                return None
            retries.pop(p["id"], None)
            note = t("vote_support_fallback", n=SUPPORT_RETRY_MAX)
            combined = f"{p['note']}\n{note}" if p.get("note") else note
            await db.update_proposal(p["id"], note=combined[:1000])
            pro = sum(1 for s in support if s["side"] == "for")
            return pro, len(support) - pro
        retries.pop(p["id"], None)
        for s in dropped_rows:
            await db.mark_support(p["id"], s["user_id"], False)
        pro, contra = 0, 0
        for s, cur_tag in valid_rows:
            if cur_tag != s["tag"] or not s.get("valid", 1):
                await db.mark_support(p["id"], s["user_id"], True, tag=cur_tag)
            if s["side"] == "for":
                pro += 1
            else:
                contra += 1
        if dropped_rows:
            who = ", ".join(f"<@{s['user_id']}> [{s['tag']}]" for s in dropped_rows)
            note = t("vote_support_dropped", n=len(dropped_rows), who=who)
            combined = f"{p['note']}\n{note}" if p.get("note") else note
            await db.update_proposal(p["id"], note=combined[:1000])
        return pro, contra

    async def queue(self, guild: discord.Guild, p: dict):
        await db.update_proposal(p["id"], status="queued", requested_at=time.time())
        await self.refresh_card(guild, p["id"])
        await self.process_queue(guild, p["kind"])

    async def close_proposal(self, guild: discord.Guild, p: dict, status: str, by: Optional[discord.abc.User] = None):
        """Zurückgezogen, verfallen oder von Admins abgebrochen (ohne laufende Abstimmung): Archiv + Notiz."""
        note = t("vote_note_cancelled", user=by.mention) if by else ""
        await db.update_proposal(p["id"], status=status, note=note or p["note"], closed_at=time.time())
        tag = vt.TAG_WITHDRAWN if status in ("withdrawn", "cancelled") else vt.TAG_DECLINED
        thread = await self.archive(guild, await db.get_proposal(p["id"]), None, None, tag)
        if thread is not None:
            await db.update_proposal(p["id"], archive_id=thread.id)
        await self.refresh_card(guild, p["id"])
        key = {"withdrawn": vt.TAG_WITHDRAWN, "expired": "expired", "cancelled": "cancelled"}[status]
        await self.notes(guild, p["kind"], "result", title=p["title"], result=(key, {}),
                         link=thread.jump_url if thread else "–")

    # ---------- Zeitplan ----------
    @tasks.loop(minutes=1)
    @loop_safe
    async def tick(self):
        for guild in self.bot.guilds:
            if self.sheet and self.sheet.alliances and time.time() - self._sizes_at > SIZES_EVERY and                     (self._sizes_task is None or self._sizes_task.done()):
                self._sizes_at = time.time()
                self._sizes_task = asyncio.create_task(self._refresh_sizes_safe(guild))
            config = await db.get_config(guild.id)
            for kind in vt.KINDS + ("admin",):
                try:
                    await self._tick_kind(guild, kind)
                except Exception:  # noqa: BLE001 - nächste Minute erneut
                    log.exception("Abstimmungen (%s) nicht verarbeitet", kind)
            try:
                await self.remove_closed_cards(guild, config)
            except Exception:  # noqa: BLE001 - nächste Minute erneut
                log.exception("Abgeschlossene Karten nicht aufgeräumt")
            if time.time() - self._sweep_at.get(guild.id, 0) >= SWEEP_EVERY:
                self._sweep_at[guild.id] = time.time()
                try:
                    await sweep_cleanup(guild)
                except Exception:  # noqa: BLE001 - nächster Durchlauf erneut
                    log.exception("Alte Karten nach Kanalwechsel nicht gelöscht")

    async def _refresh_sizes_safe(self, guild: discord.Guild):
        try:
            await self.refresh_sizes(guild)
        except Exception:  # noqa: BLE001 - nächster Versuch nach SIZES_RETRY
            self._sizes_at = time.time() - SIZES_EVERY + SIZES_RETRY
            log.exception("Mitgliederzahlen nicht aktualisiert")

    async def remove_closed_cards(self, guild: discord.Guild, config: Dict[str, str], now: Optional[float] = None):
        """Vorschlags- und Abstimmungskanäle zeigen nur Aktuelles (Nutzer 2026-12-12): Karten abgeschlossener
        Vorschläge und Abstimmungen (samt Erinnerung, alle Runden einer Stichwahl gemeinsam) CARD_KEEP nach dem
        Abschluss des Vorschlags löschen - im Archiv steht alles.
        Ältere Abschlüsse ohne Zeitpunkt bekommen ihn jetzt (Frist ab heute). Erinnerungen jeder Abstimmung gehen
        schon beim Ende (6.2); Admin-Abstimmungen über einen eigenen Pfad (6.1, _remove_admin_card)."""
        now = now or time.time()
        for v in await db.votes(guild.id):
            if v["status"] in ("done", "cancelled") and reminder_ids(v) and \
                    self._reminder_retry.get(v["id"], 0) <= now:     # 6.2: auch ältere Abschlüsse nachholen
                if not await self.delete_reminders(guild, v, config):
                    self._reminder_retry[v["id"]] = now + REMINDER_RETRY      # nicht jede Minute (Review R7)
                    first = self._reminder_failed.setdefault(v["id"], now)  # R8: ab dem ersten Fehlversuch
                    if now - max(first, v.get("closed_at") or v["end_at"]) >= REMINDER_GIVE_UP:
                        left = reminder_ids(await db.get_vote(v["id"]) or v)
                        await db.update_vote(v["id"], reminder_ids=None, reminder_id=None)
                        await self._admin(guild, logs.embed(t("vote_reminder_stuck_t"), logs.ORANGE, [], description=t(
                            "vote_reminder_stuck", id=v["id"], n=len(left))))
                v = await db.get_vote(v["id"]) or v
            if v["kind"] == "admin":
                await self._remove_admin_card(guild, v, config, now)
                continue
            if v["kind"] not in CHANNELS or v["status"] not in ("done", "cancelled") or \
                    not (v["message_id"] or v["reminder_id"]):
                continue
            # Frist ab dem Abschluss des Vorschlags: bei Stichwahlen entscheidet die letzte Runde für alle
            p = await db.get_proposal(v["proposal_id"])
            if p is None or p["status"] not in vt.CLOSED:
                continue
            if not p["closed_at"]:
                await db.update_proposal(p["id"], closed_at=now)
                continue
            if now - p["closed_at"] < vt.CARD_KEEP:
                continue
            channel = self.vote_channel(guild, v, config)
            if channel is None:
                continue
            try:
                for mid in filter(None, (v["message_id"], v["reminder_id"])):
                    try:
                        await channel.get_partial_message(mid).delete()
                    except discord.NotFound:
                        pass
            except discord.HTTPException as exc:
                log.warning("Abstimmung %s nicht löschbar: %s", v["id"], exc)
                continue
            await db.update_vote(v["id"], message_id=None, reminder_id=None)
        for p in await db.proposals(guild.id):
            if p["kind"] not in CHANNELS or p["status"] not in vt.CLOSED or not p["message_id"]:
                continue
            if not p["closed_at"]:
                await db.update_proposal(p["id"], closed_at=now)
                await self.refresh_card(guild, p["id"])           # Hinweis "wird gelöscht" auf der Karte
                continue
            if now - p["closed_at"] < vt.CARD_KEEP:
                continue
            channel = _channel(guild, config, CHANNELS[p["kind"]][0])
            if channel is None:
                continue
            try:
                await channel.get_partial_message(p["message_id"]).delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                log.warning("Karte %s nicht löschbar: %s", p["id"], exc)
                continue
            await db.update_proposal(p["id"], message_id=None)

    async def _remove_admin_card(self, guild: discord.Guild, v: dict, config: Dict[str, str], now: float):
        """Paket 6.1 (eigener Pfad): Karte einer Admin-Abstimmung CARD_KEEP nach dem Ende entfernen - nur wenn sie
        archiviert ist und eine Neustart-Abstimmung von der Gebietswahl erledigt wurde (restart_handled)."""
        if v["status"] not in ("done", "cancelled") or not v["message_id"] or not v["archive_id"]:
            return
        ended = v.get("closed_at") or v["end_at"]
        if not ended or now - ended < vt.CARD_KEEP:
            return
        if v.get("draft_restart_id"):
            d = await db.get_draft(v["draft_restart_id"])
            if d is not None and d.get("restart_vote_id") == v["id"] and d.get("restart_handled") != 1:
                return
        channel = self.vote_channel(guild, v, config)
        if channel is None:
            return
        try:
            await channel.get_partial_message(v["message_id"]).delete()
        except discord.NotFound:
            pass
        except discord.HTTPException as exc:
            log.warning("Admin-Abstimmung %s nicht löschbar: %s", v["id"], exc)
            return
        await db.update_vote(v["id"], message_id=None)

    @tick.before_loop
    async def _before_tick(self):
        await self.bot.wait_until_ready()

    async def _tick_kind(self, guild: discord.Guild, kind: str):
        now = time.time()
        config = await db.get_config(guild.id)
        configured = (kind == "admin") or self._configured(guild, config, kind)
        if kind != "admin":
            if configured:
                self._channel_missing.discard((guild.id, kind))
            else:
                any_cfg = any(config.get(st.channel_key(k)) for k in CHANNELS[kind] + ("vote_archive",))
                has_active = any(v["kind"] == kind and v["status"] in ("running", "blocked")
                                 for v in await db.votes(guild.id)) or (
                             any_cfg and any(p["kind"] == kind and p["status"] in OPEN_PROPOSAL
                                             for p in await db.proposals(guild.id)))
                if has_active and (guild.id, kind) not in self._channel_missing:
                    self._channel_missing.add((guild.id, kind))
                    await self._admin(guild, logs.embed(t("votelog_t_channel_missing"), logs.ORANGE, [],
                                                        t("vote_channel_missing", kind=KIND_LABEL[kind])))
        # jeder Eintrag einzeln: ein Fehler hält die anderen nicht auf (nächste Minute erneut)
        for p in await db.proposals(guild.id, status="discussion"):
            if p["kind"] == kind and now >= await self.discussion_end(p):
                try:
                    counted = await self.recheck_support(guild, p)
                    if counted is None:
                        continue
                    pro, contra = counted
                    p = await db.get_proposal(p["id"])
                    if vt.support_ok(pro, contra, *await self.support_rule()):
                        await self.queue(guild, p)
                    else:
                        await self.close_proposal(guild, p, "expired")
                except Exception as exc:  # noqa: BLE001
                    await self.step_failed(guild, "proposal", p["id"], p["title"], exc)
        check = now - self._seat_check.get(guild.id, 0) >= SEAT_CHECK
        for v in await db.votes(guild.id, status="blocked"):     # Schlüssel wieder da? dann jetzt auswerten
            if v["kind"] == kind and (key := vt.load_key()) is not None and vt.key_check(key) == v["key_check"]:
                try:
                    await self.end_vote(guild, v)
                except Exception as exc:  # noqa: BLE001
                    await self.step_failed(guild, "vote", v["id"], v["title"], exc)
        for v in await db.votes(guild.id, status="running"):
            if v["kind"] != kind:
                continue
            try:
                if check:
                    await self.check_seats(guild, v)
                    try:                                    # fehlende Karte: darf die Auswertung nie aufhalten
                        await self.check_card(guild, await db.get_proposal(v["proposal_id"]), v)
                    except Exception:  # noqa: BLE001
                        log.exception("Karte der Abstimmung %s nicht geprüft", v["id"])
                if now >= v["end_at"]:
                    await self.end_vote(guild, await db.get_vote(v["id"]))
                elif not v["reminded"] and now >= v["end_at"] - vt.REMIND_BEFORE and \
                        (self.opts(v).get("duration") or vt.VOTE_DAYS * vt.DAY) > vt.REMIND_BEFORE:
                    await self.remind(guild, v)
            except Exception as exc:  # noqa: BLE001
                await self.step_failed(guild, "vote", v["id"], v["title"], exc)
        if check and kind in CHANNELS:
            for p in await db.proposals(guild.id):
                if p["kind"] == kind and p["status"] in OPEN_PROPOSAL:
                    try:
                        await self.check_card(guild, p, None)
                    except Exception as exc:  # noqa: BLE001
                        await self.step_failed(guild, "proposal", p["id"], p["title"], exc)
        if check and kind == "admin":
            self._seat_check[guild.id] = now
        await self._catch_up_finished(guild, kind, config, now)
        if kind != "admin":
            await self.process_queue(guild, kind)

    async def _catch_up_finished(self, guild: discord.Guild, kind: str, config: Dict[str, str], now: float):
        """Fehlende Archiv-Beiträge und Karten-Updates nachholen, sobald ein zuvor fehlender Kanal wieder da ist."""
        if isinstance(_channel(guild, config, "vote_archive"), discord.ForumChannel):
            for v in await db.votes(guild.id, status="done"):
                if v["kind"] != kind or v["archive_id"] is not None or not v.get("result") or not v.get("closed_at") \
                        or now - v["closed_at"] >= vt.CARD_KEEP:
                    continue
                p = await db.get_proposal(v["proposal_id"])
                if p is None:
                    continue
                res = json.loads(v["result"])
                thread = await self.archive(guild, p, v, res, res["tag"])
                if thread is not None:
                    await db.update_vote(v["id"], archive_id=thread.id)
                    await db.update_proposal(p["id"], archive_id=thread.id)
                    await self.refresh_card(guild, p["id"])
                    await self.refresh_vote(guild, await db.get_vote(v["id"]))
        for item in list(self._pending_refresh):
            what, item_id = item
            if what == "vote":
                v = await db.get_vote(item_id)
                if v is None or v["kind"] != kind:
                    continue
                if self.vote_channel(guild, v, config) is not None:
                    self._pending_refresh.discard(item)
                    await self.refresh_vote(guild, v)
            elif what == "prop":
                p = await db.get_proposal(item_id)
                if p is None or p["kind"] != kind or kind not in CHANNELS:
                    continue
                if _channel(guild, config, CHANNELS[kind][0]) is not None:
                    self._pending_refresh.discard(item)
                    await self.refresh_card(guild, item_id)

    async def process_queue(self, guild: discord.Guild, kind: str):
        async with self._queue_lock:
            await self._process_queue(guild, kind)

    async def _process_queue(self, guild: discord.Guild, kind: str):
        if not self._configured(guild, await db.get_config(guild.id), kind):
            return
        queued = sorted((p for p in await db.proposals(guild.id, status="queued") if p["kind"] == kind),
                        key=lambda p: p["requested_at"] or 0)
        if not queued:
            return
        history, now = await db.votes(guild.id), time.time()
        _types, settings = await db.load_config_sheet()
        gap = settings.get("vote_gap_days", vt.GAP_DAYS)
        for p in queued:
            earliest = vt.earliest_start(kind, bool(p["roe"]), history, now, gap)
            if earliest is not None and earliest <= now:
                try:
                    if await self.start_vote(guild, p) is not None:
                        return
                except Exception as exc:  # noqa: BLE001
                    await self.step_failed(guild, "proposal", p["id"], p["title"], exc)
                earliest = None
            if (earliest and int(earliest)) != (p["queued_until"] and int(p["queued_until"])):
                await db.update_proposal(p["id"], queued_until=earliest)
                await self.refresh_card(guild, p["id"])

    # ---------- Abstimmung ----------
    async def _key(self, guild: discord.Guild) -> Optional[bytes]:
        key = vt.load_key()
        if key is None and time.time() - self._key_notice > KEY_NOTICE_GAP:
            self._key_notice = time.time()
            await self._admin(guild, logs.embed(t("votelog_t_key_missing"), logs.RED, [], t("vote_key_missing")))
        return key

    async def start_vote(self, guild: discord.Guild, p: dict, options: Optional[List[str]] = None,
                         runoff_of: Optional[int] = None, settings: Optional[dict] = None) -> Optional[int]:
        """Abstimmung starten. settings nur bei Admin-Abstimmungen (Variante, Wähler, Kanal, Dauer, 51-%-Regel)."""
        o = settings or {"voters": p["kind"], "mode": "secret", "quorum": True}
        key = None
        if o["mode"] == "secret":
            key = await self._key(guild)
            if key is None:
                return None
        config = await db.get_config(guild.id)
        channel = guild.get_channel(int(o["channel"])) if settings else _channel(guild, config, CHANNELS[p["kind"]][1])
        if channel is None:
            return None
        if o["voters"] == "everyone" and not guild.chunked:
            return None
        eligible = await self.eligible(guild) if o["voters"] not in NO_ALLIANCES else []
        seats = await self.seats_for(guild, o, eligible)
        options = options or json.loads(p["options"])
        now = time.time()
        duration = o.get("duration") or vt.VOTE_DAYS * vt.DAY
        vid = await db.create_vote(guild.id, p["kind"], p["id"], p["title"], json.dumps(options), bool(p["roe"]), now,
                                   now + duration, json.dumps(eligible), vt.key_check(key) if key else "",
                                   json.dumps(seats), runoff_of)
        if settings:
            await db.update_vote(vid, settings=json.dumps(settings))
        v = await db.get_vote(vid)
        try:
            embed, view = await self.vote_message(guild, v, p)
            message = await channel.send(embed=embed, view=view, allowed_mentions=NONE)
        except Exception as exc:  # noqa: BLE001 - nie eine Abstimmung ohne Nachricht (niemand könnte abstimmen)
            await db.delete_vote(vid)
            await self.step_failed(guild, "start", p["id"], p["title"], exc)
            return None
        await db.update_vote(vid, message_id=message.id)
        await db.update_proposal(p["id"], status="voting", vote_id=vid, queued_until=None)
        await self.refresh_card(guild, p["id"])
        title = p["title"] + (t("vote_runoff_suffix") if runoff_of else "")
        await self.notes(guild, p["kind"], "start", title=title, channel=channel.mention, end=_ts(v["end_at"]))
        return vid

    async def vote_message(self, guild: discord.Guild, v: dict, p: dict, result: Optional[dict] = None):
        options = json.loads(v["options"])
        title = t("vote_card_title", title=plain(v["title"])) + (t("vote_runoff_suffix") if v["runoff_of"] else "")
        e = discord.Embed(title=title[:256], description=self.describe(p, 3500),
                          color=discord.Color.blurple() if result is None else discord.Color.dark_grey())
        o = self.opts(v)
        if o["voters"] == "role":
            e.add_field(name=t("vote_who_role"), inline=False, value=f"<@&{o.get('role')}>")
        elif o["voters"] == "everyone":
            e.add_field(name=t("vote_who_everyone"), inline=False, value=t("vote_who_everyone_value"))
        # Senat/Admirale: keine Liste der berechtigten Allianzen auf der Karte (Nutzer 2026-12-24)
        if v.get("draft_restart_id") and result is None:      # dringend: darf neben einer Abstimmung der Kammer laufen
            others = [x for x in await db.votes(guild.id, status="running")
                      if x["id"] != v["id"] and self.opts(x)["voters"] == o["voters"]]
            if others:
                e.add_field(name="⚡", inline=False, value=t("vote_parallel_note",
                                                             refs=", ".join(vt.vote_ref(x["id"]) for x in others)))
        if v["kind"] == "admin":
            e.set_footer(text=t("vote_admin_footer", id=vt.vote_ref(v["id"]), mode=t(f"vote_mode_{o['mode']}"),
                                quorum=t("vote_quorum_on") if o.get("quorum") else t("vote_quorum_off")))
        else:
            e.set_footer(text=t("vote_footer", vote=vt.vote_ref(v["id"]), prop=vt.prop_ref(v["proposal_id"])))
        if result is None:
            count = len(await db.ballots(v["id"]))
            eligible = vt.eligible_at_end(o["voters"], json.loads(v["seats"]))
            e.add_field(name=t("vote_f_options"), inline=False,
                        value="\n".join(f"{i + 1}. {plain(o)}" for i, o in enumerate(options)))
            e.add_field(name=t("vote_f_ends"), value=f"{_ts(v['end_at'])} ({_ts(v['end_at'], 'R')})", inline=True)
            e.add_field(name=t("vote_f_participation"), value=t("vote_participation", n=count, of=eligible), inline=True)
            e.add_field(name="🔒" if o["mode"] == "secret" else "🔓", inline=False,
                        value=t("vote_secret_hint") if o["mode"] == "secret" else t("vote_open_hint"))
            view = discord.ui.View(timeout=None)
            for i, o in enumerate(options):
                view.add_item(BallotButton(v["id"], str(i), o))
            view.add_item(BallotButton(v["id"], "m", t("vote_b_mine")))
            fit_embed(e, list_names={t("vote_who_senate"), t("vote_who_admiral")},
                      protect_names={t("vote_who_role"), t("vote_f_options"), t("vote_f_ends"),
                                     t("vote_f_participation"), "🔒", "🔓", "⚡"})
            return e, view
        total = result["total"]
        e.add_field(name=t("vote_f_result"), inline=False, value="\n".join(
            f"**{plain(o)}**\n`{vt.bar(c, total)}` {c} ({round(100 * c / total) if total else 0} %)"
            for o, c in zip(options, result["counts"])))
        e.add_field(name=t("vote_f_participation"), inline=True, value=t(
            "vote_participation_final", n=total, of=result["eligible"], pct=round(100 * result["participation"])))
        e.add_field(name=t("vote_f_outcome"), inline=True, value=self._result_text(result, options))
        if o["mode"] == "open":
            for i, option in enumerate(options):
                names = ", ".join(f"<@{x[0]}>" for x in result["voters"] if len(x) > 2 and x[2] == i)
                e.add_field(name=t("vote_f_open_choice", option=plain(option))[:256],
                            value=trim_list(names, 1024) or "–", inline=False)
        if v["kind"] in CHANNELS and p and p["status"] in vt.CLOSED and p.get("closed_at"):
            # Senat/Admirale: Kanal nur für Aktuelles; bei Stichwahlen zählt der Abschluss der letzten Runde
            e.add_field(name="\u200b", inline=False,
                        value=t("vote_card_removed", when=_ts(p["closed_at"] + vt.CARD_KEEP, "R")))
        fit_embed(e, list_names={t("vote_who_senate"), t("vote_who_admiral")},
                  protect_names={t("vote_who_role"), t("vote_f_result"), t("vote_f_participation"),
                                 t("vote_f_outcome"), "\u200b"})
        return e, None

    @staticmethod
    def _result_text(result: dict, options: List[str]) -> str:
        key, values = vt.result_key(result, options)
        text = vt.result_word(key, "en", **values)
        text = text[:1].upper() + text[1:]
        return {vt.TAG_PASSED: "✅ ", vt.TAG_DECLINED: "❌ "}.get(key, "") + text

    async def refresh_rounds(self, guild: discord.Guild, pid: int):
        """Nach dem Abschluss des Vorschlags alle ausgewerteten Runden neu zeichnen (Hinweis, wann sie verschwinden).
        Abgebrochene Runden haben eine eigene Karte und bleiben so."""
        for other in await db.votes(guild.id, status="done"):
            if other["proposal_id"] == pid:
                await self.refresh_vote(guild, other)

    async def refresh_vote(self, guild: discord.Guild, v: dict):
        vid = v["id"] if isinstance(v, dict) else int(v)
        async with self._card_lock("vote", vid):
            v = await db.get_vote(vid)
            if v is None:
                return
            channel = self.vote_channel(guild, v, await db.get_config(guild.id))
            if channel is None:
                if v["message_id"] and v["status"] in ("done", "cancelled"):
                    self._pending_refresh.add(("vote", v["id"]))
                return
            if not v["message_id"]:
                return
            embed, view = await self.vote_message(guild, v, await db.get_proposal(v["proposal_id"]),
                                                  json.loads(v["result"]) if v["result"] else None)
            try:
                await channel.get_partial_message(v["message_id"]).edit(embed=embed, view=view)
            except discord.NotFound:
                if v["status"] == "running":
                    await self._card_missing_locked(guild, await db.get_proposal(v["proposal_id"]), v,
                                                    expected_mid=v["message_id"])
                else:
                    await db.update_vote(v["id"], message_id=None)
            except discord.HTTPException as exc:
                log.warning("Abstimmung %s nicht aktualisierbar: %s", v["id"], exc)

    @staticmethod
    def choice_of(key: Optional[bytes], v: dict, owner: str, sealed: str) -> int:
        if sealed.startswith("open:"):
            return int(sealed[5:])
        return vt.unseal(key, v["id"], owner, sealed)

    async def on_ballot(self, interaction: discord.Interaction, vote_id: int, opt: str):
        lang = lang_of(interaction.locale)
        v = await db.get_vote(vote_id)
        if v is None or v["guild_id"] != interaction.guild_id or v["status"] != "running" or time.time() >= v["end_at"]:
            await interaction.response.send_message(tl(lang, "vote_closed"), ephemeral=True)
            return
        guild, user = interaction.guild, interaction.user
        o = self.opts(v)
        if o["voters"] == "everyone":
            if not await self._can_vote_everyone(guild, v, user):
                await interaction.response.send_message(tl(lang, "vote_no_ballot_everyone"), ephemeral=True)
                return
            link = await db.get_member(guild.id, user.id)
            owner, tag = str(user.id), (link or {}).get("tag") or "–"
        else:
            seat = self.seat_of(o["voters"], await self.seats_for(guild, o, json.loads(v["alliances"]),
                                                                  since=v["start_at"]), user.id)
            if seat is None:
                await interaction.response.send_message(tl(lang, f"vote_no_ballot_{o['voters']}"), ephemeral=True)
                return
            owner, tag = seat
        key = None
        if o["mode"] == "secret":
            key = vt.load_key()
            if key is None or vt.key_check(key) != v["key_check"]:
                await interaction.response.send_message(tl(lang, "vote_key_problem"), ephemeral=True)
                await self._key(guild)
                return
        person = "admiral" if o["voters"] == "admiral" else "senate"
        options = json.loads(v["options"])
        if opt == "m":
            ballot = await db.get_ballot(vote_id, owner)
            if ballot is None:
                await interaction.response.send_message(tl(lang, "vote_mine_none"), ephemeral=True)
            else:
                choice = options[self.choice_of(key, v, owner, ballot["sealed"])]
                await interaction.response.send_message(tl(lang, f"vote_mine_{person}", option=plain(choice), tag=tag,
                                                          by=f"<@{ballot['voter_id']}>"), ephemeral=True)
            return
        index = int(opt)
        if index >= len(options):
            await interaction.response.send_message(tl(lang, "vote_closed"), ephemeral=True)
            return
        sealed = vt.seal(key, vote_id, owner, index) if key else f"open:{index}"
        if o["voters"] == "everyone":
            async with self._seat_lock:
                v_now = await db.get_vote(vote_id)
                if v_now is None or v_now["status"] != "running" or time.time() >= v_now["end_at"]:
                    await interaction.response.send_message(tl(lang, "vote_closed"), ephemeral=True)
                    return
                if not await db.put_ballot(vote_id, owner, user.id, tag, sealed):
                    await interaction.response.send_message(tl(lang, "vote_closed"), ephemeral=True)
                    return
                seats = json.loads(v_now["seats"])
                if owner not in seats:
                    seats[owner] = tag
                    await db.update_vote(vote_id, seats=json.dumps(seats))
        elif not await db.put_ballot(vote_id, owner, user.id, tag, sealed):
            await interaction.response.send_message(tl(lang, "vote_closed"), ephemeral=True)
            return
        text = tl(lang, f"vote_cast_{person}", option=plain(options[index]), tag=tag, end=_ts(v["end_at"], "R"))
        if o["mode"] == "open":
            text += "\n" + tl(lang, "vote_open_cast")
        await interaction.response.send_message(text, ephemeral=True)
        await self.refresh_vote(guild, v)

    async def _can_vote_everyone(self, guild: discord.Guild, v: dict, user) -> bool:
        """Lese-Prüfung für Wählergruppe 'everyone': Kanal da, kein Bot, Kanal sichtbar (schreibt keine Basis)."""
        channel = self.vote_channel(guild, v, await db.get_config(guild.id))
        return channel is not None and not getattr(user, "bot", False) and bool(channel.permissions_for(user).view_channel)

    async def everyone_seat(self, guild: discord.Guild, v: dict, o: dict, user) -> Optional[Tuple[str, str]]:
        """Wählergruppe "alle": wer den Kanal jetzt sieht, darf abstimmen. Wer beim Start noch keinen Zugang hatte,
        kommt mit seiner ersten Stimme in die Basis (sonst läge die Beteiligung über 100 %)."""
        if not await self._can_vote_everyone(guild, v, user):
            return None
        async with self._seat_lock:
            seats = json.loads((await db.get_vote(v["id"]))["seats"])
            if str(user.id) not in seats:
                link = await db.get_member(guild.id, user.id)
                seats[str(user.id)] = (link or {}).get("tag") or "–"
                await db.update_vote(v["id"], seats=json.dumps(seats))
        return str(user.id), seats[str(user.id)]

    async def remind(self, guild: discord.Guild, v: dict):
        await db.update_vote(v["id"], reminded=1)
        config = await db.get_config(guild.id)
        o = self.opts(v)
        channel = self.vote_channel(guild, v, config)
        everyone = o["voters"] == "everyone"                # Nutzer 2026-12-20: Erinnerung mit @here
        role = None if everyone else guild.get_role(int(o.get("role") or 0)) if o["voters"] == "role" else \
            _role(guild, config, SEAT_ROLE[o["voters"]])
        if channel is None:
            return
        ping = "@here " if everyone else f"{role.mention} " if role else ""
        safe_title = discord.utils.escape_mentions(plain(v["title"]))
        text = t("vote_reminder", role=ping, title=safe_title,
                 end=_ts(v["end_at"], "R"), n=len(await db.ballots(v["id"])),
                 of=vt.eligible_at_end(o["voters"], json.loads(v["seats"])))
        mentions = discord.AllowedMentions(everyone=True, roles=False, users=False) if everyone else \
            discord.AllowedMentions(everyone=False, users=False, roles=[role] if role else False)
        try:
            message = await channel.send(text, allowed_mentions=mentions)
        except discord.HTTPException as exc:
            log.warning("Erinnerung nicht postbar: %s", exc)
            return
        fresh = await db.get_vote(v["id"]) or v
        await db.update_vote(v["id"], reminder_id=message.id,
                             reminder_ids=_dump_refs(reminder_refs(fresh) + [(channel.id, message.id)]))

    async def delete_reminders(self, guild: discord.Guild, v: dict, config: Optional[Dict[str, str]] = None) -> bool:
        """Paket 6.2: alle Erinnerungsnachrichten einer Abstimmung löschen (beim Ende/Abbruch, jede Art). Was nicht
        löschbar ist (Kanal weg, Fehler), bleibt gespeichert und wird beim nächsten Takt erneut versucht."""
        refs = reminder_refs(v)
        if not refs:
            return True
        current = self.vote_channel(guild, v, config or await db.get_config(guild.id))
        left = []
        for cid, mid in refs:
            channel = guild.get_channel_or_thread(cid) if cid else current
            if channel is None:
                left.append((cid, mid))
                continue
            try:
                await channel.get_partial_message(mid).delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                log.warning("Erinnerung %s der Abstimmung %s nicht löschbar: %s", mid, v["id"], exc)
                left.append((cid, mid))
        await db.update_vote(v["id"], reminder_ids=_dump_refs(left), reminder_id=left[-1][1] if left else None)
        return not left

    async def check_seats(self, guild: discord.Guild, v: dict) -> List[str]:
        """Sitzwechsel seit dem letzten Stand: Senat - wer den Sitz verliert, dessen Stimme fällt weg; Admirale - die
        Stimme bleibt bei der Allianz. Meldung im Admin-Kanal, Vermerk für das Archiv (nie die Wahl)."""
        before = json.loads(v["seats"])
        voters = self.opts(v)["voters"]
        if voters == "everyone":                            # Basis bleibt der Stand beim Start (+ spätere Wähler)
            return []
        after = await self.seats_for(guild, self.opts(v), json.loads(v["alliances"]), since=v["start_at"])
        lost, gained = vt.seat_changes(before, after)
        if not lost and not gained:
            return []
        lines = []
        for k, val in lost:
            if voters in ("senate", "role"):
                dropped = await db.drop_ballot(v["id"], k)
                lines.append(t(f"vote_seat_lost_{voters}", user=f"<@{k}>", tag=val) +
                             (t("vote_seat_dropped") if dropped else ""))
            else:
                lines.append(t("vote_seat_admiral_lost", user=f"<@{val}>", tag=k))
        for k, val in gained:
            lines.append(t(f"vote_seat_gained_{voters}", user=f"<@{k}>", tag=val) if voters in ("senate", "role")
                         else t("vote_seat_admiral_gained", user=f"<@{val}>", tag=k))
        stamp = _date(time.time())
        changes = json.loads(v["seat_changes"]) + [f"{stamp} {line}" for line in lines]
        await db.update_vote(v["id"], seats=json.dumps(after), seat_changes=json.dumps(changes))
        await self._admin(guild, logs.embed(t("votelog_t_seats"), logs.ORANGE, [
            (t("votelog_f_vote"), f"{vt.vote_ref(v['id'])} {plain(v['title'])}", False), (t("votelog_f_changes"), "\n".join(lines), False)]))
        await self.refresh_vote(guild, await db.get_vote(v["id"]))
        return lines

    async def end_vote(self, guild: discord.Guild, v: dict):
        o = self.opts(v)
        key = await self._key(guild) if o["mode"] == "secret" else None
        if o["mode"] == "secret" and (key is None or vt.key_check(key) != v["key_check"]):
            if v["status"] == "running":
                await db.update_vote(v["id"], status="blocked")
                await self._admin(guild, logs.embed(t("votelog_t_key_missing"), logs.RED, [
                    (t("votelog_f_vote"), f"{vt.vote_ref(v['id'])} {plain(v['title'])}", False)], t("vote_key_mismatch")))
            return
        await self.check_seats(guild, v)
        async with self._seat_lock:
            v = await db.get_vote(v["id"])
            seats = json.loads(v["seats"])
            options = json.loads(v["options"])
            counts, voters = [0] * len(options), []
            for b in await db.ballots(v["id"]):
                if b["owner"] not in seats:          # Sitz verloren (Senat) bzw. Allianz nicht mehr dabei
                    continue
                choice = self.choice_of(key, v, b["owner"], b["sealed"])
                counts[choice] += 1
                # offen: die Wahl gehört zum Ergebnis; geheim: nur wer abgestimmt hat
                voters.append([b["voter_id"], b["tag"]] + ([choice] if o["mode"] == "open" else []))
            result = vt.outcome(counts, options, vt.eligible_at_end(o["voters"], seats), bool(v["runoff_of"]),
                                quorum=bool(o.get("quorum")))
            result |= {"counts": counts, "voters": voters}
            if not await db.finish_vote(v["id"], "done", json.dumps(result)):
                return
            v = await db.get_vote(v["id"])
        await self.delete_reminders(guild, v)
        v = await db.get_vote(v["id"])
        await self.refresh_vote(guild, v)
        p = await db.get_proposal(v["proposal_id"])
        applied = None
        rules_cog = self.bot.get_cog("RulesCog")
        if p["rule_change"] and result["tag"] == vt.TAG_PASSED and rules_cog is not None:
            change = json.loads(p["rule_change"])
            ok, text = await rules_cog.apply_vote(guild, change, p["title"], p["id"])
            applied = (ok, text, change["ruleset"])
            result["rules"] = {"ok": ok, "text": text}
            await db.update_vote(v["id"], result=json.dumps(result))
        thread = await self.archive(guild, p, v, result, result["tag"])
        if thread is not None:
            await db.update_vote(v["id"], archive_id=thread.id)
            await db.update_proposal(p["id"], archive_id=thread.id)
        link = thread.jump_url if thread else "–"
        if self.sheet:
            await self.sheet.queue(sheets.VOTES, [
                _date(v["end_at"]), KIND_LABEL[v["kind"]], v["title"] + (t("vote_runoff_suffix") if v["runoff_of"]
                                                                              else ""),
                self._result_text(result, options), f"{result['total']}/{result['eligible']} "
                                                    f"({round(100 * result['participation'])} %)", link])
        title = v["title"] + (t("vote_runoff_suffix") if v["runoff_of"] else "")
        await self.notes(guild, v["kind"], "result", title=title, result=vt.result_key(result, options), link=link)
        if applied is not None:
            ok, text, ruleset = applied
            from bot401 import rules as rl
            if ok:
                await self.notes(guild, v["kind"], "rules", title=v["title"], ruleset=rl.RULESETS[ruleset][0],
                                 link=await rules_cog.channel_link(guild, ruleset))
            else:
                await self._admin(guild, logs.embed(t("votelog_t_rules_failed"), logs.RED, [
                    (t("votelog_f_vote"), f"{vt.prop_ref(p['id'])} {plain(v['title'])}", False),
                    (t("votelog_f_reason"), text[:1000], False)], t("vote_rules_failed_hint", link=link)))
        if result.get("tie") and not result.get("runoff") and (v["runoff_of"] or v["kind"] == "admin"):
            again = bool(v["runoff_of"])
            await self._admin(guild, logs.embed(t("votelog_t_tie" if again else "votelog_t_admin_tie"), logs.ORANGE, [
                (t("votelog_f_vote"), f"{vt.prop_ref(p['id'])} {plain(v['title'])}", False)],
                t("vote_tie_admins" if again else "vote_tie_admin", link=link)))
        if result.get("runoff"):
            new = await self.start_vote(guild, p, [options[i] for i in result["runoff"]], runoff_of=v["id"],
                                        settings=json.loads(v["settings"]) if v.get("settings") else None)
            if new is not None:
                return
        await db.update_proposal(p["id"], status="done", closed_at=time.time())
        await self.refresh_card(guild, p["id"])
        await self.refresh_rounds(guild, p["id"])
        if v.get("draft_restart_id") and (draft_cog := self.bot.get_cog("DraftCog")) is not None:
            try:
                draft_cog.schedule_restart_vote(guild, await db.get_vote(v["id"]) or v)
            except Exception:  # noqa: BLE001 - DraftCog.deadlines / Recovery holt nach
                log.exception("Neustart-Abstimmung %s konnte nicht an DraftCog übergeben werden", v["id"])

    # ---------- Archiv, Notizen, Admin-Kanal ----------
    async def archive(self, guild: discord.Guild, p: dict, v: Optional[dict], result: Optional[dict],
                      tag_name: str) -> Optional[discord.Thread]:
        forum = _channel(guild, await db.get_config(guild.id), "vote_archive")
        if not isinstance(forum, discord.ForumChannel):
            return None
        wanted = [vt.TAG_KIND[p["kind"]], tag_name] + ([vt.TAG_RUNOFF] if v and v["runoff_of"] else [])
        tags = await self._tags(forum, wanted)
        when = v["end_at"] if v else time.time()
        name = f"{_date(when)} - [{vt.TAG_KIND[p['kind']]}] {p['title']}" + \
            (t("vote_runoff_suffix") if v and v["runoff_of"] else "")
        parts = chunks(await self.archive_lines(guild, p, v, result))
        try:
            created = await forum.create_thread(name=name[:100], content=parts[0], applied_tags=tags,
                                                allowed_mentions=NONE)
            for part in parts[1:]:
                await created.thread.send(part, allowed_mentions=NONE)
            return created.thread
        except discord.HTTPException as exc:
            log.warning("Archiv-Beitrag nicht anlegbar: %s", exc)
            await self._admin(guild, logs.embed(t("votelog_t_archive_failed"), logs.RED, [
                (t("votelog_f_vote"), plain(p["title"]), False), (t("votelog_f_reason"), str(exc)[:500], False)]))
            return None

    async def _tags(self, forum: discord.ForumChannel, names: List[str]) -> List[discord.ForumTag]:
        """Tags nach Namen; fehlende legt der Bot an (Senate, Admiral, Run-off neben den vorhandenen)."""
        have = {tag.name.casefold(): tag for tag in forum.available_tags}
        missing = [n for n in names if n.casefold() not in have]
        if missing and len(forum.available_tags) + len(missing) <= 20:
            try:
                for n in missing:
                    await forum.create_tag(name=n, reason="401-Bot: vote archive")
                forum = await forum.guild.fetch_channel(forum.id)
                have = {tag.name.casefold(): tag for tag in forum.available_tags}
            except discord.HTTPException as exc:
                log.warning("Archiv-Tags nicht anlegbar: %s", exc)
        return [have[n.casefold()] for n in names if n.casefold() in have][:5]

    async def who(self, guild: discord.Guild, user_id, tag: Optional[str] = None) -> str:
        """Archiv-Eintrag für eine Person: Erwähnung (ohne Ping, siehe NONE) + fester Server-Name von jetzt.

        Der Server-Name enthält meist schon "[TAG]"; der Tag der Stimme/Unterstützung wird nur angehängt, wenn er
        dort fehlt (z.B. Allianzwechsel). Wer nicht mehr auf dem Server ist: globaler Discord-Name, sonst nur die
        Erwähnung."""
        name = None
        member = guild.get_member(int(user_id)) if hasattr(guild, "get_member") else None
        if member is not None and isinstance(getattr(member, "display_name", None), str):
            name = member.display_name
        if name is None:
            try:
                user = self.bot.get_user(int(user_id)) or await self.bot.fetch_user(int(user_id))
                name = getattr(user, "global_name", None) or getattr(user, "name", None)
            except Exception:                                  # Nutzer gelöscht/unbekannt oder Discord nicht erreichbar
                name = None
            if not isinstance(name, str):
                name = None
        text = f"<@{user_id}>" + (f" ({plain(name)})" if name else "")
        if tag and (not name or f"[{tag}]".casefold() not in name.casefold()):
            text += f" [{tag}]"
        return text

    async def who_list(self, guild: discord.Guild, people: List[tuple]) -> List[str]:
        return [await self.who(guild, uid, tag) for uid, tag in people]

    async def archive_lines(self, guild: discord.Guild, p: dict, v: Optional[dict], result: Optional[dict]) -> List[str]:
        if p["kind"] == "admin":
            o = self.opts(v) if v else {}
            lines = [t("arch_admin", author=await self.who(guild, p["author_id"]), date=_date(p["created_at"]),
                       mode=t(f"vote_mode_{o.get('mode', 'secret')}"),
                       quorum=t("vote_quorum_on") if o.get("quorum") else t("vote_quorum_off"))]
        else:
            lines = [t("arch_proposal", author=await self.who(guild, p["author_id"], p["author_tag"]),
                       date=_date(p["created_at"]))]
        lines.append("🆔 " + " · ".join([vt.prop_ref(p["id"])] + ([vt.vote_ref(v["id"])] if v else [])))
        if p["roe"]:
            lines.append(t("arch_roe"))
        lines += ["", t("arch_text")] + [f"> {line}" if line else ">" for line in plain(p["text"]).splitlines()]
        review = json.loads(p["review"]) if p.get("review") else None
        if review:
            original = review.get("original") or {}
            if review.get("ai") and original.get("text"):
                lines += ["", t("arch_original", title=plain(original.get("title", "")))] + \
                         [f"> {line}" if line else ">" for line in plain(original["text"])[:1500].splitlines()]
            if review.get("rule_change"):
                lines += ["", t("prop_card_rule", rules=pr.rule_hint(review))]
            if review.get("notes"):
                lines += ["", t("vote_card_ai_notes")] + [f"- {plain(n)}" for n in review["notes"]]
        options = json.loads(v["options"]) if v else json.loads(p["options"])
        lines += ["", t("arch_options") + " " + " · ".join(plain(o) for o in options)]
        if p.get("rule_change"):
            from bot401.cogs.rules import RulesCog
            from bot401 import rules as rl
            change = json.loads(p["rule_change"])
            lines += ["", f"**📜 {rl.summary(change)}** - " +
                      (t("vote_wording_ai") if change.get("ai") else t("vote_wording_author")),
                      RulesCog.diff_block(change, 1700)]
        history = json.loads(p["history"])
        if history:
            lines += ["", t("arch_edits", n=len(history))]
            for h in history:
                lines.append(f"- {_date(h['at'])}: **{plain(h['title'])}** - {plain(h['text'])[:300]}")
        support = await db.support(p["id"])
        if p["kind"] != "admin":
            for side, key in (("for", "arch_support_pro"), ("against", "arch_support_contra")):
                lines += ["", t(key)] + (await self.who_list(guild, [
                    (s["user_id"], s["tag"]) for s in support if s["side"] == side and s.get("valid", 1)]) or ["–"])
            dropped = [s for s in support if not s.get("valid", 1)]
            if dropped:
                lines += ["", t("arch_support_dropped")] + \
                    await self.who_list(guild, [(s["user_id"], s["tag"]) for s in dropped])
        if v is None:
            lines += ["", t(f"arch_closed_{p['status']}", note=p["note"] or "")]
            if p.get("note") and p["status"] != "cancelled":
                lines.append(f"⚠️ {p['note']}")
            return lines
        o = self.opts(v)
        who = f"<@&{o.get('role')}>" if o["voters"] == "role" else t("vote_voters_everyone") \
            if o["voters"] == "everyone" else ", ".join(f"[{a}]" for a in json.loads(v["alliances"])) or "–"
        lines += ["", t("arch_vote", start=_date(v["start_at"]), end=_date(v["end_at"]), alliances=who)]
        if v["runoff_of"]:
            lines.append(t("arch_runoff"))
        if result is not None:
            total = result["total"]
            lines += ["", t("arch_result", result=self._result_text(result, options),
                            n=total, of=result["eligible"], pct=round(100 * result["participation"]))]
            lines += [f"{plain(o)}: `{vt.bar(c, total)}` {c}" for o, c in zip(options, result["counts"])]
            if o["mode"] == "open":
                for i, opt in enumerate(options):
                    lines += ["", t("arch_open_choice", option=plain(opt))] + (await self.who_list(guild, [
                        (x[0], x[1]) for x in result["voters"] if len(x) > 2 and x[2] == i]) or ["–"])
            else:
                lines += ["", t("arch_voters")] + \
                    (await self.who_list(guild, [(x[0], x[1]) for x in result["voters"]]) or ["–"])
            if result.get("rules"):
                lines += ["", ("📜 " if result["rules"]["ok"] else "⚠️ ") + result["rules"]["text"]]
        else:
            lines += ["", t("arch_cancelled", note=p["note"] or "")]
        changes = json.loads(v["seat_changes"])
        if changes:
            lines += ["", t("arch_seats")] + [f"- {c}" for c in changes]
        return lines

    async def notes(self, guild: discord.Guild, kind: str, event: str, **values):
        """Notiz in alle zugeordneten Diskussionskanäle, jeweils in deren Sprache (Titel im Wortlaut des Urhebers)."""
        config = await db.get_config(guild.id)
        targets = json.loads(config.get(st.vote_notes_key(kind)) or "{}")
        for channel_id, lang in targets.items():
            channel = guild.get_channel(int(channel_id))
            if channel is None:
                continue
            local = dict(values)
            if "result" in local:
                key, extra = local.pop("result")
                local["result"] = vt.result_word(key, lang, **extra)
            text = vt.note(event, lang, kind=kind, **{k: plain(x) if k == "title" else x for k, x in local.items()})
            try:
                await channel.send(text, allowed_mentions=NONE)
            except discord.HTTPException as exc:
                log.warning("Notiz in %s nicht postbar: %s", channel_id, exc)

    async def step_failed(self, guild: discord.Guild, what: str, item_id: int, title: str, exc: Exception):
        """Ein Schritt im Zeitplan ist gescheitert: ins Log, und höchstens stündlich je Eintrag an die Admins."""
        log.error("Abstimmungsschritt %s #%s gescheitert", what, item_id, exc_info=exc)
        now = time.time()
        if now - self._error_notice.get((what, item_id), 0) < ERROR_NOTICE_GAP:
            return
        self._error_notice[(what, item_id)] = now
        await self._admin(guild, logs.embed(t(f"votelog_t_failed_{what}"), logs.RED, [
            (t("votelog_f_vote"), f"{(vt.vote_ref if what == 'vote' else vt.prop_ref)(item_id)} {plain(title)}", False),
            (t("votelog_f_reason"), f"{type(exc).__name__}: {exc}"[:1000], False)], t("vote_step_failed_hint")))

    async def _admin(self, guild: discord.Guild, entry: discord.Embed):
        channel = admin_channel(guild, await db.get_config(guild.id))
        if channel is not None:
            try:
                await channel.send(embed=entry, allowed_mentions=NONE)
            except discord.HTTPException as exc:
                log.warning("Admin-Kanal nicht beschreibbar: %s", exc)

    # ---------- /votes (Admins) ----------
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return False
        return True

    async def open_admin_menu(self, interaction: discord.Interaction):
        """Menü für eine Admin-Abstimmung (Button im Admin-Kanal oder /votes start)."""
        if interaction.guild is None or not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        menu = AdminVoteMenu(self, interaction.user.id)
        await interaction.response.send_message(embed=menu.embed(), view=menu, ephemeral=True)

    # ---------- Kanalwechsel (Paket 7) ----------
    async def _move_reminders(self, guild: discord.Guild, v: dict, old_id: Optional[int]) -> bool:
        """Erinnerungen einer Abstimmung aus dem alten Kanal in die Aufräumliste; True, wenn welche da waren."""
        refs = reminder_refs(v)
        if not refs or old_id is None:
            return False
        moved = [(cid, mid) for cid, mid in refs if cid in (None, old_id)]
        for _cid, mid in moved:
            await db.add_cleanup(guild.id, old_id, mid, "reminder")
        left = [r for r in refs if r not in moved]
        await db.update_vote(v["id"], reminder_ids=_dump_refs(left), reminder_id=left[-1][1] if left else None)
        return bool(moved)

    async def move_cards(self, guild: discord.Guild, key: str, old_id: Optional[int], new_id: int) -> int:
        """Paket 7: nach /setup channels die Karten aus dem alten Kanal in den neuen holen - neue Karte posten,
        speichern, alte in die Aufräumliste (gelöscht wird erst danach). Vorschläge (offen oder noch angezeigt),
        Abstimmungen samt Erinnerungen (neu gepostet mit Ping) und Admin-Abstimmungen mit diesem Kanal. -> Anzahl."""
        moved, now = 0, time.time()
        prop_kind = {chans[0]: kind for kind, chans in CHANNELS.items()}.get(key)
        vote_kind = {chans[1]: kind for kind, chans in CHANNELS.items()}.get(key)
        if prop_kind:
            for p in await db.proposals(guild.id):
                if p["kind"] != prop_kind or not p["message_id"]:
                    continue
                if p["status"] not in OPEN_PROPOSAL and not (p.get("closed_at") and now - p["closed_at"] < vt.CARD_KEEP):
                    continue
                async with self._card_lock("prop", p["id"]):
                    old_mid = p["message_id"]
                    if await self._repost_card_locked(guild, p["id"], expected_mid=old_mid,
                                                     delete_old=not old_id) is not None:
                        if old_id:
                            await db.add_cleanup(guild.id, old_id, old_mid, "proposal")
                        moved += 1
        candidates = []
        for v in await db.votes(guild.id):
            if not v["message_id"] and not reminder_refs(v):
                continue
            if vote_kind and v["kind"] == vote_kind:
                candidates.append(v)
            elif v["kind"] == "admin" and old_id and int(self.opts(v).get("channel") or 0) == old_id:
                settings = dict(self.opts(v), channel=new_id)
                await db.update_vote(v["id"], settings=json.dumps(settings))
                candidates.append(await db.get_vote(v["id"]))
        for v in candidates:
            had = await self._move_reminders(guild, v, old_id)
            if v["message_id"]:
                async with self._card_lock("vote", v["id"]):
                    old_mid = v["message_id"]
                    if await self._repost_vote_locked(guild, v["id"], expected_mid=old_mid,
                                                         delete_old=not old_id) is not None:
                        if old_id:
                            await db.add_cleanup(guild.id, old_id, old_mid, "vote")
                        moved += 1
            if had and v["status"] == "running":
                await self.remind(guild, await db.get_vote(v["id"]))
        return moved

    # ---------- Warteschleife (Paket 9) ----------
    async def blockers_for(self, guild: discord.Guild, p: dict) -> dict:
        _types, settings = await db.load_config_sheet()
        return vt.start_blockers(p["kind"], bool(p["roe"]), await db.votes(guild.id), time.time(),
                                 settings.get("vote_gap_days", vt.GAP_DAYS))

    async def queued(self, guild_id: int) -> List[dict]:
        return sorted((p for p in await db.proposals(guild_id, status="queued") if p["kind"] in vt.KINDS),
                      key=lambda p: p["requested_at"] or 0)

    def _why(self, b: dict) -> str:
        if b["running"]:
            return t("vote_queue_why_running")
        if b["roe_running"]:
            return t("vote_queue_why_roe_running")
        parts = []
        if b["gap_until"]:
            parts.append(t("vote_queue_why_gap", when=_ts(b["gap_until"], "R")))
        if b["roe_until"]:
            parts.append(t("vote_queue_why_roe", when=_ts(b["roe_until"], "R")))
        return " · ".join(parts) or t("vote_queue_why_ready")

    async def open_queue(self, interaction: discord.Interaction):
        """Knopf „Vote queue“ im Admin-Panel: wartende Vorschläge mit Zeitpunkt und Grund, „Start now“ je Vorschlag."""
        if interaction.guild is None or not is_admin(interaction.user, await db.get_config(interaction.guild_id)):
            await interaction.response.send_message(t("admin_only"), ephemeral=True)
            return
        queued = await self.queued(interaction.guild_id)
        e = discord.Embed(title=t("vote_queue_title"), color=discord.Color.dark_gold())
        if not queued:
            e.description = t("vote_queue_empty")
        else:
            lines = []
            ready: Dict[str, str] = {}            # Review R17 N3: je Kammer startet nur der erste bereite Vorschlag
            for p in queued:
                b = await self.blockers_for(interaction.guild, p)
                why = self._why(b)
                when = p["queued_until"] or (None if b["running"] or b["roe_running"] else time.time())
                when_txt = f"{_ts(when, 'F')} ({_ts(when, 'R')})" if when else t("vote_queue_after_running")
                if p["kind"] in ready:
                    when_txt, why = t("vote_queue_after_prev", ref=ready[p["kind"]]), t("vote_queue_why_ahead",
                                                                                      ref=ready[p["kind"]])
                elif why == t("vote_queue_why_ready"):
                    ready[p["kind"]] = vt.prop_ref(p["id"])
                lines.append(t("vote_queue_line", ref=vt.prop_ref(p["id"]), kind=KIND_LABEL.get(p["kind"], p["kind"]),
                               title=plain(p["title"])[:120], roe=" · RoE" if p["roe"] else "", when=when_txt, why=why))
            e.description = fit_lines(lines, 4000)
            e.set_footer(text=t("vote_queue_footer"))
        await interaction.response.send_message(embed=e, view=QueueView(self, interaction.user.id, queued),
                                                ephemeral=True)

    async def queue_start_prompt(self, interaction: discord.Interaction, pid: int):
        p = await db.get_proposal(pid)
        if p is None or p["guild_id"] != interaction.guild_id or p["status"] != "queued":
            await interaction.response.send_message(t("vote_queue_gone"), ephemeral=True)
            return
        b = await self.blockers_for(interaction.guild, p)
        if b["running"] or b["roe_running"]:
            await interaction.response.send_message(self._why(b) + "\n" + t("vote_queue_cannot"), ephemeral=True)
            return
        if b["roe_until"]:
            await interaction.response.send_modal(RoeOverrideModal(self, pid))
            return
        text = t("vote_queue_confirm", ref=vt.prop_ref(pid), title=plain(p["title"])[:200],
                 skip=t("vote_queue_skip_gap", when=_ts(b["gap_until"], "F")) if b["gap_until"] else "")
        await interaction.response.send_message(text, view=QueueConfirm(self, interaction.user.id, pid), ephemeral=True)

    async def start_queued_now(self, interaction: discord.Interaction, pid: int, reason: Optional[str] = None):
        guild = interaction.guild
        p = await db.get_proposal(pid)
        if p is None or p["guild_id"] != guild.id or p["status"] != "queued":
            await interaction.response.edit_message(content=t("vote_queue_gone"), embed=None, view=None)
            return
        b = await self.blockers_for(guild, p)
        if b["running"] or b["roe_running"]:              # inzwischen gestartet: nie zwei in einer Kammer
            await interaction.response.edit_message(content=self._why(b) + "\n" + t("vote_queue_cannot"), view=None)
            return
        if b["roe_until"] and not reason:                 # Sperre erst jetzt aktiv: Begründung nachholen
            await interaction.response.send_modal(RoeOverrideModal(self, pid))
            return
        await interaction.response.edit_message(content=t("vote_queue_working"), embed=None, view=None)
        async with self._queue_lock:                      # Review R17: nicht parallel zum Minutentakt/zweiten Admin
            p = await db.get_proposal(pid)
            if p is None or p["status"] != "queued":
                await interaction.edit_original_response(content=t("vote_queue_gone"))
                return
            b2 = await self.blockers_for(guild, p)
            if b2["running"] or b2["roe_running"]:
                await interaction.edit_original_response(content=self._why(b2) + "\n" + t("vote_queue_cannot"))
                return
            try:
                vid = await self.start_vote(guild, p)
            except Exception as exc:  # noqa: BLE001
                await self.step_failed(guild, "proposal", p["id"], p["title"], exc)
                vid = None
        if vid is None:
            await interaction.edit_original_response(content=t("vote_queue_failed"))
            return
        fields = [(t("votelog_f_vote"), f"{vt.vote_ref(vid)} {plain(p['title'])}"[:1024], False),
                  (t("rolelog_f_by"), interaction.user.mention, True)]
        if b["gap_until"]:
            fields.append((t("vote_queue_f_gap"), _ts(b["gap_until"]), True))
        if b["roe_until"]:
            fields += [(t("vote_queue_f_roe"), _ts(b["roe_until"]), True), (t("rules_f_reason"), plain(reason), False)]
        title = t("votelog_t_roe_overridden") if b["roe_until"] else t("votelog_t_queue_started")
        await self._admin(guild, logs.embed(title, logs.ORANGE if b["roe_until"] else logs.BLUE, fields))
        await interaction.edit_original_response(content=t("vote_queue_started", ref=vt.vote_ref(vid)))

    async def admin_vote_problem(self, guild: discord.Guild, o: dict) -> str:
        """Warum die Admin-Abstimmung so nicht starten kann ("" = passt)."""
        if o["voters"] == "role" and not o.get("role"):
            return t("vote_menu_need_role")
        channel = guild.get_channel(int(o.get("channel") or 0))
        if channel is None:
            return t("vote_menu_need_channel")
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return t("vote_menu_no_access", channel=channel.mention)
        if o["mode"] == "secret" and vt.load_key() is None:
            return t("vote_menu_no_key")
        if o["voters"] == "everyone" and not guild.chunked:
            return t("vote_menu_cache_incomplete")
        eligible = await self.eligible(guild) if o["voters"] not in NO_ALLIANCES else []
        if not await self.seats_for(guild, o, eligible):
            return t("vote_menu_nobody")
        return ""

    async def start_admin_vote(self, interaction: discord.Interaction, o: dict, title: str, text: str,
                               options_raw: str, menu: Optional[AdminVoteMenu] = None):
        try:
            options = vt.parse_options(options_raw)
        except ValueError as exc:
            await interaction.response.send_message(t(f"vote_options_{exc}"), ephemeral=True)
            return
        if not title or not text:
            await interaction.response.send_message(t("vote_empty"), ephemeral=True)
            return
        if not 3600 <= int(o.get("duration") or 0) <= ADMIN_MAX_DAYS * vt.DAY:
            await interaction.response.send_message(t("vote_menu_bad_duration"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, user = interaction.guild, interaction.user
        problem = await self.admin_vote_problem(guild, o)
        if problem:
            await interaction.followup.send(problem, ephemeral=True)
            return
        pid = await db.create_proposal(guild.id, "admin", user.id, "Admin", title, text, json.dumps(options), False)
        p = await db.get_proposal(pid)
        vid = await self.start_vote(guild, p, settings=o)
        if vid is None:
            await db.update_proposal(pid, status="cancelled")
            await interaction.followup.send(t("vote_menu_failed"), ephemeral=True)
            return
        v = await db.get_vote(vid)
        channel = guild.get_channel(int(o["channel"]))
        link = channel.get_partial_message(v["message_id"]).jump_url
        if menu is not None:
            menu.stop()
        await interaction.followup.send(t("vote_admin_started", link=link, end=_ts(v["end_at"]), id=vt.vote_ref(vid)),
                                        ephemeral=True)
        who = f"<@&{o['role']}>" if o["voters"] == "role" else t(f"vote_voters_{o['voters']}")
        await self._admin(guild, logs.embed(t("votelog_t_admin_started"), logs.BLUE, [
            (t("votelog_f_vote"), f"{vt.prop_ref(pid)} {plain(title)}", False),
            (t("vote_menu_mode"), t(f"vote_mode_{o['mode']}"), True),
            (t("vote_menu_voters"), who, True),
            (t("vote_f_quorum"), t("vote_quorum_on") if o.get("quorum") else t("vote_quorum_off"), True),
            (t("vote_f_ends"), _ts(v["end_at"]), True),
            (t("rolelog_f_by"), user.mention, True)], link))

    async def start_draft_restart_vote(self, guild: discord.Guild, actor: discord.abc.User, draft_id: int,
                                       title: str, text: str, duration: int, quorum: bool, mode: str = "secret"
                                       ) -> Tuple[Optional[int], str, Optional[str]]:
        """Startet eine Senats-Abstimmung (Yes/No, geheim oder offen) über den Neustart eines Drafts.
        -> (vote_id, link, error_text)."""
        if not title or not text:
            return None, "", t("vote_empty")
        if not 3600 <= int(duration or 0) <= ADMIN_MAX_DAYS * vt.DAY:
            return None, "", t("vote_menu_bad_duration")
        chosen_mode = mode if mode in ("secret", "open") else "secret"
        config = await db.get_config(guild.id)
        channel = _channel(guild, config, CHANNELS["senate"][1])
        if channel is None:
            return None, "", t("draft_restart_no_channel")
        o = {"mode": chosen_mode, "voters": "senate", "role": None, "channel": channel.id,
             "duration": int(duration), "quorum": bool(quorum)}
        problem = await self.admin_vote_problem(guild, o)
        if problem:
            return None, "", problem
        options = ["Yes", "No"]
        pid = await db.create_proposal(guild.id, "admin", actor.id, "Admin", title, text, json.dumps(options), False)
        p = await db.get_proposal(pid)
        vid = await self.start_vote(guild, p, settings=o)
        if vid is None:
            await db.update_proposal(pid, status="cancelled")
            return None, "", t("vote_menu_failed")
        await db.update_vote(vid, draft_restart_id=draft_id)
        v = await db.get_vote(vid)
        link = channel.get_partial_message(v["message_id"]).jump_url if v and v["message_id"] else "–"
        await self._admin(guild, logs.embed(t("votelog_t_admin_started"), logs.BLUE, [
            (t("votelog_f_vote"), f"{vt.prop_ref(pid)} {plain(title)}", False),
            (t("vote_menu_mode"), t(f"vote_mode_{chosen_mode}"), True),
            (t("vote_menu_voters"), t("vote_voters_senate"), True),
            (t("vote_f_quorum"), t("vote_quorum_on") if quorum else t("vote_quorum_off"), True),
            (t("vote_f_ends"), _ts(v["end_at"]), True),
            (t("rolelog_f_by"), actor.mention, True)], link))
        return vid, link, None

    @app_commands.command(name="start", description="Start a vote: open or secret, with a menu (admins)")
    async def start(self, interaction: discord.Interaction):
        await self.open_admin_menu(interaction)

    @app_commands.command(name="repost", description="Post the card of a proposal or vote again, e.g. after it was "
                                                     "deleted (admins)")
    @app_commands.rename(item="id")
    @app_commands.describe(item="PROP-0001 or VOTE-0001 (footer of the card); a plain number is a proposal")
    async def repost(self, interaction: discord.Interaction, item: str):
        guild = interaction.guild
        if vt.parse_ref(item) is None:
            await interaction.response.send_message(t("vote_ref_invalid"), ephemeral=True)
            return
        p, v = await self._by_ref(guild, item)
        ref = vt.vote_ref(v["id"]) if v is not None else vt.prop_ref(p["id"]) if p is not None else item
        if p is not None and v is None and p["kind"] not in CHANNELS:
            await interaction.response.send_message(t("vote_repost_admin", id=ref), ephemeral=True)
            return
        # nur, solange die Karte im Kanal stehen soll (offen, Admin dauerhaft, oder bis CARD_KEEP nach dem Abschluss)
        # Admin-Abstimmungen: bis CARD_KEEP nach ihrem Ende (Paket 6.1, danach ist die Karte bewusst entfernt)
        if p is not None and p["kind"] == "admin":
            ended = (v.get("closed_at") or v["end_at"]) if v is not None and v["status"] in ("done", "cancelled") \
                else None
            recent = ended is None or time.time() - ended < vt.CARD_KEEP
        else:
            recent = p is not None and (p["status"] in OPEN_PROPOSAL or not p.get("closed_at") or
                                        time.time() - p["closed_at"] < vt.CARD_KEEP)
        if not recent or (v is not None and v["status"] not in ("running", "done", "blocked")):
            await interaction.response.send_message(t("vote_repost_none", id=ref), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        message = await (self.repost_vote(guild, v) if v is not None else self.repost_card(guild, p))
        if message is None:
            await interaction.followup.send(t("vote_repost_none", id=ref), ephemeral=True)
            return
        await self._admin(guild, logs.embed(t("votelog_t_reposted"), logs.BLUE, [
            (t("votelog_f_vote"), f"{ref} {plain((v or p)['title'])}", False),
            (t("rolelog_f_by"), interaction.user.mention, True)], message.jump_url))
        await interaction.followup.send(t("vote_repost_done", id=ref, link=message.jump_url), ephemeral=True)

    async def _by_ref(self, guild: discord.Guild, text: str) -> Tuple[Optional[dict], Optional[dict]]:
        """(Vorschlag, Abstimmung) zu PROP-/VOTE-Nummer oder Zahl; Abstimmung nur bei VOTE-Nummer."""
        ref = vt.parse_ref(text)
        if ref is None:
            return None, None
        if ref[0] == "vote":
            v = await db.get_vote(ref[1])
            if v is None or v["guild_id"] != guild.id:
                return None, None
            return await db.get_proposal(v["proposal_id"]), v
        p = await db.get_proposal(ref[1])
        return (p, None) if p is not None and p["guild_id"] == guild.id else (None, None)

    @app_commands.command(name="cancel", description="Cancel a proposal or a running vote (admins)")
    @app_commands.rename(item="id")
    @app_commands.describe(item="PROP-0001 or VOTE-0001 (footer of the card); a plain number is a proposal")
    async def cancel(self, interaction: discord.Interaction, item: str):
        guild = interaction.guild
        if vt.parse_ref(item) is None:
            await interaction.response.send_message(t("vote_ref_invalid"), ephemeral=True)
            return
        p, v_ref = await self._by_ref(guild, item)
        if p is None or p["guild_id"] != guild.id or p["status"] not in ("discussion", "queued", "voting"):
            await interaction.response.send_message(t("vote_cancel_none"), ephemeral=True)
            return
        if v_ref is not None and (v_ref["status"] not in ("running", "blocked") or v_ref["id"] != p["vote_id"]):
            await interaction.response.send_message(t("vote_cancel_none"), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        cancelled_v = None
        if p["status"] != "voting":
            await self.close_proposal(guild, p, "cancelled", interaction.user)
        else:
            v = await db.get_vote(p["vote_id"])
            await db.update_proposal(p["id"], note=t("vote_note_cancelled", user=interaction.user.mention))
            if not await db.finish_vote(v["id"], "cancelled", "null"):
                await interaction.followup.send(t("vote_cancel_none"), ephemeral=True)
                return
            await self.delete_reminders(guild, await db.get_vote(v["id"]))
            v = await db.get_vote(v["id"])
            cancelled_v = v
            channel = self.vote_channel(guild, v, await db.get_config(guild.id))
            if channel and v["message_id"]:
                e = discord.Embed(title=t("vote_card_title", title=plain(v["title"]))[:256], color=discord.Color.dark_grey(),
                                  description=t("vote_cancelled_message", user=interaction.user.mention))
                try:
                    await channel.get_partial_message(v["message_id"]).edit(embed=e, view=None)
                except discord.HTTPException:
                    pass
            p = await db.get_proposal(p["id"])
            thread = await self.archive(guild, p, v, None, vt.TAG_WITHDRAWN)
            await db.update_proposal(p["id"], status="cancelled", archive_id=thread.id if thread else None,
                                     closed_at=time.time())
            await self.refresh_card(guild, p["id"])
            await self.refresh_rounds(guild, p["id"])
            await self.notes(guild, p["kind"], "result", title=p["title"], result=("cancelled", {}),
                             link=thread.jump_url if thread else "–")
        ref = vt.vote_ref(cancelled_v["id"]) if p["kind"] == "admin" and cancelled_v is not None else vt.prop_ref(p["id"])
        await self._admin(guild, logs.embed(t("votelog_t_cancelled"), logs.ORANGE, [
            (t("votelog_f_vote"), f"{ref} {plain(p['title'])}", False),
            (t("rolelog_f_by"), interaction.user.mention, True)]))
        await interaction.followup.send(t("vote_cancel_done", id=ref), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(VotesCog(bot))
