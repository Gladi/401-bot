"""
401-Bot - Senat- und Admiral-Abstimmungen (Paket 9a): Regeln ohne Discord-Aufrufe, gut testbar.

Regeln aus #voting (1.1-1.5) und dem Design (Abschnitt 4c):
- Vorschlag: feste Diskussionszeit (Standard 4 Tage, Blatt Config); danach startet der Bot die Abstimmung, wenn
  mindestens 5 👍 und mindestens 3 👍 mehr als 👎 (beides ebenfalls im Blatt Config)
- Abstimmung: genau 3 Tage, eine aktive je Art, 1 Woche Abstand zur vorigen, erfolgreiche RoE-Änderung höchstens 1× in 30 Tagen
- Ergebnis: gültig ab 51 % Beteiligung; 2 Optionen absolute, mehr Optionen relative Mehrheit; Gleichstand bei mehr als
  2 Optionen -> einmal Stichwahl zwischen den gleichauf liegenden Optionen
- Geheimhaltung: Wahl nur verschlüsselt (AES-GCM) gespeichert, nach der Auswertung gelöscht
"""
import base64
import difflib
import hashlib
import json
import os
import re
from typing import Dict, Iterable, List, Optional, Tuple

KINDS = ("senate", "admiral")
DAY = 86400.0
DISCUSSION_DAYS = 4             # Standard; gilt ist der Wert im Blatt Config (Nutzer 2026-12-12)
VOTE_DAYS = 3
GAP_DAYS = 7                    # Standard; gilt ist der Wert im Blatt Config (Nutzer 2026-12-20)
ROE_GAP_DAYS = 30
REMIND_BEFORE = 1 * DAY
MIN_SUPPORT = 5                 # Standard; gilt ist der Wert im Blatt Config (Nutzer 2026-12-12)
MIN_MARGIN = 3                  # so viele 👍 mehr als 👎, ebenfalls aus dem Blatt Config
QUORUM = 0.51
MIN_OPTIONS, MAX_OPTIONS = 2, 5
CARD_KEEP = 72 * 3600           # abgeschlossene Vorschlagskarte so lange stehen lassen (Nutzer 2026-12-12)
CLOSED = ("done", "withdrawn", "expired", "cancelled")
OPTION_MAX = 80                 # Länge eines Button-Texts
MAX_SEATS = 2                   # Senatoren je Allianz
SIMILAR = 0.8                   # ab hier "(fast) gleicher abgelehnter Vorschlag"

# Archiv-Tags (vorhandene auf 401 + neue)
TAG_PASSED, TAG_DECLINED, TAG_FINISHED, TAG_WITHDRAWN, TAG_QUORUM = \
    "Passed", "Declined", "Finished", "Withdrawn", "51% Rule Fail"
TAG_KIND = {"senate": "Senate", "admiral": "Admiral", "admin": "Admin"}
TAG_RUNOFF = "Run-off"


# ---------- Vorschlag ----------
def parse_options(text: str) -> List[str]:
    """Eine Option je Zeile (leer = Yes/No). ValueError mit Grund, wenn weniger als 2, mehr als 5, doppelt oder zu
    lang."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    options = [line for line in lines if line] or ["Yes", "No"]
    if len(options) < MIN_OPTIONS:
        raise ValueError("too_few")
    if len(options) > MAX_OPTIONS:
        raise ValueError("too_many")
    if len({o.casefold() for o in options}) != len(options):
        raise ValueError("twice")
    if any(len(o) > OPTION_MAX for o in options):
        raise ValueError("too_long")
    return options


def is_yes_no(options: List[str]) -> bool:
    return [o.casefold() for o in options] == ["yes", "no"]


def support_ok(pro: int, contra: int, minimum: int = MIN_SUPPORT, margin: int = MIN_MARGIN) -> bool:
    return pro >= minimum and pro - contra >= margin


def similarity(a: str, b: str) -> float:
    norm = lambda s: " ".join(re.sub(r"[^\w\s]", " ", (s or "").casefold()).split())  # noqa: E731
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def similar_declined(title: str, text: str, declined: Iterable[dict]) -> Optional[dict]:
    """Der ähnlichste abgelehnte Vorschlag ab SIMILAR (dict mit title/text) - nur eine Warnung, kein Verbot."""
    best, score = None, 0.0
    for item in declined:
        s = similarity(f"{title}\n{text}", f"{item['title']}\n{item['text']}")
        if s > score:
            best, score = item, s
    return best if score >= SIMILAR else None


# ---------- Berechtigte ----------
def eligible_alliances(tags: Iterable[str], members: Dict[str, int], confirmed: Iterable[str],
                       min_members: int) -> List[str]:
    """Allianzen im Sheet mit mindestens min_members Mitgliedern im Spiel (stfc.pro) und bestätigter RoE.
    Ohne bekannte Zahl (stfc.pro noch nie erreicht) wird niemand ausgeschlossen."""
    confirmed = set(confirmed)
    return sorted(t for t in tags if members.get(t, min_members) >= min_members and t in confirmed)


def senate_seats(grants: Iterable[dict], links: Dict[int, Optional[str]], eligible: Iterable[str]) -> Dict[int, str]:
    """Person -> Allianz: aktive Senate-Vergaben berechtigter Allianzen, die Person ist (noch) mit dieser Allianz
    verknüpft; höchstens MAX_SEATS je Allianz (die ältesten Vergaben)."""
    eligible, out, per = set(eligible), {}, {}
    for g in sorted(grants, key=lambda g: g.get("granted_at", 0)):
        tag, uid = g["tag"], g["user_id"]
        if tag in eligible and links.get(uid) == tag and uid not in out and per.get(tag, 0) < MAX_SEATS:
            out[uid] = tag
            per[tag] = per.get(tag, 0) + 1
    return out


def admiral_seats(admirals: Dict[str, Optional[int]], eligible: Iterable[str]) -> Dict[str, int]:
    """Allianz -> Admiral (nur berechtigte Allianzen mit aktivem Admiral)."""
    return {tag: uid for tag, uid in admirals.items() if tag in set(eligible) and uid}


def seat_changes(before: Dict[str, str], after: Dict[str, str]) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """(weggefallen, dazugekommen) als (Sitz, Wert) - Sitz = Person (Senat) bzw. Allianz (Admiral)."""
    lost = [(k, v) for k, v in before.items() if after.get(k) != v]
    gained = [(k, v) for k, v in after.items() if before.get(k) != v]
    return lost, gained


# ---------- sichtbare IDs ----------
REF_RE = re.compile(r"^[ \t]*(?:(prop|vote)[ \t]*[-#]?[ \t]*|#[ \t]*)?0*(\d+)[ \t]*\Z", re.I | re.ASCII)
MAX_REF_ID = (1 << 63) - 1


def prop_ref(pid: int) -> str:
    """Sichtbare Nummer eines Vorschlags, z. B. PROP-0001 (wie ROE-0001 bei Meldungen)."""
    return f"PROP-{int(pid):04d}"


def vote_ref(vid: int) -> str:
    """Sichtbare Nummer einer Abstimmung, z. B. VOTE-0001."""
    return f"VOTE-{int(vid):04d}"


def parse_ref(text: str) -> Optional[Tuple[str, int]]:
    """'PROP-0003', 'vote-2', '#3' oder '3' -> ('prop'|'vote', Nummer); eine nackte Zahl ist wie bisher ein Vorschlag."""
    m = REF_RE.match(text or "")
    if not m:
        return None
    num = int(m.group(2))
    if num == 0 or num > MAX_REF_ID:
        return None
    return (m.group(1) or "prop").lower(), num


# ---------- Zeitplan ----------
def earliest_start(kind: str, roe: bool, history: Iterable[dict], now: float,
                   gap_days: float = GAP_DAYS) -> Optional[float]:
    """Frühester Start einer Abstimmung dieser Art; None, solange eine läuft. history: Abstimmungen (dict mit kind,
    status, start_at, end_at, roe, runoff_of). Die RoE-Sperre gilt kammerübergreifend (Nutzer 2026-12-07): eine
    RoE-Änderung des Senats sperrt auch die Admirale und umgekehrt, und eine laufende RoE-Abstimmung der anderen
    Kammer lässt eine neue RoE-Abstimmung warten. gap_days: Abstand zwischen zwei Abstimmungen derselben Art (Blatt
    Config)."""
    start = now
    for v in history:
        same = v["kind"] == kind
        if not same and not (roe and v.get("roe")):
            continue
        if v["status"] in ("running", "blocked"):      # blocked: wartet auf den passenden Schlüssel
            return None
        if same and v["status"] == "done" and not v.get("runoff_of"):
            start = max(start, v["end_at"] + gap_days * DAY)
        if roe and v.get("roe") and roe_changed(v):
            start = max(start, v["start_at"] + ROE_GAP_DAYS * DAY)
    return start


def start_blockers(kind: str, roe: bool, history: Iterable[dict], now: float, gap_days: float = GAP_DAYS) -> dict:
    """Warum eine Abstimmung (noch) nicht startet - für die Warteschleife der Admins (Paket 9). Gleiche Regeln wie
    earliest_start, aber einzeln: running (eine Abstimmung derselben Kammer läuft - nie überspringbar), roe_running
    (RoE-Abstimmung der anderen Kammer läuft - sperrt hart), gap_until (Pause nach der letzten Abstimmung - per
    "Start now" überspringbar), roe_until (30-Tage-RoE-Sperre - nur mit Begründung überspringbar)."""
    out = {"running": False, "roe_running": False, "gap_until": None, "roe_until": None}
    for v in history:
        same = v["kind"] == kind
        if not same and not (roe and v.get("roe")):
            continue
        if v["status"] in ("running", "blocked"):
            out["running" if same else "roe_running"] = True
            continue
        if same and v["status"] == "done" and not v.get("runoff_of"):
            until = v["end_at"] + gap_days * DAY
            if until > now:
                out["gap_until"] = max(out["gap_until"] or 0, until)
        if roe and v.get("roe") and roe_changed(v):
            until = v["start_at"] + ROE_GAP_DAYS * DAY
            if until > now:
                out["roe_until"] = max(out["roe_until"] or 0, until)
    return out


def roe_changed(vote: dict) -> bool:
    """Hat die Abstimmung die RoE geändert? Nur dann gilt die 30-Tage-Sperre (Nutzer 2026-12-07): Passed oder - bei
    mehreren Optionen - Finished mit eindeutigem Sieger; nicht Declined, 51 % Rule Fail, Gleichstand, Abbruch."""
    if vote["status"] != "done":
        return False
    result = vote.get("result")
    result = json.loads(result) if isinstance(result, str) else (result or {})
    return result.get("tag") == TAG_PASSED or (result.get("tag") == TAG_FINISHED and result.get("winner") is not None)


# ---------- Ergebnis ----------
def outcome(counts: List[int], options: List[str], eligible: int, runoff: bool, quorum: bool = True) -> dict:
    """Auswertung nach 1.5. -> {tag, winner (Index|None), tie (Indizes), runoff (Indizes für eine Stichwahl),
    total, eligible, participation}."""
    total = sum(counts)
    part = total / eligible if eligible else 0.0
    out = {"total": total, "eligible": eligible, "participation": part, "winner": None, "tie": [], "runoff": []}
    if quorum and (eligible == 0 or part < QUORUM):
        return out | {"tag": TAG_QUORUM}
    if not quorum:
        runoff = True                     # ohne 51-%-Regel (Admin-Abstimmung) auch keine Stichwahl
    top = max(counts)
    tied = [i for i, c in enumerate(counts) if c == top]
    if len(options) == 2:
        if len(tied) == 1:
            winner = tied[0]
            if is_yes_no(options):
                return out | {"tag": TAG_PASSED if winner == 0 else TAG_DECLINED, "winner": winner}
            return out | {"tag": TAG_FINISHED, "winner": winner}
        if is_yes_no(options):
            return out | {"tag": TAG_DECLINED, "tie": tied}          # keine Mehrheit für Yes
        return out | {"tag": TAG_FINISHED, "tie": tied}
    if len(tied) == 1:
        return out | {"tag": TAG_FINISHED, "winner": tied[0]}
    if not runoff:
        return out | {"tag": TAG_FINISHED, "tie": tied, "runoff": tied}
    return out | {"tag": TAG_FINISHED, "tie": tied}


def bar(count: int, total: int, width: int = 12) -> str:
    filled = round(width * count / total) if total else 0
    return "█" * filled + "░" * (width - filled)


def eligible_at_end(kind: str, seats: Dict) -> int:
    """kind = wer abstimmt: senate (max. 2 je Allianz), admiral (1 je Allianz), role/everyone (1 je Person)."""
    if kind in ("admiral", "role", "everyone"):
        return len(seats)
    per: Dict[str, int] = {}
    for tag in seats.values():
        per[tag] = min(MAX_SEATS, per.get(tag, 0) + 1)
    return sum(per.values())


# ---------- Geheimhaltung ----------
KEY_ENV = "BOT401_VOTE_KEY_FILE"
KEY_PATHS = ("/run/secrets/bot401_vote_key",)
DEV_KEY_PATH = "/app/data/vote_key"           # nur Test-Server (BOT401_DEV_GUILD ohne BOT401_GUILD)


def load_key() -> Optional[bytes]:
    """32-Byte-Schlüssel (Base64 in einer Datei). Nie selbst erzeugen - fehlt er, gibt es keine Abstimmung."""
    paths = [os.environ[KEY_ENV]] if os.environ.get(KEY_ENV) else list(KEY_PATHS)
    if os.environ.get("BOT401_DEV_GUILD") and not os.environ.get("BOT401_GUILD"):
        paths.append(DEV_KEY_PATH)
    for path in paths:
        try:
            with open(path, encoding="ascii") as fh:
                key = base64.b64decode(fh.read().strip(), validate=True)
        except (OSError, ValueError):
            continue
        if len(key) == 32:
            return key
    return None


def key_check(key: bytes) -> str:
    """Prüfwert je Abstimmung: passt der Schlüssel noch zu den gespeicherten Stimmen?"""
    return hashlib.sha256(b"401-bot vote key check\0" + key).hexdigest()[:16]


def seal(key: bytes, vote_id: int, owner: str, choice: int) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    data = AESGCM(key).encrypt(nonce, str(choice).encode(), f"{vote_id}:{owner}".encode())
    return base64.b64encode(nonce + data).decode()


def unseal(key: bytes, vote_id: int, owner: str, sealed: str) -> int:
    """Wahl entschlüsseln; ValueError bei falschem Schlüssel oder vertauschtem Eintrag (AAD = Abstimmung + Sitz)."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = base64.b64decode(sealed)
    try:
        return int(AESGCM(key).decrypt(raw[:12], raw[12:], f"{vote_id}:{owner}".encode()).decode())
    except InvalidTag as exc:
        raise ValueError("bad key") from exc


# ---------- Notizen in den Diskussionskanälen (je Sprache; der Titel bleibt im Wortlaut des Urhebers) ----------
LANGUAGES = {"en": "English", "de": "Deutsch", "fr": "Français", "es": "Español", "it": "Italiano", "ru": "Русский"}
NOTES = {
    "proposal": {
        "en": "📝 New {kind} proposal: **{title}** - support or object in {channel}.",
        "de": "📝 Neuer Vorschlag ({kind}): **{title}** - unterstützen oder widersprechen in {channel}.",
        "fr": "📝 Nouvelle proposition ({kind}) : **{title}** - soutenir ou s'opposer dans {channel}.",
        "es": "📝 Nueva propuesta ({kind}): **{title}** - apoya u oponte en {channel}.",
        "it": "📝 Nuova proposta ({kind}): **{title}** - sostieni o opponiti in {channel}.",
        "ru": "📝 Новое предложение ({kind}): **{title}** - поддержать или возразить в {channel}.",
    },
    "start": {
        "en": "🗳️ Vote started: **{title}** - vote in {channel} until {end}.",
        "de": "🗳️ Abstimmung gestartet: **{title}** - abstimmen in {channel} bis {end}.",
        "fr": "🗳️ Vote ouvert : **{title}** - votez dans {channel} jusqu'au {end}.",
        "es": "🗳️ Votación iniciada: **{title}** - vota en {channel} hasta el {end}.",
        "it": "🗳️ Votazione aperta: **{title}** - vota in {channel} fino al {end}.",
        "ru": "🗳️ Голосование началось: **{title}** - голосуйте в {channel} до {end}.",
    },
    "rules": {
        "en": "📜 {ruleset} updated after the vote **{title}**: {link}",
        "de": "📜 {ruleset} nach der Abstimmung **{title}** aktualisiert: {link}",
        "fr": "📜 {ruleset} mis à jour après le vote **{title}** : {link}",
        "es": "📜 {ruleset} actualizado tras la votación **{title}**: {link}",
        "it": "📜 {ruleset} aggiornato dopo la votazione **{title}**: {link}",
        "ru": "📜 {ruleset} обновлены после голосования **{title}**: {link}",
    },
    "result": {
        "en": "📊 **{title}**: {result}. Details: {link}",
        "de": "📊 **{title}**: {result}. Details: {link}",
        "fr": "📊 **{title}** : {result}. Détails : {link}",
        "es": "📊 **{title}**: {result}. Detalles: {link}",
        "it": "📊 **{title}**: {result}. Dettagli: {link}",
        "ru": "📊 **{title}**: {result}. Подробности: {link}",
    },
}
KIND_WORDS = {
    "senate": {"en": "Senate", "de": "Senat", "fr": "Sénat", "es": "Senado", "it": "Senato", "ru": "Сенат"},
    "admiral": {"en": "Admirals", "de": "Admirale", "fr": "Amiraux", "es": "Almirantes", "it": "Ammiragli",
                "ru": "Адмиралы"},
}
RESULT_WORDS = {
    TAG_PASSED: {"en": "passed", "de": "angenommen", "fr": "adoptée", "es": "aprobada", "it": "approvata",
                 "ru": "принято"},
    TAG_DECLINED: {"en": "declined", "de": "abgelehnt", "fr": "rejetée", "es": "rechazada", "it": "respinta",
                   "ru": "отклонено"},
    TAG_QUORUM: {"en": "not valid - less than 51 % took part", "de": "ungültig - weniger als 51 % Beteiligung",
                 "fr": "non valable - moins de 51 % de participation", "es": "no válida - participación inferior al 51 %",
                 "it": "non valida - partecipazione inferiore al 51 %", "ru": "недействительно - участие менее 51 %"},
    TAG_WITHDRAWN: {"en": "withdrawn", "de": "zurückgezogen", "fr": "retirée", "es": "retirada", "it": "ritirata",
                    "ru": "отозвано"},
    "expired": {"en": "expired - not enough support", "de": "verfallen - zu wenig Unterstützung",
                "fr": "expirée - pas assez de soutien", "es": "caducada - apoyo insuficiente",
                "it": "scaduta - sostegno insufficiente", "ru": "истекло - недостаточно поддержки"},
    "cancelled": {"en": "cancelled by the admins", "de": "von den Admins abgebrochen", "fr": "annulée par les admins",
                  "es": "cancelada por los admins", "it": "annullata dagli admin", "ru": "отменено админами"},
    "winner": {"en": "result: {option}", "de": "Ergebnis: {option}", "fr": "résultat : {option}",
               "es": "resultado: {option}", "it": "risultato: {option}", "ru": "итог: {option}"},
    "tie": {"en": "tie", "de": "Gleichstand", "fr": "égalité", "es": "empate", "it": "parità", "ru": "ничья"},
    "runoff": {"en": "tie - run-off started", "de": "Gleichstand - Stichwahl gestartet",
               "fr": "égalité - second tour lancé", "es": "empate - segunda vuelta iniciada",
               "it": "parità - ballottaggio avviato", "ru": "ничья - начат второй тур"},
}


def note(event: str, lang: str, **values) -> str:
    lang = lang if lang in LANGUAGES else "en"
    if "kind" in values:
        values["kind"] = KIND_WORDS[values["kind"]][lang]
    return NOTES[event][lang].format(**values)


def result_word(key: str, lang: str, **values) -> str:
    lang = lang if lang in LANGUAGES else "en"
    return RESULT_WORDS[key][lang].format(**values)


def result_key(result: dict, options: List[str]) -> Tuple[str, dict]:
    """Schlüssel in RESULT_WORDS (+ Werte) für die Notiz zu einem Ergebnis."""
    if result["tag"] in (TAG_PASSED, TAG_DECLINED, TAG_QUORUM):
        return result["tag"], {}
    if result.get("runoff"):
        return "runoff", {}
    if result.get("winner") is not None:
        return "winner", {"option": options[result["winner"]]}
    return "tie", {}
