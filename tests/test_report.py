"""The report lists everything a person may need to check against the paper."""

from scan_processor.batches import BatchState
from scan_processor.pages import DroppedPage, KeptPage, PreparedBatch
from scan_processor.plan import DroppedDocument, FiledDocument, FilingPlan
from scan_processor.report import failure_report, filed_report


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

    message = filed_report(state, batch, plan, "0123456789abcdef")
    body = message.get_content()
    assert message["Subject"] == "Scan filed: 2 documents"
    for expected in (
        "Home/120 Oak St/2024-08-01 Pool Builder - Invoice.pdf",
        "New folder: Home/120 Oak St",
        "Copy in dispute: Legal/2024-07 Plaster Dispute/",
        "Decision: filed with the residence, not the pool project",
        "Reason: no area fits",
        "sheet 1 back: blank",
        "sheet 4 front: fed twice (same as sheet 3)",
        "page 3 (sheet 3 front): duplicate of Home/old.pdf (same invoice)",
        "OpenCloud was unavailable",
        "processor build 0123456789ab",
        "scan-processor replay 2026-12-10_182400",
    ):
        assert expected in body, expected


def test_a_failed_batch_asks_for_attention() -> None:
    state = BatchState("2026-12-10_182400", "x", "now")
    state.fail("PdfError: unable to read the scan\nmore detail")
    message = failure_report(state, "0123456789abcdef")
    assert message["Subject"] == "Scan needs attention: PdfError: unable to read the scan"
    assert "tried again" in message.get_content()
