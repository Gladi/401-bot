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
    c._stalled = {}
    c._turn_opened = {}
    c._restart_tasks = set()
    c._restart_vote_ids = set()
    c._health_at = {}
    c._retired = set()
    c._offering = {}
    c.rule_hours = None
    c._rules_at = {}
    for key, value in attrs.items():
        setattr(c, key, value)
    return c
