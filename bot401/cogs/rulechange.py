"""
401-Bot - Regeländerung vorschlagen (Paket 9b): Button "📜 Rule change" an den Panels für Senat und Admirale.

1. Regelsatz wählen (nur die, die diese Abstimmungsart ändern darf - Blatt Config) und die Änderung frei beschreiben,
   in jeder Sprache.
2. Gemini schlägt Abschnitt, Art (ändern / neu / entfernen), englischen Wortlaut, Titel, Begründung und mögliche
   Widersprüche vor. Vorschau als Diff (nur für den Urheber) mit: Propose, Edit wording, anderer Abschnitt/Art
   (Auswahl + "Ask AI again"), Cancel. Ohne KI (Ausfall, Kontingent) derselbe Weg von Hand.
3. "Propose" legt einen normalen Ja/Nein-Vorschlag mit der Änderung an; abgestimmt wird über genau diesen Diff.
   Ändert der Urheber später den Wortlaut, prüft die KI erneut - nur als Hinweis, sie blockiert nie.
"""
import json
import logging
import time
from typing import List, Optional, Tuple

import discord
from discord.ext import commands

from bot401 import ai, db, rules as rl
from bot401.panels import HANDLERS
from bot401.texts import T, lang_of, tl
from bot401.util import plain

log = logging.getLogger("bot401.rulechange")


def error_text(exc: Exception, lang: str = "en") -> str:
    key = f"rules_err_{exc}"
    return tl(lang, key) if key in T else str(exc)


class Draft:
    """Arbeitsstand eines Vorschlags bis "Propose" (nur im Speicher, verfällt mit der Vorschau)."""

    def __init__(self, kind: str, tag: str, ruleset: str, description: str, version: int, blocks: List[dict],
                 lang: str = "en"):
        self.kind, self.tag, self.ruleset, self.description, self.lang = kind, tag, ruleset, description, lang
        self.version, self.blocks = version, blocks
        self.change: Optional[dict] = None
        self.key: Optional[str] = None
        self.action = "change"
        self.action_picked = False          # Art vom Urheber gewählt (sonst gilt bei neuem Abschnitt "change")
        self.title = ""
        self.reason = ""
        self.conflicts: List[str] = []
        self.reason_local = ""                  # Begründung/Hinweise in der Sprache des Urhebers (nur Vorschau)
        self.conflicts_local: List[str] = []
        self.ai_wording = False             # Wortlaut unverändert von der KI
        self.ai_error: Optional[str] = None

    def rule_change(self) -> dict:
        return dict(self.change, ai=self.ai_wording, conflicts=self.conflicts, base_version=self.version)


class DescribeModal(discord.ui.Modal):
    def __init__(self, cog: "RuleChangeCog", kind: str, tag: str, ruleset: str, lang: str = "en"):
        super().__init__(title=tl(lang, "rc_modal_title", ruleset=rl.RULESETS[ruleset][0])[:45], timeout=1800)
        self.cog, self.kind, self.tag, self.ruleset, self.lang = cog, kind, tag, ruleset, lang
        self.text = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1500, min_length=10)
        self.add_item(discord.ui.Label(text=tl(lang, "rc_f_describe"), description=tl(lang, "rc_f_describe_hint"),
                                       component=self.text))

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.start_draft(interaction, self.kind, self.tag, self.ruleset, self.text.value.strip(), self.lang)


class WordingModal(discord.ui.Modal):
    """Titel und Wortlaut bearbeiten - in der Vorschau (draft) oder auf der Karte (proposal)."""

    def __init__(self, cog: "RuleChangeCog", title: str, wording: str, remove: bool,
                 draft_view: Optional["DraftView"] = None, proposal: Optional[dict] = None, lang: str = "en"):
        lang = draft_view.draft.lang if draft_view is not None else lang
        super().__init__(title=tl(lang, "rc_wording_title")[:45], timeout=1800)
        self.cog, self.view_, self.proposal = cog, draft_view, proposal
        self.name = discord.ui.TextInput(max_length=80, default=title or None)
        self.add_item(discord.ui.Label(text=tl(lang, "vote_f_title"), component=self.name))
        self.wording = None
        if not remove:
            self.wording = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=rl.BLOCK_MAX,
                                                default=wording or None)
            self.add_item(discord.ui.Label(text=tl(lang, "rules_f_wording"), description=tl(lang, "rc_f_wording_hint"),
                                           component=self.wording))

    async def on_submit(self, interaction: discord.Interaction):
        title = " ".join(self.name.value.split())
        wording = self.wording.value if self.wording else ""
        if self.proposal is not None:
            await self.cog.save_card_edit(interaction, self.proposal["id"], title, wording)
        else:
            await self.view_.wording_saved(interaction, title, wording)


class RulesetPick(discord.ui.View):
    def __init__(self, cog: "RuleChangeCog", user_id: int, kind: str, tag: str, rulesets: List[str],
                 lang: str = "en"):
        super().__init__(timeout=600)
        self.user_id = user_id
        for ruleset in rulesets:
            button = discord.ui.Button(label=rl.RULESETS[ruleset][0], style=discord.ButtonStyle.primary, emoji="📜")

            async def pick(interaction: discord.Interaction, ruleset=ruleset):
                await interaction.response.send_modal(DescribeModal(cog, kind, tag, ruleset, lang))
            button.callback = pick
            self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id


class DraftView(discord.ui.View):
    def __init__(self, cog: "RuleChangeCog", user_id: int, draft: Draft):
        super().__init__(timeout=1800)
        self.cog, self.user_id, self.draft = cog, user_id, draft
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    def tx(self, key: str, **kw) -> str:
        return tl(self.draft.lang, key, **kw)

    def build(self):
        self.clear_items()
        d = self.draft
        sections = discord.ui.Select(placeholder=self.tx("rc_pick_section"), row=0, options=[
            discord.SelectOption(label=rl.label(b)[:100], value=b["key"], default=b["key"] == d.key)
            for b in rl.votable(d.ruleset, d.blocks)[:25]])
        sections.callback = self.on_section
        actions = discord.ui.Select(placeholder=self.tx("rc_pick_action"), row=1, options=[
            discord.SelectOption(label=self.tx(f"rc_action_{a}"), value=a, default=a == d.action) for a in rl.ACTIONS])
        actions.callback = self.on_action
        self.add_item(sections)
        self.add_item(actions)
        buttons = [("propose", "✅", discord.ButtonStyle.success, d.change is None),
                   ("wording", "✏️", discord.ButtonStyle.primary, d.key is None),
                   ("ai", "✨", discord.ButtonStyle.secondary, d.key is None or not ai.key()),
                   ("cancel", "✖️", discord.ButtonStyle.secondary, False)]
        for name, emoji, style, disabled in buttons:
            button = discord.ui.Button(label=self.tx(f"rc_b_{name}"), emoji=emoji, style=style, disabled=disabled,
                                       row=2)
            button.callback = getattr(self, f"on_{name}")
            self.add_item(button)

    def embed(self) -> discord.Embed:
        d = self.draft
        e = discord.Embed(title=self.tx("rc_preview_title", ruleset=rl.RULESETS[d.ruleset][0]),
                          color=discord.Color.gold())
        lines = [self.tx("rc_preview_description", text=plain(d.description)[:600])]
        if d.ai_error:
            lines.append(self.tx(f"rc_ai_{d.ai_error}" if f"rc_ai_{d.ai_error}" in T else "rc_ai_unavailable"))
        if d.change:
            from bot401.cogs.rules import RulesCog
            lines += ["", f"**📜 {rl.summary(d.change)}**", RulesCog.diff_block(d.change, 2500)]
        elif d.key:
            lines += ["", self.tx("rc_need_wording", section=d.key)]
        else:
            lines += ["", self.tx("rc_need_section")]
        e.description = "\n".join(lines)[:4096]
        e.add_field(name=self.tx("vote_f_title"), value=plain(d.title) or "–", inline=False)
        if d.reason:
            e.add_field(name=self.tx("rc_f_reason"), value=plain(d.reason_local or d.reason)[:1024], inline=False)
        conflicts = d.conflicts_local if len(d.conflicts_local) == len(d.conflicts) else d.conflicts
        if conflicts:
            e.add_field(name=self.tx("vote_card_ai_notes"), inline=False,
                        value="\n".join(f"• {plain(c)}" for c in conflicts)[:1024])
        if d.change:
            e.set_footer(text=self.tx("vote_wording_ai" if d.ai_wording else "vote_wording_author"))
        return e

    async def refresh(self, interaction: discord.Interaction, deferred: bool = False):
        self.build()
        if deferred:
            await interaction.edit_original_response(embed=self.embed(), view=self)
        else:
            await interaction.response.edit_message(embed=self.embed(), view=self)

    def _manual(self):
        """Abschnitt/Art von Hand gewählt: Entfernen sofort fertig, sonst Wortlaut nötig (Vorlage: alter Text)."""
        d = self.draft
        d.change, d.ai_wording, d.conflicts = None, False, []
        if d.key and d.action == "remove":
            try:
                d.change = rl.make_change(d.ruleset, d.blocks, "remove", d.key, vote=True)
            except ValueError as exc:
                d.reason = error_text(exc)

    async def on_section(self, interaction: discord.Interaction):
        self.draft.key = interaction.data["values"][0]
        if not self.draft.action_picked:        # Art der KI gilt nicht für einen anderen Abschnitt
            self.draft.action = "change"
        self._manual()
        await self.refresh(interaction)

    async def on_action(self, interaction: discord.Interaction):
        self.draft.action = interaction.data["values"][0]
        self.draft.action_picked = True
        self._manual()
        await self.refresh(interaction)

    async def on_wording(self, interaction: discord.Interaction):
        d = self.draft
        if d.change:
            wording = d.change["text"]
        elif d.action == "change":
            wording = rl.find(d.blocks, d.key)["text"]
        else:
            wording = ""
        await interaction.response.send_modal(WordingModal(self.cog, d.title, wording, d.action == "remove",
                                                           draft_view=self))

    async def wording_saved(self, interaction: discord.Interaction, title: str, wording: str):
        d = self.draft
        try:
            change = rl.make_change(d.ruleset, d.blocks, d.action, d.key, wording, vote=True)
        except ValueError as exc:
            await interaction.response.send_message(self.tx("rules_invalid", reason=error_text(exc, d.lang)),
                                                    ephemeral=True)
            return
        await interaction.response.defer()
        if d.change is None or change["text"] != d.change["text"]:
            d.ai_wording = False
            d.conflicts, d.conflicts_local = await self.cog.check(d.ruleset, d.blocks, change, d.lang)
        d.change, d.title = change, title or d.title
        await self.refresh(interaction, deferred=True)

    async def on_ai(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await self.cog.suggest(self.draft, section=self.draft.key, action=self.draft.action)
        await self.refresh(interaction, deferred=True)

    async def on_cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content=self.tx("rules_cancelled"), embed=None, view=None)

    async def on_propose(self, interaction: discord.Interaction):
        d = self.draft
        if not d.title:
            d.title = rl.summary(d.change)[:80]
        await interaction.response.defer()
        text = await self.cog.propose(interaction, d)
        if text is None:
            self.stop()
            return
        await interaction.followup.send(text, ephemeral=True)


class RuleChangeCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        for kind in ("senate", "admiral"):
            HANDLERS[f"{kind}:rules"] = lambda interaction, kind=kind: self.open(interaction, kind)

    async def cog_unload(self):
        for kind in ("senate", "admiral"):
            HANDLERS.pop(f"{kind}:rules", None)

    @property
    def votes(self):
        return self.bot.get_cog("VotesCog")

    @property
    def rules(self):
        return self.bot.get_cog("RulesCog")

    async def allowed(self, guild_id: int, kind: str) -> List[str]:
        """Regelsätze, die diese Abstimmungsart ändern darf und die schon übernommen sind."""
        _types, settings = await db.load_config_sheet()
        out = []
        for ruleset in rl.RULESETS:
            if kind in rl.who_votes(settings, ruleset) and await db.rule_version(guild_id, ruleset):
                out.append(ruleset)
        return out

    async def open(self, interaction: discord.Interaction, kind: str):
        guild, lang = interaction.guild, lang_of(interaction.locale)
        votes = self.votes
        if votes is None or not votes._configured(guild, await db.get_config(guild.id), kind):
            await interaction.response.send_message(tl(lang, "vote_not_configured"), ephemeral=True)
            return
        seat = await votes.current_seat(guild, kind, interaction.user.id)
        if seat is None:
            await interaction.response.send_message(tl(lang, f"vote_no_seat_{kind}"), ephemeral=True)
            return
        rulesets = await self.allowed(guild.id, kind)
        if not rulesets:
            await interaction.response.send_message(tl(lang, f"rc_none_{kind}"), ephemeral=True)
            return
        if len(rulesets) == 1:
            await interaction.response.send_modal(DescribeModal(self, kind, seat[1], rulesets[0], lang))
            return
        await interaction.response.send_message(tl(lang, "rc_pick_ruleset"), ephemeral=True,
                                                view=RulesetPick(self, interaction.user.id, kind, seat[1], rulesets,
                                                                 lang))

    # ---------- KI ----------
    async def suggest(self, draft: Draft, section: Optional[str] = None, action: Optional[str] = None):
        draft.ai_error = None
        try:
            nonce = ai.nonce()
            answer = await ai.ask_json(*rl.ai_input(draft.ruleset, draft.blocks, draft.description, nonce,
                                                    section, action if section else None, draft.lang))
            change, info = rl.read_suggestion(draft.ruleset, draft.blocks, answer, section,
                                              action if section else None)
        except ai.AIError as exc:
            draft.ai_error = exc.reason
            return
        except ValueError as exc:
            log.info("KI-Vorschlag verworfen: %s", exc)
            draft.ai_error = "bad_answer"
            return
        draft.change, draft.key, draft.action = change, change["key"], change["action"]
        draft.title = info["title"] or draft.title
        draft.reason, draft.conflicts, draft.ai_wording = info["reason"], info["conflicts"], True
        draft.reason_local, draft.conflicts_local = info["reason_local"], info["conflicts_local"]

    async def check(self, ruleset: str, blocks: List[dict], change: dict,
                    lang: str = "en") -> Tuple[List[str], List[str]]:
        """Zweitprüfung eines vom Urheber geänderten Wortlauts - nur Hinweise, bei KI-Ausfall keine.
        -> (englisch für die Karte, in der Sprache des Urhebers für die Vorschau oder leer)."""
        if not ai.key():
            return [], []
        try:
            answer = await ai.ask_json(*rl.check_input(ruleset, blocks, change, ai.nonce(), lang))
        except ai.AIError:
            return [], []
        conflicts = rl.read_conflicts(answer)
        return conflicts, rl.local_list(answer, "conflicts_local", conflicts)

    # ---------- Ablauf ----------
    async def start_draft(self, interaction: discord.Interaction, kind: str, tag: str, ruleset: str, description: str,
                          lang: str = "en"):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.send_draft(interaction, kind, tag, ruleset, description, lang)

    async def send_draft(self, interaction: discord.Interaction, kind: str, tag: str, ruleset: str, description: str,
                         lang: str = "en"):
        """Vorschau als neue Nachricht (Antwort schon erfolgt) - auch für den Wechsel aus "New proposal"."""
        cur = await self.rules.current(interaction.guild_id, ruleset) if self.rules else None
        if cur is None:
            await interaction.followup.send(tl(lang, "rules_not_imported"), ephemeral=True)
            return
        draft = Draft(kind, tag, ruleset, description, cur[0], cur[1], lang)
        await self.suggest(draft)
        view = DraftView(self, interaction.user.id, draft)
        await interaction.followup.send(embed=view.embed(), view=view, ephemeral=True)

    async def propose(self, interaction: discord.Interaction, d: Draft) -> Optional[str]:
        """Vorschlag anlegen. None = erledigt (Vorschau ersetzt), sonst Hinweistext."""
        guild = interaction.guild
        seat = await self.votes.current_seat(guild, d.kind, interaction.user.id)
        if seat is None:
            return tl(d.lang, f"vote_no_seat_{d.kind}")
        cur = await self.rules.current(guild.id, d.ruleset)
        if cur is None or not rl.applicable(cur[1], d.change):
            return tl(d.lang, "rc_rules_changed")
        p, message, note = await self.votes.create_proposal(
            guild, interaction.user, d.kind, seat[1], d.title, d.description, ["Yes", "No"], d.ruleset == "roe",
            rule_change=d.rule_change())
        n, m = await self.votes.support_rule()
        until = f"<t:{int(await self.votes.discussion_end(p))}:f>"
        lines = [tl(d.lang, "vote_posted", link=message.jump_url, until=until,
                   n=n, m=m)]
        if note:
            lines.append(note)
        await interaction.edit_original_response(content="\n".join(lines), embed=None, view=None)
        return None

    def edit_modal(self, p: dict, lang: str = "en") -> WordingModal:
        change = json.loads(p["rule_change"])
        return WordingModal(self, p["title"], change["text"], change["action"] == "remove", proposal=p, lang=lang)

    async def save_card_edit(self, interaction: discord.Interaction, pid: int, title: str, wording: str):
        lang = lang_of(interaction.locale)
        p = await db.get_proposal(pid)
        if p is None or p["author_id"] != interaction.user.id or p["status"] != "discussion":
            await interaction.response.send_message(tl(lang, "vote_edit_closed"), ephemeral=True)
            return
        old = json.loads(p["rule_change"])
        cur = await self.rules.current(interaction.guild_id, old["ruleset"])
        if cur is None:
            await interaction.response.send_message(tl(lang, "rules_not_imported"), ephemeral=True)
            return
        try:
            change = rl.make_change(old["ruleset"], cur[1], old["action"], old["key"], wording, vote=True)
        except ValueError as exc:
            await interaction.response.send_message(tl(lang, "rules_invalid", reason=error_text(exc, lang)),
                                                    ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        same = change["text"] == old["text"] and change["old"] == old["old"]
        conflicts = old.get("conflicts", []) if same else (await self.check(old["ruleset"], cur[1], change))[0]
        new = dict(change, ai=old.get("ai") and same, conflicts=conflicts, base_version=cur[0])
        history = json.loads(p["history"]) + [{"at": time.time(), "title": p["title"], "text": p["text"],
                                               "options": json.loads(p["options"]), "rule": old["text"]}]
        await db.update_proposal(pid, title=title or p["title"], rule_change=json.dumps(new), edits=p["edits"] + 1,
                                 history=json.dumps(history))
        await db.clear_support(pid)
        await self.votes.refresh_card(interaction.guild, pid)
        await interaction.followup.send(tl(lang, "vote_edited"), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(RuleChangeCog(bot))
