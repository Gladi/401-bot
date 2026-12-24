"""
401.gladi.de/guide - ausführliche Anleitung zu allen Funktionen des 401-Bot (öffentlich, ohne Anmeldung, 6 Sprachen).

Text je Sprache in web401/guide_html/<lang>.html (en und de von Hand, fr/es/it/ru maschinell mit web401/translate.py).
Platzhalter: {prefix}, {toc} und {ch_<kanal>} (Link auf den Kanal im 401-Server). Die Info-Karten auf Discord
(🤖〢401-bot, ⭐〢roles) verlinken auf die Abschnitte (#verification, #roles …) - die ids sind in allen Sprachen gleich.
Reiner, eigener Text - nichts kommt von Nutzern, daher kein esc() nötig.
"""
import functools
import os
import re

from web401.i18n import LANGS, tx
from web401.render import esc, layout

GUILD = 1483936020910182561
CHANNELS = {
    "verify": (1544386454913024152, "✅〢401-verification"), "update_name": (1542193367071457410, "✏️〢update-name"),
    "roe_confirm": (1547623697764974684, "📜✅〢roe-confirmation"),
    "roe_verification": (1547580983002271754, "📜✅〢roe-verification"),
    "report": (1581380500684153004, "🚨〢report-roe-violation"),
    "unrep": (1484972298938355763, "❌〢unrepresented-roe-violations"),
    "log_reports": (1561889225916420156, "📒〢roe-reports-log"), "log_roles": (1549401057107382332, "📒〢role-change-log"),
    "territory_draft": (1584304563869974528, "🗺️〢territory-draft"),
    "territory_sel": (1487246553075945685, "🇬🇧💬〢draft-discussion-eng"),       # Diskussion (seit 2026-12-20)
    "territory_de": (1507765804450578584, "🇩🇪💬〢draft-discussion-deut"),
    "qoda": (1549713787324731392, "ℹ️〢qoda"), "final": (1516426066863063091, "🏁〢final-allocations"),
    "territory_rules": (1542588132715790499, "🚩〢territory"),
    "proposals": (1485231156516487308, "🏛️👀〢current-vote-proposal"),
    "senate_voting": (1485231433659191477, "🏛️🗳️〢senate-voting"),
    "archive": (1497276143869366312, "🏛️🗄️〢senate-archive"), "voting_info": (1544353122678472704, "🗳️〢voting"),
    "counting": (1581355399154507796, "🔢〢counting-forever"), "story": (1581355405307543684, "📨〢one-word-story"),
    "gif": (1484971078148427937, "👀〢gif-battle"), "roe_en": (1483936022025867384, "🇬🇧〢roe"),
    "war": (1483936026408784020, "⚔️〢war-declaration"), "staff_support": (1546591617173954590, "🎫〢staff-support"),
    "bot": (1581701826397601885, "🤖〢401-bot"), "roles_info": (1484893844255281293, "⭐〢roles"),
    "verification_info": (1544355031451697232, "☑️〢verification"),
    "questions": (1581701827983056998, "❓〢bot-questions"),
    "upgrade": (1579379631826673674, "🛠️〢upgrade-status"),
}
SECTIONS = ["overview", "verification", "roles", "roe-confirmation", "roe-reports", "territory", "senate", "games",
            "questions"]
HTML_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guide_html")
CHANGELOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "changelog.html")
SECTION_RE = re.compile(r'<section id="([a-z-]+)" class="guide">\s*<h2>(.*?)</h2>', re.S)


def ch(key: str) -> str:
    cid, name = CHANNELS[key]
    return f'<a href="https://discord.com/channels/{GUILD}/{cid}">#{name}</a>'


@functools.lru_cache(maxsize=None)
def template(lang: str) -> str:
    """Rohtext der Anleitung; fehlt eine Sprache, Englisch."""
    name = lang if lang in LANGS and os.path.exists(os.path.join(HTML_DIR, f"{lang}.html")) else "en"
    with open(os.path.join(HTML_DIR, f"{name}.html"), encoding="utf-8") as fh:
        return fh.read()


def body(prefix: str, lang: str = "en") -> str:
    raw = template(lang)
    toc = "".join(f'<li><a href="#{key}">{title}</a></li>' for key, title in SECTION_RE.findall(raw))
    values = {"prefix": prefix, "toc": f'<nav class="toc" aria-label="{esc(tx(lang, "guide_toc"))}"><ol>{toc}</ol></nav>',
              **{f"ch_{key}": ch(key) for key in CHANNELS}}
    return raw.format_map(values)


def guide_page(prefix: str, lang: str = "en", path: str = "/guide") -> str:
    return layout(tx(lang, "guide_title"), body(prefix, lang), prefix, lang, path, guide=True)


@functools.lru_cache(maxsize=None)
def changelog_template() -> str:
    """Changelog - vorerst nur Englisch (Nutzer 2026-12-24), in jeder Sprache derselbe Text."""
    with open(CHANGELOG, encoding="utf-8") as fh:
        return fh.read()


def changelog_page(prefix: str, lang: str = "en", path: str = "/changelog") -> str:
    values = {"prefix": prefix, **{f"ch_{key}": ch(key) for key in CHANNELS}}
    body = f'<div lang="en">{changelog_template().format_map(values)}</div>'
    return layout(tx(lang, "changelog_title"), body, prefix, lang, path, guide=True)
