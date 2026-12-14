"""
401.gladi.de - übersetzt die Website-Texte (web401/i18n.py EN) und die Anleitung (web401/guide_html/en.html) mit
Google Gemini nach fr, es, it, ru -> web401/i18n_mt.py und web401/guide_html/<lang>.html. Deutsch ist von Hand.

Nur neue oder geänderte englische Texte bzw. Abschnitte werden übersetzt (Hash je Text). Jede Antwort wird geprüft:
HTML-Tags und Attribute (außer alt), Platzhalter {..}, <code>, Knopf- und Rollennamen in <strong>/<em> und die
informelle Anrede müssen stimmen - sonst einmal nachfragen, danach bleibt der englische Text stehen.
Key: nur GOOGLE_AI_KEY in den Container geben, nie ausgeben:

    docker run --rm --network bridge -u 1001:1001 -v $PWD:/src -w /src \\
      --env-file <(grep '^GOOGLE_AI_KEY=' ../.env.tools) discord-bot-bot401-test python -m web401.translate [--all]
"""
import asyncio
import hashlib
import json
import os
import pprint
import re
import sys
from pathlib import Path

import aiohttp

from web401.i18n import EN

HERE = Path(__file__).resolve().parent
GUIDE_DIR, OUT = HERE / "guide_html", HERE / "i18n_mt.py"
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
MODEL = "gemini-3.8-flash"
LANGS = {"fr": "French", "es": "Spanish (Spain)", "it": "Italian", "ru": "Russian"}
SYSTEM = (
    "You localize a help website for a Discord bot of the mobile game Star Trek Fleet Command (STFC), server 401, "
    "from English into {lang}. Rules: "
    "1) Keep every HTML tag and attribute exactly (same tags, same order); only translate the text and the alt "
    "attribute of images. 2) Keep placeholders in curly braces like {{tag}} or {{ch_verify}} exactly. "
    "3) Keep everything inside <code>...</code> unchanged. "
    "4) Keep text inside <strong>...</strong> and <em>...</em> unchanged in English when it is the name of a button, "
    "option, role or label on Discord (e.g. Verify, Update name, Approve, Agree, I support this, Leaderboard of Shame, "
    "Member, Guest, Verified); translate it only when it is a duration such as '16 hours' or a label ending with a colon such as 'Who:'. "
    "5) Keep these role names in English everywhere: Admin, VIP, Admiral, Vice Admiral, Commodore, Diplomat, "
    "Territory, Senate, Senator, Member, Guest, Verified (the Discord roles are named like that). The plain word "
    "'territory'/'territories' (a map area) and 'Senate' as an institution may be translated naturally only when not "
    "used as a role name; if unsure keep English. "
    "6) Keep product and game terms: Discord, STFC, stfc.pro, territory.lol, RoE, RoE Reports, Qoda, T1, T2, AI. "
    "7) Address the reader informally and consistently (tu / tú / tu / ты - never vous, usted, Lei, вы). "
    "8) Natural, concise wording; keep line breaks roughly where they are. "
    "Return ONLY a JSON object with the same keys."
)
TAG_RE = re.compile(r"</?([a-z0-9]+)", re.I)
ATTR_RE = re.compile(r'\s(href|src|id|class|width|height|loading|aria-label|hreflang)="([^"]*)"', re.I)
FIELD_RE = re.compile(r"\{(\w+)\}")
CODE_RE = re.compile(r"<code>(.*?)</code>", re.S)
KEEP_RE = re.compile(r"<(strong|em)>(.*?)</\1>", re.S)
FREE_RE = re.compile(r"\d+\s+\S+|[^<]*:")              # Dauer ("16 hours") und Beschriftung ("Who:") dürfen übersetzt werden
FORMAL_RE = {
    "ru": re.compile(r"(?<![\w-])(вы|вас|вам|вами|ваш\w*)(?![\w-])", re.I),
    "fr": re.compile(r"(?<![\w-])(vous|votre|vos)(?![\w-])", re.I),
    "es": re.compile(r"(?<![\w-])(usted|ustedes|vosotros|vuestr\w*)(?![\w-])", re.I),
    "it": re.compile(r"(?<![\w-])(Lei|voi|vostr\w*)(?![\w-])"),
}


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _keep(text: str):
    return [(t, " ".join(v.split())) for t, v in KEEP_RE.findall(text) if not FREE_RE.fullmatch(" ".join(v.split()))]


def problems(src: str, out, code: str) -> list:
    """Leere Liste = Übersetzung passt zum Original."""
    if not isinstance(out, str) or not out.strip():
        return ["empty"]
    found = []
    if code in FORMAL_RE and FORMAL_RE[code].search(re.sub(r"\{\w+\}", "", out)):
        found.append("formal address")
    checks = (("tags", TAG_RE.findall), ("attributes", ATTR_RE.findall), ("code", CODE_RE.findall),
              ("names in strong/em", _keep))
    found += [name for name, fn in checks if fn(out) != fn(src)]
    if sorted(FIELD_RE.findall(out)) != sorted(FIELD_RE.findall(src)):
        found.append("placeholders")
    if out.count("<") != src.count("<") or out.count(">") != src.count(">"):
        found.append("angle brackets")
    return found


def blocks(html: str) -> list:
    """Anleitung in Abschnitte (durch Leerzeilen getrennt) - so bleibt jede Anfrage klein und einzeln prüfbar."""
    return [b for b in html.strip("\n").split("\n\n")]


def load_existing() -> tuple:
    try:
        ns: dict = {}
        exec(OUT.read_text(encoding="utf-8"), ns)          # eigene, erzeugte Datei
        return ns.get("TEXTS_MT", {}), ns.get("SOURCE_HASH", {}), ns.get("GUIDE_HASH", {})
    except OSError:
        return {}, {}, {}


async def main():
    secret = os.environ.get("GOOGLE_AI_KEY", "").strip()
    if not secret:
        sys.exit("GOOGLE_AI_KEY fehlt")
    force = "--all" in sys.argv
    old, old_hash, old_guide_hash = load_existing()
    ui_hash = {k: source_hash(v) for k, v in EN.items()}
    en_blocks = blocks((GUIDE_DIR / "en.html").read_text(encoding="utf-8"))
    guide_hash = [source_hash(b) for b in en_blocks]
    usage = {"in": 0, "out": 0}
    rejected = []

    async with aiohttp.ClientSession() as session:
        async def ask(code: str, obj: dict) -> dict:
            body = {"model": MODEL, "temperature": 0.1, "reasoning_effort": "low",
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": SYSTEM.format(lang=LANGS[code])},
                                 {"role": "user", "content": json.dumps(obj, ensure_ascii=False)}]}
            async with session.post(f"{BASE_URL}/chat/completions", json=body,
                                    headers={"Authorization": f"Bearer {secret}"},
                                    timeout=aiohttp.ClientTimeout(total=240)) as resp:
                data = await resp.json(content_type=None)
            if "choices" not in data:
                raise RuntimeError(f"HTTP {resp.status}")
            usage["in"] += data.get("usage", {}).get("prompt_tokens", 0)
            usage["out"] += data.get("usage", {}).get("completion_tokens", 0)
            text = data["choices"][0]["message"]["content"].strip()
            return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text))

        async def translate(code: str, items: dict, label: str) -> dict:
            """{key: englisch} -> {key: übersetzt}; was die Prüfung nicht besteht, fehlt im Ergebnis."""
            done = {}
            keys = list(items)
            for i in range(0, len(keys), 25):
                chunk = {k: items[k] for k in keys[i:i + 25]}
                try:
                    res = await ask(code, chunk)
                except Exception as exc:  # noqa: BLE001 - einzelner Block darf scheitern
                    print(f"{code} {label}: Block fehlgeschlagen ({type(exc).__name__}: {exc})", file=sys.stderr)
                    res = {}
                for k, src in chunk.items():
                    out = res.get(k)
                    if problems(src, out, code):
                        try:
                            out = (await ask(code, {k: src})).get(k)
                        except Exception:  # noqa: BLE001
                            out = None
                    found = problems(src, out, code)
                    if found:
                        rejected.append(f"{code} {label} {k}: {', '.join(found)}")
                    else:
                        done[k] = out
            return done

        result, lang_guide_hash = {}, {}
        for code in LANGS:
            have = old.get(code, {})
            todo = {k: v for k, v in EN.items() if force or old_hash.get(k) != ui_hash[k] or k not in have}
            texts = {k: v for k, v in have.items() if k in EN and k not in todo}
            texts.update(await translate(code, todo, "ui"))
            result[code] = dict(sorted(texts.items()))

            path = GUIDE_DIR / f"{code}.html"
            old_blocks = blocks(path.read_text(encoding="utf-8").split("-->\n", 1)[-1]) if path.exists() else []
            reuse = (not force and len(old_blocks) == len(en_blocks)
                     and len(old_guide_hash.get(code, [])) == len(en_blocks))
            todo_blocks = {str(i): b for i, b in enumerate(en_blocks)
                           if not (reuse and old_guide_hash[code][i] == guide_hash[i])}
            got = await translate(code, todo_blocks, "guide")
            out_blocks, hashes = [], []
            for i, en_block in enumerate(en_blocks):
                if str(i) in got:
                    out_blocks.append(got[str(i)])
                    hashes.append(guide_hash[i])
                elif reuse and str(i) not in todo_blocks:
                    out_blocks.append(old_blocks[i])
                    hashes.append(guide_hash[i])
                else:                                              # verworfen -> Englisch, beim nächsten Lauf neu
                    out_blocks.append(en_block)
                    hashes.append("")
            lang_guide_hash[code] = hashes
            path.write_text("<!-- MASCHINELL ÜBERSETZT aus en.html (web401/translate.py, Google Gemini) - nicht von "
                            "Hand ändern -->\n" + "\n\n".join(out_blocks) + "\n", encoding="utf-8")
            print(f"{code}: ui {len(texts)}/{len(EN)}, guide {sum(1 for h in hashes if h)}/{len(en_blocks)}",
                  file=sys.stderr)

    ok_hash = {k: h for k, h in ui_hash.items() if all(k in result[c] for c in LANGS)}
    OUT.write_text(
        '"""\n401.gladi.de - MASCHINELL ÜBERSETZTE Website-Texte (fr, es, it, ru), erzeugt mit web401/translate.py aus\n'
        "web401/i18n.py (Google Gemini). Nicht von Muttersprachlern geprüft. Nicht von Hand ändern - Korrekturen im\n"
        'englischen Text und neu übersetzen. SOURCE_HASH/GUIDE_HASH = Stand der englischen Texte.\n"""\n\n'
        f"TEXTS_MT = {pprint.pformat(result, width=120, sort_dicts=True)}\n\n"
        f"SOURCE_HASH = {pprint.pformat(ok_hash, width=120, sort_dicts=True)}\n\n"
        f"GUIDE_HASH = {pprint.pformat(lang_guide_hash, width=120, compact=True)}\n",
        encoding="utf-8")
    for line in rejected:
        print("verworfen:", line, file=sys.stderr)
    print(f"Tokens: {usage['in']} in / {usage['out']} out", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
