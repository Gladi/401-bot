"""Test-Helfer: DraftCog ohne __init__/Discord-Bot, aber mit allen Laufzeit-Attributen."""
import asyncio

from bot401.cogs import draft


def make_cog(**attrs) -> draft.DraftCog:
    c = draft.DraftCog.__new__(draft.DraftCog)
    c.bot = None
    c.map = None
    c.lock = asyncio.Lock()
    c.start_lock = asyncio.Lock()
    c.search = asyncio.Semaphore(2)
    c._fill_before = {}
    c.launching = set()
    for key, value in attrs.items():
        setattr(c, key, value)
    return c
