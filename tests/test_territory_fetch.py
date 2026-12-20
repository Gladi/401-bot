"""To-do 30 (2026-12-20): Downloads ganz lesen (nicht nur den ersten Puffer) und abgeschnittene Symbole neu laden."""
import asyncio
import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock

import _testenv  # noqa: F401

from PIL import Image  # noqa: E402

from bot401 import territory as tt  # noqa: E402


def png(size=64) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (size, size), (200, 30, 30, 255)).save(buf, "PNG")
    return buf.getvalue()


class FakeContent:
    def __init__(self, data: bytes, chunk: int):
        self.data, self.chunk = data, chunk

    async def read(self, n=-1):                      # wie aiohttp: nur der erste Puffer
        return self.data[:self.chunk]

    async def iter_chunked(self, n):
        for i in range(0, len(self.data), self.chunk):
            yield self.data[i:i + self.chunk]


class FakeResp:
    def __init__(self, data: bytes, chunk=1000, status=200, content_type="image/png"):
        self.content, self.status, self.content_type, self.url = FakeContent(data, chunk), status, content_type, "x"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FetchTests(unittest.TestCase):
    def test_limited_reads_everything(self):
        data = os.urandom(50_000)
        self.assertEqual(asyncio.run(tt._limited(FakeResp(data), 100_000)), data)
        with self.assertRaises(ValueError):
            asyncio.run(tt._limited(FakeResp(data), 10_000))

    def test_png_check(self):
        good = png()
        self.assertTrue(tt._png_ok(good))
        self.assertFalse(tt._png_ok(good[:len(good) // 2]))
        self.assertFalse(tt._png_ok(b"not a png"))

    def test_broken_icon_is_loaded_again_good_one_kept(self):
        good = png(200)
        with tempfile.TemporaryDirectory() as d:
            old_dir, tt.ICON_DIR = tt.ICON_DIR, d
            try:
                with open(os.path.join(d, "a.png"), "wb") as fh:
                    fh.write(good[:len(good) // 2])      # abgeschnitten wie 2026-12-12
                with open(os.path.join(d, "b.png"), "wb") as fh:
                    fh.write(good)
                m = MagicMock()
                m.resources = {"T1": ["1", "2"]}
                m.materials = {"1": {"path": "assets/a.png"}, "2": {"path": "assets/b.png"}}
                session = MagicMock()
                session.get = MagicMock(side_effect=lambda *a, **k: FakeResp(good, chunk=700))
                self.assertEqual(asyncio.run(tt.fetch_icons(session, m)), 1)
                self.assertEqual(session.get.call_count, 1)          # nur das kaputte Symbol
                with open(os.path.join(d, "a.png"), "rb") as fh:
                    self.assertEqual(fh.read(), good)
            finally:
                tt.ICON_DIR = old_dir


if __name__ == "__main__":
    unittest.main()
