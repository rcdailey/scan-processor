"""The report lists everything a person may need to check against the paper."""

import re
import socket
from email.message import EmailMessage
from html import unescape

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import Envelope

from scan_processor.batches import BatchState
from scan_processor.pages import DroppedPage, KeptPage, NoteCard, PreparedBatch
from scan_processor.plan import DroppedDocument, FiledDocument, FilingPlan, NoteReading
from scan_processor.report import Mailer, failure_report, filed_report


def test_the_report_lists_filings_copies_unfiled_drops_and_delays() -> None:
    state = BatchState("2026-12-10_182400", "x", "2026-12-10T18:24:00+00:00")
    state.delays.append("2026-12-10 18:30 UTC: OpenCloud was unavailable")
    batch = PreparedBatch(
        pages=[KeptPage(n, n, "front", "") for n in (1, 2, 3)],
        dropped=[
            DroppedPage(1, "back", "blank", "no marks found"),
            DroppedPage(4, "front", "double-feed", "same as sheet 3"),
        ],
    )
    plan = FilingPlan(
        documents=[
            FiledDocument(
                [1],
                "Home/120 Oak St",
                "2024-08-01 Pool Builder - Invoice.pdf",
                created_folders=["Home/120 Oak St"],
                dispute_copies=[
                    "Legal/2024-07 Plaster Dispute/2024-08-01 Pool Builder - Invoice.pdf"
                ],
                decisions=["filed with the residence, not the pool project"],
            ),
            FiledDocument(
                [2], "Unfiled", "Unknown - Scanned Document.pdf", unfiled_reason="no area fits"
            ),
        ],
        dropped=[DroppedDocument([3], "duplicate", "same invoice", "Home/old.pdf")],
    )

    link = "https://cloud.test/f/abc"
    links = {"Home/120 Oak St/2024-08-01 Pool Builder - Invoice.pdf": link}
    message = filed_report(state, batch, plan, "0123456789abcdef", links)
    assert message["Subject"] == "Scan filed: 2 documents, 1 needs sorting"
    text, _ = parts(message)
    assert f"Open: {link}" in text
    html_body = message.get_body(("html",))
    assert html_body is not None
    assert f'<a href="{link}"' in html_body.get_content()
    for expected in (
        "2024-08-01 Pool Builder - Invoice.pdf",
        "in Home/120 Oak St",
        "Page 1 (sheet 1, front)",
        "New folder: Home/120 Oak St",
        "Copy in dispute: Legal/2024-07 Plaster Dispute/",
        "filed with the residence, not the pool project",
        "Sent to Unfiled",
        "Reason: no area fits",
        "Fed twice: same as sheet 3",
        "Duplicate of Home/old.pdf",
        "same invoice",
        "OpenCloud was unavailable",
        "processor build 0123456789ab",
        "scan-processor replay 2026-12-10_182400",
    ):
        for part in parts(message):
            assert expected in part, expected


def test_blank_sides_are_counted_in_the_summary_not_listed() -> None:
    state = BatchState("2026-12-10_182400", "x", "2026-12-10T18:24:00+00:00")
    plan = FilingPlan([FiledDocument([1, 2, 3], "Money", "A - B.pdf")], [])

    def report_with(blank_sheets: list[int]) -> tuple[str, str]:
        batch = PreparedBatch(
            pages=[KeptPage(n, n, "front", "") for n in (1, 2, 3)],
            dropped=[DroppedPage(s, "back", "blank", "no marks found") for s in blank_sheets],
        )
        return parts(filed_report(state, batch, plan, "0123456789abcdef", {}))

    for part in report_with([1, 2, 3]):
        assert "3 pages with content, 3 blank sides dropped." in part
        assert "Sheet 1 back" not in part
        assert "Dropped" not in part
    for part in report_with([2]):
        assert "3 pages with content, 1 blank side dropped." in part
    for part in report_with([]):
        assert "3 pages with content." in part


def test_pages_name_their_sheets_and_sides() -> None:
    state = BatchState("2026-12-10_182400", "x", "2026-12-10T18:24:00+00:00")
    sides = [(1, "front"), (1, "back"), (2, "front"), (2, "back"), (3, "front"), (5, "back")]
    batch = PreparedBatch(
        pages=[KeptPage(n, sheet, side, "") for n, (sheet, side) in enumerate(sides, 1)],
        dropped=[],
    )
    plan = FilingPlan([FiledDocument([1, 2, 3, 4, 5, 6], "Money", "A - B.pdf")], [])
    message = filed_report(state, batch, plan, "0123456789abcdef", {})
    assert message["Subject"] == "Scan filed: 1 document"
    text, _ = parts(message)
    assert "Pages 1-6 (sheets 1-2, both sides; sheet 3, front; sheet 5, back)" in text


def test_the_report_shows_each_note_card_and_the_pages_it_covered() -> None:
    state = BatchState("2026-12-10_182400", "x", "2026-12-10T18:24:00+00:00")
    batch = PreparedBatch(
        pages=[KeptPage(n, sheet, "front", "") for n, sheet in ((1, 2), (2, 3))],
        dropped=[],
        notes=[NoteCard(1, 1, ["note-01-front.png"]), NoteCard(4, 3, [])],
    )
    plan = FilingPlan(
        [FiledDocument([1, 2], "Legal/2026-11 Smith Case", "A - B.pdf")],
        [],
        [
            NoteReading(1, 1, [1, 2], "Defendant evidence packet, keep together"),
            NoteReading(2, 4, [], ""),
        ],
    )
    message = filed_report(state, batch, plan, "0123456789abcdef", {})
    for part in parts(message):
        assert "4 sheets" in part
        for expected in (
            "Notes",
            "Note card on sheet 1",
            "Pages 1-2 (sheets 2-3, front)",
            "Defendant evidence packet, keep together",
            "Note card on sheet 4",
            "No pages followed it",
            "Nothing written; divider only",
        ):
            assert expected in part, expected


def test_a_failed_batch_asks_for_attention() -> None:
    state = BatchState("2026-12-10_182400", "x", "2026-12-10T18:24:00+00:00")
    state.fail("PdfError: unable to read the scan\nmore detail")
    message = failure_report(state, "0123456789abcdef")
    assert message["Subject"] == "Scan needs attention: PdfError: unable to read the scan"
    for part in parts(message):
        assert "tried again" in part
        assert "more detail" in part


def test_the_report_reaches_every_recipient() -> None:
    recipients = ["a@example.test", "b@example.test"]
    received: list[Envelope] = []

    class Record:
        async def handle_DATA(self, server: object, session: object, envelope: Envelope) -> str:
            received.append(envelope)
            return "250 OK"

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    relay = Controller(Record(), hostname="127.0.0.1", port=port)
    relay.start()
    try:
        state = BatchState("2026-12-10_182400", "x", "2026-12-10T18:24:00+00:00")
        state.fail("PdfError: unable to read the scan")
        mailer = Mailer("127.0.0.1", port, "scans@example.test", recipients)
        mailer.send(failure_report(state, "0123456789abcdef"))
    finally:
        relay.stop()

    [envelope] = received
    assert envelope.rcpt_tos == recipients
    assert envelope.mail_from == "scans@example.test"


def parts(message: EmailMessage) -> tuple[str, str]:
    """The plain-text body and the HTML body with its tags removed and entities decoded."""
    text = message.get_body(("plain",))
    html = message.get_body(("html",))
    assert text is not None
    assert html is not None
    return text.get_content(), unescape(re.sub(r"<[^>]+>", " ", html.get_content()))
