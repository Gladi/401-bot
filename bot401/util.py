"""401-Bot - gemeinsame Hilfen für Buttons und Formulare: Fehler freundlich melden statt "Interaktion fehlgeschlagen"."""
import functools
import logging

import discord

from bot401.texts import tu

log = logging.getLogger("bot401")

MAX_UPLOAD_BYTES = 9 * 1024 * 1024   # Upload-Grenze einer Bot-Nachricht (10 MB) mit etwas Luft - größere Bilder nicht laden


def plain(text) -> str:
    """Eingaben von Nutzern in Bot-Nachrichten/Embeds wörtlich zeigen (kein Markdown, keine maskierten Links)."""
    return discord.utils.escape_markdown(str(text or ""))


async def send_error(interaction: discord.Interaction):
    try:
        if interaction.response.is_done():
            await interaction.followup.send(tu(interaction, "error"), ephemeral=True)
        else:
            await interaction.response.send_message(tu(interaction, "error"), ephemeral=True)
    except discord.HTTPException:
        pass


def guarded(fn):
    """Für callback(self, interaction, ...) von Buttons (auch DynamicItem): Fehler loggen und dem Nutzer melden."""
    @functools.wraps(fn)
    async def wrapper(self, interaction: discord.Interaction, *args, **kwargs):
        try:
            return await fn(self, interaction, *args, **kwargs)
        except Exception:
            log.exception("Fehler bei %s", getattr(interaction, "data", {}).get("custom_id", fn.__qualname__))
            await send_error(interaction)
    return wrapper


def loop_safe(fn):
    """Für tasks.loop-Durchläufe: ein Fehler wird geloggt, die Schleife läuft im nächsten Durchlauf weiter (ohne
    diesen Schutz beendet discord.py die Schleife bei einer unerwarteten Exception bis zum Neustart)."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except Exception:
            log.exception("Schleife %s fehlgeschlagen - nächster Durchlauf", fn.__qualname__)
    return wrapper


class SafeView(discord.ui.View):
    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item):
        log.exception("Fehler bei %s", getattr(item, "custom_id", item), exc_info=error)
        await send_error(interaction)


MAX_MESSAGE = 2000                   # Discord: längste normale Nachricht


def fit(text: str, limit: int = MAX_MESSAGE) -> str:
    """Auf Discords Grenze kürzen (sonst lehnt Discord die ganze Nachricht ab)."""
    return text if len(text) <= limit else text[:limit - 1] + "…"


def fit_lines(lines, limit: int = MAX_MESSAGE, more: str = "… and {n} more") -> str:
    """Zeilen verbinden und nur ganze Zeilen behalten; der Rest wird als '… and N more' gezählt."""
    lines = [ln for ln in lines if ln is not None]
    full = "\n".join(lines)
    if len(full) <= limit:
        return full
    kept = []
    for idx, line in enumerate(lines):
        rest = len(lines) - idx - 1
        cand = "\n".join(kept + [line] + ([more.format(n=rest)] if rest else []))
        if len(cand) > limit:
            break
        kept.append(line)
    if not kept:
        return fit(full, limit)
    dropped = len(lines) - len(kept)
    return "\n".join(kept + ([more.format(n=dropped)] if dropped else []))


EMBED_LIMIT = 5900                   # Sicherheitsabstand unter Discords 6000-Zeichen-Grenze je Embed


def _has_user_mention(text: str) -> bool:
    pos = text.find("<@")
    while pos != -1:
        if pos + 2 < len(text) and text[pos + 2].isdigit():
            return True
        pos = text.find("<@", pos + 2)
    return False


def _has_broken_mention(text: str) -> bool:
    """True nur, wenn am Ende eine angeschnittene Erwähnung ('<@' + Ziffern ohne '>') steht."""
    pos = text.rfind("<@")
    if pos == -1 or ">" in text[pos:]:
        return False
    tail = text[pos + 2:]
    if tail.startswith("!"):
        tail = tail[1:]
    return tail.isdigit() or tail == ""


def _trim_text(text: str, max_len: int) -> str:
    """Fließtext auf max_len kürzen, ohne eine Discord-Markierung (<@…>, <#…>, <t:…>) anzuschneiden."""
    if len(text) <= max_len:
        return text
    if max_len <= 1:
        return "…"[:max_len]
    cut = text[: max_len - 1]
    last_open = cut.rfind("<")
    if last_open != -1 and ">" not in cut[last_open:]:
        cut = cut[:last_open]
    for sep in ("\n", " "):
        pos = cut.rfind(sep)
        if pos >= max(len(cut) // 2, 20):
            cut = cut[:pos]
            break
    return cut.rstrip() + "…"


def trim_list(text: str, max_len: int = 1024) -> str:
    """Komma-getrennte Liste (Erwähnungen <@…> oder [TAG]) an Elementgrenzen mit ' … (+N)' kürzen;
    bereinigt auch bereits vorher angeschnittene Erwähnungen wie '<@12345'."""
    if not text or text == "–":
        return text
    parts = [p.strip() for p in text.split(",") if p.strip()]
    had_more = False
    while parts and (parts[-1].startswith("…") or ("<" in parts[-1] and ">" not in parts[-1])):
        parts.pop()
        had_more = True
    if not parts:
        return "…" if had_more else text[:max_len]
    full = ", ".join(parts) + (" …" if had_more else "")
    if len(full) <= max_len:
        return full
    total = len(parts)
    for keep in range(total - 1, 0, -1):
        dropped = total - keep
        suffix = f" … (+{dropped}+)" if had_more else f" … (+{dropped})"
        cand = ", ".join(parts[:keep]) + suffix
        if len(cand) <= max_len:
            return cand
    suffix = f"… ({total}+)" if had_more else f"… ({total})"
    return suffix if len(suffix) <= max_len else "…"


def fit_embed(embed: discord.Embed, limit: int = EMBED_LIMIT, *,
              prose_names=(), list_names=(), protect_names=(), min_desc: int = 400) -> discord.Embed:
    """Embed auf <= limit Zeichen bringen. Niemals gekürzt: Titel, Footer und geschützte Felder (Ergebnis, Optionen,
    Status, Beteiligung, Urheber). Reihenfolge: 1. Fließtext-Felder (KI-Notizen, Original, Hinweise),
    2. Beschreibung, 3. Namens-/Allianzlisten an Elementgrenzen mit ' … (+N)', 4. Notfall-Kürzung Fließtext."""
    prose_set, list_set, protect_set = set(prose_names), set(list_names), set(protect_names)
    prose_idx, list_idx = [], []
    for i, f in enumerate(embed.fields):
        if f.name in protect_set:
            continue
        if f.name in prose_set:
            prose_idx.append(i)
        elif f.name in list_set or _has_user_mention(f.value or ""):
            list_idx.append(i)

    def _set_field(idx: int, new_val: str):
        f = embed.fields[idx]
        embed.set_field_at(idx, name=f.name, value=new_val or "–", inline=f.inline)

    # Schritt 0: Feld nur anfassen, wenn tatsächlich eine angeschnittene Erwähnung (<@12345 ohne '>') vorliegt
    for i in list_idx:
        val = embed.fields[i].value or ""
        if _has_broken_mention(val):
            _set_field(i, trim_list(val, 1024))

    if len(embed) <= limit:
        return embed

    def _shrink_prose(floor: int):
        while len(embed) > limit and prose_idx:
            cand = [i for i in prose_idx if len(embed.fields[i].value or "") > floor]
            if not cand:
                break
            idx = max(cand, key=lambda i: len(embed.fields[i].value or ""))
            val = embed.fields[idx].value or ""
            target = max(floor, len(val) - (len(embed) - limit))
            new_val = _trim_text(val, target)
            if len(new_val) >= len(val):
                break
            _set_field(idx, new_val)

    # 1. Fließtext-Felder zuerst (KI-Notizen, Original, Hinweise)
    _shrink_prose(120)

    # 2. Beschreibung (Vorschlagstext) bis min_desc
    if len(embed) > limit and embed.description:
        target = max(min_desc, len(embed.description) - (len(embed) - limit))
        embed.description = _trim_text(embed.description, target)

    # 3. Namens-/Allianzlisten fair an Elementgrenzen mit ' … (+N)'
    if len(embed) > limit and list_idx:
        for _ in range(40):
            if len(embed) <= limit:
                break
            longest = max(list_idx, key=lambda i: len(embed.fields[i].value or ""))
            val = embed.fields[longest].value or ""
            if len(val) <= 30:
                break
            excess = len(embed) - limit
            # Maximal die Hälfte des Überschusses oder runter auf den zweitlängsten Eintrag pro Runde -> faire Verteilung
            other_lens = [len(embed.fields[i].value or "") for i in list_idx if i != longest]
            step = max(40, min(excess, len(val) - max(other_lens, default=20) + 40))
            target = max(16, len(val) - step)
            new_val = trim_list(val, target)
            if len(new_val) >= len(val):
                new_val = trim_list(val, max(12, target - 30))
                if len(new_val) >= len(val):
                    break
            _set_field(longest, new_val)

    # 4. Notfall-Fallback: Beschreibung & Fließtext noch knapper (Titel/Ergebnis/Optionen/Status/Footer bleiben ganz)
    if len(embed) > limit and embed.description:
        target = max(80, len(embed.description) - (len(embed) - limit))
        embed.description = _trim_text(embed.description, target)
    if len(embed) > limit:
        _shrink_prose(40)
    return embed
