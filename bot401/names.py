"""401-Bot - Eingaben (Kürzel, Server, Name) und Nicknames (reine Logik ohne Discord-Aufrufe, gut testbar)."""
import re
from typing import Optional

from bot401.stfc import HOME_SERVER

MAX_NICK = 32                    # Discord-Grenze für Server-Nicknames
TAG_RE = re.compile(r"^[^\W_]{1,6}$")   # Buchstaben/Ziffern, auch Ø, Ä …
NICK_RE = re.compile(r"^(?:\[(\d{1,4})\]\s*)?(?:\[([^\W_]{1,6})\]\s*)?(.*)$", re.S)


def clean_tag(raw: str) -> Optional[str]:
    """Allianzkürzel: Klammern/Leerzeichen weg, Großbuchstaben. Leer -> None. Ungültig -> ValueError."""
    tag = (raw or "").strip().strip("[]()").strip().upper()
    if not tag:
        return None
    if not TAG_RE.fullmatch(tag):
        raise ValueError("tag")
    return tag


def clean_server(raw: str) -> Optional[int]:
    """Server-Nummer: "78", "S78", "[78]", "#78" -> 78. Leer -> None. Ungültig -> ValueError."""
    value = (raw or "").strip().strip("[]()#").strip().lstrip("sS").strip()
    if not value:
        return None
    if not value.isdigit() or not 1 <= int(value) <= 9999:
        raise ValueError("server")
    return int(value)


def clean_name(raw: str) -> str:
    name = " ".join((raw or "").split())
    if not name:
        raise ValueError("name")
    return name


def is_guest(server: Optional[int], tag: Optional[str] = None) -> bool:
    """Gast = Spieler eines anderen Servers. Server 401 (oder keine Angabe) ist Mitglied - auch ohne Allianz
    (Nutzer 2026-12-13); die Allianz spielt dafür keine Rolle."""
    return server is not None and server != HOME_SERVER


def nickname(server: Optional[int], tag: Optional[str], name: str) -> str:
    """`[TAG] Name`; Gäste von anderen Servern `[78] [TAG] Name` bzw. `[78] Name`. Zu lang -> Name kürzen."""
    prefix = f"[{server}] " if server and server != HOME_SERVER else ""
    prefix += f"[{tag}] " if tag else ""
    room = MAX_NICK - len(prefix)
    return prefix + (name if len(name) <= room else name[:room - 1].rstrip() + "…")


def split_nick(nick: str):
    """"[78] [ABC] Name" -> (78, "ABC", "Name"); fehlende Teile None. Kürzel in Großbuchstaben."""
    server, tag, name = NICK_RE.match((nick or "").strip()).groups()
    return (int(server) if server else None), (tag.upper() if tag else None), name.strip()
