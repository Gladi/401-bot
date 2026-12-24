"""
401.gladi.de - HTML-Ausgabe (ohne Template-Bibliothek; JavaScript nur für den Hell/Dunkel-Schalter).

Alles, was von Discord oder vom Bot kommt (Namen, Kürzel), wird mit esc() maskiert. Sechs Sprachen (web401/i18n.py);
Rollen- und Knopfnamen bleiben englisch wie auf Discord. Inline-Styles und -Skripte sind tabu (CSP).
"""
import html
import json
from typing import Dict, List, Optional
from urllib.parse import quote

from web401.i18n import EN, LANG_NAMES, LANGS, MACHINE, tx

SOURCE = "https://github.com/Gladi/401-bot"           # AGPL-3.0: Quellcode für alle, die die Seite nutzen

STFC = {"found": "ok", "missing": "warn", "unknown": "muted"}
MESSAGES = {"added": "ok", "removed": "ok", "not_in_alliance": "err", "not_granted": "err",
            "role_not_configured": "err", "not_your_alliance": "err", "bad_form": "err", "deputy_set": "ok",
            "deputy_removed": "ok", "only_admiral": "err", "is_admiral": "err", "not_verified": "err"}


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def _langs(lang: str, path: str) -> str:
    """Sprachwahl: Links auf dieselbe Seite mit ?lang=xx (die Wahl merkt sich ein Cookie)."""
    here = esc(quote(path or "/", safe="/"))
    current = ' aria-current="true"'
    links = "".join(f'<a href="{here}?lang={code}" hreflang="{code}" lang="{code}"'
                    f'{current if code == lang else ""}>{code.upper()}</a>' for code in LANGS)
    names = esc(" · ".join(LANG_NAMES[c] for c in LANGS))
    return f'<nav class="langs" aria-label="{esc(tx(lang, "nav_language"))}" title="{names}">{links}</nav>'


def layout(title: str, body: str, prefix: str, lang: str = "en", path: str = "/", name: Optional[str] = None,
           csrf: Optional[str] = None, guide: bool = False) -> str:
    site, brand = (tx(lang, "site_guide"), tx(lang, "brand_guide")) if guide else \
                  (tx(lang, "site_roles"), tx(lang, "brand_roles"))
    labels = esc(json.dumps({"system": tx(lang, "theme_system"), "light": tx(lang, "theme_light"),
                             "dark": tx(lang, "theme_dark"), "title": tx(lang, "theme_title")}, ensure_ascii=False))
    who = ""
    if name is not None:
        who = (f'<a class="link-button" href="{prefix}/?all=1">{esc(tx(lang, "nav_overview"))}</a>'
               f'<span class="who">{esc(name)}</span><form method="post" action="{prefix}/logout">'
               f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
               f'<button class="link-button" type="submit">{esc(tx(lang, "nav_logout"))}</button></form>')
    note = f' · <span class="mt">{esc(tx(lang, "mt_note"))}</span>' if lang in MACHINE else ""
    return f"""<!doctype html>
<html lang="{esc(lang)}" data-theme-labels="{labels}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{esc(title)} · {esc(site)}</title>
<link rel="stylesheet" href="{prefix}/static/style.css">
<script src="{prefix}/static/theme.js"></script>
</head>
<body>
<header class="top"><div class="wrap">
<a class="brand" href="{prefix}/">{esc(brand)}</a>
<div class="tools"><a class="link-button" href="{prefix}/guide">{esc(tx(lang, "nav_guide"))}</a><a class="link-button" href="{prefix}/changelog">{esc(tx(lang, "nav_changelog"))}</a>{who}<button class="theme-toggle" type="button" hidden></button></div>
{_langs(lang, path)}
</div></header>
<main><div class="wrap">
{body}
</div></main>
<footer><div class="wrap">{esc(tx(lang, "footer"))} · <a href="https://gladi.de">gladi.de</a> · <a href="{SOURCE}">{esc(tx(lang, "source"))}</a>{note}</div></footer>
</body>
</html>"""


def notice(lang: str, code: Optional[str], text: Optional[str] = None) -> str:
    if text:
        return f'<p class="notice err">{esc(text)}</p>'
    if code in MESSAGES:
        return f'<p class="notice {MESSAGES[code]}">{esc(tx(lang, "msg_" + code))}</p>'
    return ""


def login_page(prefix: str, lang: str = "en", path: str = "/", failed: bool = False) -> str:
    body = f'<h1>{esc(tx(lang, "login_h1"))}</h1><p class="lead">{esc(tx(lang, "login_lead"))}</p>'
    if failed:
        body += f'<p class="notice err">{esc(tx(lang, "login_failed"))}</p>'
    body += f'<a class="button" href="{prefix}/login">{esc(tx(lang, "login_button"))}</a>'
    return layout(tx(lang, "login_title"), body, prefix, lang, path)


def home_page(prefix: str, name: str, csrf: str, alliances: List[dict], lang: str = "en", path: str = "/") -> str:
    if not alliances:
        body = f'<h1>{esc(tx(lang, "none_title"))}</h1><p class="lead">{esc(tx(lang, "none_lead"))}</p>'
        return layout(tx(lang, "none_title"), body, prefix, lang, path, name, csrf)
    cards = "".join(
        f'<a class="card" href="{prefix}/a/{esc(quote(a["tag"], safe=""))}"><strong>[{esc(a["tag"])}]</strong>'
        f'<span>{esc(a["name"])} · {esc(tx(lang, "as_" + a["as"]) if "as_" + a["as"] in EN else a["as"])}'
        f'</span></a>' for a in alliances)
    body = (f'<h1>{esc(tx(lang, "home_h1"))}</h1><p class="lead">{esc(tx(lang, "home_lead"))}</p>'
            f'<div class="cards">{cards}</div>')
    return layout(tx(lang, "home_title"), body, prefix, lang, path, name, csrf)


def _toggle(prefix: str, csrf: str, tag: str, member: dict, role: dict, full: bool, lang: str) -> str:
    on = member["roles"][role["key"]]
    disabled = (not on and (full or not member["in_alliance"]))
    label = "✓ " + role["label"] if on else tx(lang, "toggle_give")
    title = tx(lang, "toggle_remove") if on else (tx(lang, "toggle_full") if full else
                                                   tx(lang, "toggle_give_role", role=role["label"]))
    return (f'<form method="post" action="{prefix}/a/{esc(quote(tag, safe=""))}/role">'
            f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
            f'<input type="hidden" name="user_id" value="{esc(member["user_id"])}">'
            f'<input type="hidden" name="role" value="{esc(role["key"])}">'
            f'<input type="hidden" name="on" value="{0 if on else 1}">'
            f'<button class="toggle{" on" if on else ""}" type="submit" title="{esc(title)}"'
            f'{" disabled" if disabled else ""}>{esc(label)}</button></form>')


def _deputy(prefix: str, csrf: str, tag: str, member: dict, can_choose: bool, lang: str) -> str:
    """Spalte Vice Admiral: Admiral/Admins wählen oder entfernen, alle anderen sehen nur den Stand."""
    if member.get("leader") == "admiral":
        return f'<span class="pill muted">{esc(tx(lang, "deputy_admiral"))}</span>'
    is_deputy = member.get("leader") == "vice_admiral"
    if not can_choose:
        return f'<span class="pill ok">{esc(tx(lang, "deputy_on"))}</span>' if is_deputy else ""
    disabled = not is_deputy and not member.get("verified")
    title = tx(lang, "deputy_remove" if is_deputy else "deputy_only_verified" if disabled else "deputy_make")
    label = tx(lang, "deputy_on" if is_deputy else "deputy_choose")
    return (f'<form method="post" action="{prefix}/a/{esc(quote(tag, safe=""))}/deputy">'
            f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
            f'<input type="hidden" name="user_id" value="{"" if is_deputy else esc(member["user_id"])}">'
            f'<button class="toggle{" on" if is_deputy else ""}" type="submit" title="{esc(title)}"'
            f'{" disabled" if disabled else ""}>{esc(label)}</button></form>')


def alliance_page(prefix: str, name: str, csrf: str, data: dict, msg: Optional[str] = None,
                  error: Optional[str] = None, lang: str = "en", path: str = "/") -> str:
    tag, roles = data["tag"], data["roles"]
    full = {r["key"]: bool(r["limit"]) and r["count"] >= r["limit"] for r in roles}
    head = "".join(f'<th class="role">{esc(r["label"])}'
                   f'{f" ({r["count"]}/{r["limit"]})" if r["limit"] else ""}</th>' for r in roles)
    rows = []
    for m in data["members"]:
        kind = STFC[m["stfc"]]
        sub = "" if m["in_alliance"] else esc(tx(lang, "al_left"))
        cells = (f'<td class="role">{_deputy(prefix, csrf, tag, m, data.get("choose_deputy", False), lang)}</td>'
                 + "".join(f'<td class="role">{_toggle(prefix, csrf, tag, m, r, full[r["key"]], lang)}</td>'
                           for r in roles))
        rows.append(f'<tr><td><strong>{esc(m["name"])}</strong><span class="sub">{sub}</span></td>'
                    f'<td><span class="pill {kind}">{esc(tx(lang, "stfc_" + m["stfc"]))}</span></td>{cells}</tr>')
    table = "".join(rows) or f'<tr><td colspan="{len(roles) + 3}">{esc(tx(lang, "al_empty", tag=tag))}</td></tr>'
    warn = "" if data["stfc_ok"] else f'<p class="notice warn">{esc(tx(lang, "al_stfc_down"))}</p>'
    body = (f'<a class="back" href="{prefix}/?all=1">{esc(tx(lang, "al_back"))}</a>'
            f'<h1>[{esc(tag)}] {esc(data["name"])}</h1><p class="lead">{esc(tx(lang, "al_lead", tag=tag))}</p>'
            f'{notice(lang, msg, error)}{warn}<div class="table-wrap"><table><thead><tr>'
            f'<th>{esc(tx(lang, "al_member"))}</th><th>{esc(tx(lang, "al_check"))}</th>'
            f'<th class="role">{esc(tx(lang, "al_deputy"))}</th>{head}'
            f'</tr></thead><tbody>{table}</tbody></table></div>'
            f'<p class="legend">{esc(tx(lang, "al_legend"))}</p>')
    return layout(f"[{tag}]", body, prefix, lang, path, name, csrf)


def confirm_page(prefix: str, name: str, csrf: str, tag: str, member: dict, role: Dict[str, str],
                 lang: str = "en", path: str = "/") -> str:
    form = (f'<form method="post" action="{prefix}/a/{esc(quote(tag, safe=""))}/role" class="actions">'
            f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
            f'<input type="hidden" name="user_id" value="{esc(member["user_id"])}">'
            f'<input type="hidden" name="role" value="{esc(role["key"])}"><input type="hidden" name="on" value="1">'
            f'<input type="hidden" name="confirm" value="1">'
            f'<button class="button" type="submit">{esc(tx(lang, "confirm_give", role=role["label"]))}</button>'
            f'<a class="button secondary" href="{prefix}/a/{esc(quote(tag, safe=""))}">'
            f'{esc(tx(lang, "confirm_cancel"))}</a></form>')
    text = tx(lang, "confirm_text_html", name=esc(member["name"]), tag=esc(tag))
    body = f'<h1>{esc(tx(lang, "confirm_h1"))}</h1><p class="notice warn">{text}</p>{form}'
    return layout(tx(lang, "confirm_title"), body, prefix, lang, path, name, csrf)


def error_page(prefix: str, text: str, name: Optional[str] = None, csrf: Optional[str] = None, lang: str = "en",
               path: str = "/") -> str:
    return layout(tx(lang, "error_title"),
                  f'<h1>{esc(tx(lang, "error_h1"))}</h1><p class="notice err">{esc(text)}</p>'
                  f'<a class="button secondary" href="{prefix}/">{esc(tx(lang, "error_back"))}</a>',
                  prefix, lang, path, name, csrf)
