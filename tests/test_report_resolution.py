"""To-do 35 (2026-12-20): Grund beim Abschluss einer RoE-Meldung - Pflichtauswahl im Formular, bei "Other" eigener Text;
steht in der Anfrage, im Thread, im Log und im Sheet. Automatische Abschlüsse: "No answer" / "Inactive"."""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from bot401 import db, sheets  # noqa: E402
from bot401.cogs import reports  # noqa: E402

GID = 77


def make_cog(tags_by_user):
    cog = reports.ReportsCog.__new__(reports.ReportsCog)
    cog.bot = MagicMock()
    cog.reporter_tags = AsyncMock(side_effect=lambda gid, uid: tags_by_user.get(uid, []))
    cog.pings = AsyncMock(return_value=[300])
    cog._log, cog._set_status_tag = AsyncMock(), AsyncMock()
    sheet = MagicMock(settings={}, queue_cells=AsyncMock())
    cog.bot.get_cog.return_value = sheet
    thread = MagicMock()
    thread.send = AsyncMock(return_value=MagicMock(id=4242))
    thread.edit = AsyncMock()
    thread.get_partial_message.return_value.edit = AsyncMock()
    thread.mention = "<#1>"
    cog._thread = AsyncMock(return_value=thread)
    return cog, sheet, thread


def inter(uid):
    i = MagicMock(guild_id=GID, locale="de", user=MagicMock(id=uid, mention=f"<@{uid}>"))
    i.guild.id = GID
    i.response.send_message, i.response.send_modal, i.response.defer = AsyncMock(), AsyncMock(), AsyncMock()
    i.response.is_done.return_value = False
    i.followup.send = AsyncMock()
    i.message = None
    return i


def new_report():
    db.init()
    rid = db.create_report_sync(GID, 10, "ALP", "BRV", "Zed", "UPC", "text")
    db.update_report_sync(rid, thread_id=555, starter_id=556, unrepresented=0)
    return db.get_report_sync(rid)


class TextTests(unittest.TestCase):
    def test_resolution_text(self):
        self.assertEqual(reports.resolution_text("Apology Sent"), "Apology Sent")
        self.assertEqual(reports.resolution_text("Apology Sent", "in alliance chat"), "Apology Sent - in alliance chat")
        self.assertEqual(reports.resolution_text("Other", "talked  it out"), "Other: talked  it out")

    def test_modal_offers_all_reasons_in_the_users_language(self):
        async def build():
            return reports.ResolveModal(MagicMock(), 1, "de")
        modal = asyncio.run(build())
        self.assertEqual([o.value for o in modal.reason.options], list(reports.RESOLUTIONS))
        self.assertEqual(modal.reason.options[0].label, "Entschuldigung erfolgt")
        self.assertIn("Resolution", sheets.HEADERS[sheets.REPORTS])


class FlowTests(unittest.TestCase):
    def test_other_needs_details(self):
        async def run():
            modal = reports.ResolveModal(MagicMock(create_close=AsyncMock()), 1, "en")
            modal.reason._values = ["Other"]                              # wie nach der Auswahl in Discord
            modal.details._value = "  "
            i = inter(100)
            await modal.on_submit(i)
            return modal, i
        modal, i = asyncio.run(run())
        modal.cog.create_close.assert_not_awaited()
        self.assertIn("**Sonstiges**", i.response.send_message.await_args.args[0])

    def test_agreed_close_carries_the_reason_everywhere(self):
        report = new_report()
        cog, sheet, thread = make_cog({100: ["ALP"], 200: ["BRV"]})
        i = inter(100)
        asyncio.run(cog.request_close(i, report["id"]))
        self.assertIsInstance(i.response.send_modal.await_args.args[0], reports.ResolveModal)
        asyncio.run(cog.create_close(inter(100), report["id"], "Apology Sent"))
        request = db.open_close_request_sync(report["id"])
        self.assertEqual(request["resolution"], "Apology Sent")
        self.assertIn("Reason: **Apology Sent**", thread.send.await_args.args[0])
        i = inter(100)                                                   # zweite Anfrage: gleich abgewiesen
        asyncio.run(cog.request_close(i, report["id"]))
        i.response.send_modal.assert_not_awaited()

        answer = inter(200)
        answer.message = MagicMock(content="ask", edit=AsyncMock())
        asyncio.run(cog.answer_close(answer, "agree", request["id"]))
        self.assertEqual(db.get_report_sync(report["id"])["status"], "resolved")
        self.assertIn("Reason: **Apology Sent**", thread.send.await_args.args[0])
        cells = sheet.queue_cells.await_args.args[2]
        self.assertEqual((cells["Status"], cells["Resolution"]), ("resolved", "Apology Sent"))
        fields = {f.name: f.value for f in cog._log.await_args.args[2].fields}
        self.assertEqual(fields["📋 Resolution"], "Apology Sent")

    def test_no_answer_and_inactive(self):
        report = new_report()
        cog, sheet, thread = make_cog({100: ["ALP"]})
        asyncio.run(cog.create_close(inter(100), report["id"], "Other: talked it out"))
        request = db.open_close_request_sync(report["id"])
        asyncio.run(cog.resolve(MagicMock(id=GID), report, request, None, None))
        self.assertEqual(sheet.queue_cells.await_args.args[2]["Resolution"], "No answer (proposed: Other: talked it out)")

        report = new_report()
        asyncio.run(cog.close_unsolved(MagicMock(id=GID), report, thread, 14))
        self.assertEqual(sheet.queue_cells.await_args.args[2]["Resolution"], "Inactive")

    def test_old_requests_without_reason(self):
        report = new_report()
        cog, sheet, _ = make_cog({})
        rid = db.create_close_request_sync(report["id"], "reporter", 100)       # vor dem Update angelegt
        asyncio.run(cog.resolve(MagicMock(id=GID), report, db.get_close_request_sync(rid), MagicMock(mention="x"), None))
        self.assertEqual(sheet.queue_cells.await_args.args[2]["Resolution"], "not given")


if __name__ == "__main__":
    unittest.main()
