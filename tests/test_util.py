"""Gemeinsame Hilfen: Schleifen laufen nach einem Fehler weiter (offline)."""
import asyncio
import re
import unittest
from pathlib import Path

import _testenv  # noqa: F401

from discord.ext import tasks  # noqa: E402

from bot401.util import loop_safe  # noqa: E402

PACKAGE = Path(__file__).resolve().parent.parent / "bot401"


class LoopSafeTests(unittest.TestCase):
    def test_error_is_logged_not_raised(self):
        @loop_safe
        async def body():
            raise RuntimeError("boom")

        with self.assertLogs("bot401", level="ERROR") as logs:
            self.assertIsNone(asyncio.run(body()))
        self.assertIn("body", logs.output[0])

    def test_loop_keeps_running_after_error(self):
        runs = []

        @tasks.loop(seconds=0.01)
        @loop_safe
        async def body():
            runs.append(1)
            if len(runs) == 1:
                raise RuntimeError("first run fails")
            if len(runs) == 3:
                body.stop()

        async def main():
            body.start()
            await asyncio.wait_for(asyncio.shield(body.get_task()), 2)

        with self.assertLogs("bot401", level="ERROR"):
            asyncio.run(main())
        self.assertEqual(len(runs), 3)

    def test_every_loop_is_wrapped(self):
        """Jede tasks.loop im Bot trägt direkt darunter @loop_safe."""
        found = 0
        for path in PACKAGE.rglob("*.py"):
            lines = path.read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if re.match(r"\s*@tasks\.loop\(", line):
                    found += 1
                    self.assertEqual(lines[i + 1].strip(), "@loop_safe", f"{path.name}:{i + 1}")
        self.assertEqual(found, 12)


if __name__ == "__main__":
    unittest.main()
