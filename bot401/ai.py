"""
401-Bot - Google AI (Gemini) über die OpenAI-kompatible Schnittstelle (wie YATB, config/providers.toml).

Schlüssel GOOGLE_AI_KEY (Bezahl-Stufe; die Gratis-Stufe ist im EWR nicht zulässig). Antworten immer als JSON; was die
KI liefert, prüft der Aufrufer selbst - die KI löst nie eine Aktion aus.
"""
import asyncio
import json
import logging
import os
import secrets
from typing import Optional

import aiohttp

log = logging.getLogger("bot401.ai")
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.8-flash"
TIMEOUT = 90


class AIError(Exception):
    """reason: missing_key, quota, unavailable, bad_answer"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def key() -> Optional[str]:
    return (os.environ.get("GOOGLE_AI_KEY") or "").strip() or None


def model() -> str:
    return (os.environ.get("BOT401_AI_MODEL") or "").strip() or DEFAULT_MODEL


def nonce() -> str:
    return secrets.token_hex(4)


async def ask_json(system: str, user: str, effort: str = "low") -> dict:
    """Eine Anfrage, Antwort als JSON-Objekt. Ein zweiter Versuch bei Zeitüberschreitung, 5xx oder kaputtem JSON."""
    secret = key()
    if not secret:
        raise AIError("missing_key")
    body = {"model": model(), "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_object"}, "temperature": 0.2, "reasoning_effort": effort}
    headers = {"Authorization": f"Bearer {secret}"}
    last = "unavailable"
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
                async with session.post(f"{BASE_URL}/chat/completions", json=body, headers=headers) as resp:
                    if resp.status in (402, 429):
                        raise AIError("quota")
                    if resp.status >= 500:
                        last = "unavailable"
                        continue
                    if resp.status != 200:
                        log.warning("Gemini HTTP %s", resp.status)
                        raise AIError("unavailable")
                    data = await resp.json()
            usage = data.get("usage") or {}
            log.info("Gemini %s: %s in / %s out", model(), usage.get("prompt_tokens"), usage.get("completion_tokens"))
            content = data["choices"][0]["message"]["content"] or ""
            content = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            answer = json.loads(content)
            if isinstance(answer, dict):
                return answer
            last = "bad_answer"
        except AIError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, IndexError, TypeError, ValueError) as exc:
            log.warning("Gemini Versuch %s: %s", attempt + 1, type(exc).__name__)
            last = "bad_answer" if isinstance(exc, ValueError) else "unavailable"
    raise AIError(last)
