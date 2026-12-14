"""
401-Bot - Spiele im Off-Topic-Bereich (Paket 10): Regeln ohne Discord-Aufrufe, gut testbar.

- Counting forever: jeder Beitrag beginnt mit der nächsten Zahl (oder einer Rechnung), Kommentar danach erlaubt
- GIF-Battle: nur Beiträge mit GIF
- One-word story: genau ein Wort pro Beitrag
"""
import re
from typing import Iterable, Optional, Tuple

from .counting import parse_count_message

# ---------- Counting ----------
def parse_count(text: str) -> Optional[int]:
    """Die Zahl, wenn der Beitrag gültig ist ("99", "99 yay", "100/2 half way", "13, the wild"), sonst None
    ("1,000", "12abc", "hello", "42 https://…"). Regeln: counting.py."""
    result = parse_count_message(text)
    return result.number if result.violation is None else None


def count_verdict(text: str, expected: int, author_id: int, last_author_id: Optional[int], exempt: bool,
                  media: bool = False) -> Tuple[str, Optional[str]]:
    """(Urteil, Grund). Urteile: ok (zählt), twice (gleiche Person zweimal hintereinander), repeat (die zuletzt
    gezählte Zahl noch einmal, z. B. zwei tippen gleichzeitig), reject (richtige Zahl mit Link/Bild/Sticker/über 500
    Zeichen - Grund media/link/too_long), start (falscher Beitrag, solange in der neuen Runde noch nichts gezählt ist -
    z. B. "1001" direkt nach dem Bruch), ignore (Admins/Moderatoren: alles außer der richtigen Zahl wird übergangen),
    break (Kette reißt). twice, repeat, reject und start: löschen + Hinweis, die Kette bleibt."""
    result = parse_count_message(text, has_attachments=media)
    number = result.number
    if number == expected:
        if author_id == last_author_id and not exempt:
            return "twice", None
        if result.violation is not None:
            return ("ignore" if exempt else "reject"), result.violation
        return "ok", None
    if exempt:
        return "ignore", None
    if expected == 1:
        return "start", result.error or result.violation
    if number == expected - 1:
        return "repeat", None
    return "break", result.error or result.violation


def shame_board(counts: Iterable[tuple], limit: int = 10) -> list:
    """(user_id, Anzahl) absteigend, bei Gleichstand nach ID - die ersten limit."""
    return sorted(((u, n) for u, n in counts if n > 0), key=lambda x: (-x[1], x[0]))[:limit]


# ---------- GIF-Battle ----------
GIF_HOSTS = ("tenor.com", "giphy.com", "klipy.com", "gfycat.com")
URL_RE = re.compile(r"https?://\S+", re.I)


def attachment_is_gif(content_type: Optional[str], filename: str, animated: bool) -> bool:
    """GIF oder animiertes WebP/PNG (Discord setzt dafür das Merkmal "animated")."""
    content_type = (content_type or "").lower()
    return content_type == "image/gif" or filename.lower().endswith(".gif") or (
        animated and content_type in ("image/webp", "image/png", "image/apng"))


def embed_is_gif(kind: Optional[str], url: Optional[str], provider: Optional[str]) -> bool:
    """Link-Vorschau: Discords GIF-Auswahl liefert "gifv" (Tenor, Klipy, Giphy), direkte .gif-Links "image"."""
    kind, url, provider = (kind or "").lower(), (url or "").lower(), (provider or "").lower()
    if kind == "gifv":
        return True
    if url.split("?")[0].endswith(".gif"):
        return True
    return kind in ("image", "video") and any(h.split(".")[0] in provider or h in url for h in GIF_HOSTS)


def may_still_get_preview(text: str) -> bool:
    """Ein Link ohne Vorschau: Discord liefert sie oft erst Sekunden später nach - kurz warten und erneut prüfen."""
    return bool(URL_RE.search(text or ""))


# ---------- One-word story ----------
MAX_WORD = 30
OPEN = "\"'„“«‹(["
CLOSE = ".,!?;:…\"'”»›)]"
WORD_RE = re.compile(rf"[{re.escape(OPEN)}]*[^\W_](?:[\w'’-]*[^\W_])?[{re.escape(CLOSE)}]*")


def one_word(text: str) -> bool:
    """Genau ein Wort: keine Leerzeichen, höchstens 30 Zeichen, keine Links, Erwähnungen oder Emojis. Satzzeichen am
    Wort ("end.", "„Hello"), Apostroph ("don't") und Bindestrich ("well-known") sind erlaubt."""
    text = (text or "").strip()
    if not text or len(text) > MAX_WORD or any(c.isspace() for c in text) or "://" in text or "<" in text:
        return False
    return bool(WORD_RE.fullmatch(text))
