"""The filing plan holds every proposal to the standard before anything is uploaded."""

import re
from pathlib import Path
from typing import Any

import pytest

from scan_processor.pages import KeptPage, NoteCard, PreparedBatch
from scan_processor.plan import FALLBACK_NAME, NOT_REPORTED, NoteReading, PlanError, validate

BILL = "2024-03-15 Riverside Water - Water Bill.pdf"


@pytest.fixture
def mirror(tmp_path: Path) -> Path:
    root = tmp_path / "documents"
    for folder in (
        "Home/120 Oak St",
        "Health/Sam/2024-05 Knee Surgery",
        "Legal/2024-07 Pool Builder Plaster Dispute",
        "Legal/2023-01 Closed Dispute/evidence",
        "Taxes/2024",
    ):
        (root / folder).mkdir(parents=True)
    (root / "Home/120 Oak St" / BILL).write_bytes(b"%PDF-1")
    return root


def document(
    folder: str, name: str = BILL, pages: list[int] | None = None, **extra: Any
) -> dict[str, Any]:
    return {
        "pages": pages or [1],
        "folder": folder,
        "name": name,
        "dispute_copies": extra.get("dispute_copies", []),
        "decisions": extra.get("decisions", ["chose the residence by service address"]),
    }


def proposal(
    *documents: dict[str, Any],
    dropped: list[dict[str, Any]] | None = None,
    notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {"documents": list(documents), "dropped": dropped or [], "notes": notes or []}


def batch(count: int, *cards: NoteCard) -> PreparedBatch:
    """`count` kept pages, one per sheet, with `cards` among them."""
    return PreparedBatch([KeptPage(n, n, "front", "") for n in range(1, count + 1)], [], [*cards])


def test_a_valid_document_is_filed_as_proposed(mirror: Path) -> None:
    name = "2024-04-15 Riverside Water - Water Bill.pdf"
    plan = validate(proposal(document("Home/120 Oak St", name)), batch(1), mirror)
    [filed] = plan.documents
    assert filed.path == f"Home/120 Oak St/{name}"
    assert filed.unfiled_reason is None
    assert filed.created_folders == []
    assert filed.decisions == ["chose the residence by service address"]


@pytest.mark.parametrize(
    ("folder", "name", "reason"),
    [
        ("Bills", BILL, "not one of the standard's areas"),
        ("Health/Sam/2024-05 Knee Surgery/Bills", BILL, "deeper than"),
        ("Legal/2023-01 Closed Dispute/evidence", BILL, "inside a matter"),
        ("Health/Sam/Bills", BILL, "neither a subject folder nor a matter"),
        ("Money/Checking", BILL, "neither a subject folder nor a matter"),
        ("Taxes/Tax Year 2025", BILL, "four-digit tax year"),
        ("Home/../Secrets", BILL, "not a valid folder path"),
        ("Home/120 Oak St", "2024-02-30 Riverside Water - Water Bill.pdf", "not a real date"),
        ("Home/120 Oak St", "03-15-2024 Riverside Water - Water Bill.pdf", "YYYY-MM-DD"),
        ("Home/120 Oak St", "2024-03-15 Riverside Water Bill.pdf", "'<date> <Source>"),
        ("Home/120 Oak St", "2024-03-15 Riverside Water: Water Bill.pdf", "character"),
        ("Home/120 Oak St", "2024-03-15 Riverside Water - Water Bill.PDF", "lowercase .pdf"),
    ],
)
def test_a_document_breaking_the_standard_goes_to_unfiled(
    mirror: Path, folder: str, name: str, reason: str
) -> None:
    plan = validate(proposal(document(folder, name)), batch(1), mirror)
    [filed] = plan.documents
    assert filed.folder == "Unfiled"
    assert filed.unfiled_reason is not None
    assert reason in filed.unfiled_reason
    assert filed.created_folders == ["Unfiled"]


def test_an_invalid_name_falls_back_to_a_valid_one(mirror: Path) -> None:
    plan = validate(proposal(document("Bills", "bill.PDF")), batch(1), mirror)
    assert plan.documents[0].name == FALLBACK_NAME


def test_allowed_new_folders_are_created(mirror: Path) -> None:
    plan = validate(
        proposal(
            document("Pets/Rex/2025-01 Adoption", "2025-01-04 City Shelter - Adoption Record.pdf"),
            document("Taxes/2025", "2026-01-20 Employer - W-2.pdf", pages=[2]),
        ),
        batch(2),
        mirror,
    )
    pets, taxes = plan.documents
    assert pets.created_folders == ["Pets", "Pets/Rex", "Pets/Rex/2025-01 Adoption"]
    assert pets.unfiled_reason is None
    assert taxes.created_folders == ["Taxes/2025"]


def test_a_taken_name_gets_a_number(mirror: Path) -> None:
    plan = validate(
        proposal(document("Home/120 Oak St"), document("Home/120 Oak St", pages=[2])),
        batch(2),
        mirror,
    )
    names = [d.name for d in plan.documents]
    assert names == [
        "2024-03-15 Riverside Water - Water Bill (2).pdf",
        "2024-03-15 Riverside Water - Water Bill (3).pdf",
    ]


def test_dispute_copies_go_only_to_existing_dispute_matters(mirror: Path) -> None:
    plan = validate(
        proposal(
            document(
                "Home/120 Oak St",
                "2024-08-01 Pool Builder - Invoice.pdf",
                dispute_copies=[
                    "Legal/2024-07 Pool Builder Plaster Dispute",
                    "Legal/2099-01 Imaginary Dispute",
                ],
            )
        ),
        batch(1),
        mirror,
    )
    [filed] = plan.documents
    assert filed.dispute_copies == [
        "Legal/2024-07 Pool Builder Plaster Dispute/2024-08-01 Pool Builder - Invoice.pdf"
    ]
    assert any("2099-01 Imaginary Dispute" in note for note in filed.notes)


def test_a_duplicate_is_dropped_only_when_its_match_exists(mirror: Path) -> None:
    dropped = [
        {
            "pages": [1],
            "reason": "duplicate",
            "detail": "rescan",
            "matches": f"Home/120 Oak St/{BILL}",
        },
        {"pages": [2], "reason": "duplicate", "detail": "rescan", "matches": "Home/nowhere.pdf"},
        {"pages": [3], "reason": "not-a-document", "detail": "advertising insert", "matches": None},
    ]
    plan = validate(proposal(dropped=dropped), batch(3), mirror)
    assert [(d.pages, d.reason) for d in plan.dropped] == [
        ([1], "duplicate"),
        ([3], "not-a-document"),
    ]
    [kept] = plan.documents
    assert kept.pages == [2]
    assert kept.folder == "Unfiled"


@pytest.mark.parametrize(
    ("pages", "message"),
    [
        ([[1]], "pages [2] are not assigned"),
        ([[1, 2], [2]], "more than once"),
        ([[1, 2, 3]], "do not exist"),
    ],
)
def test_page_assignment_errors_reject_the_proposal(
    mirror: Path, pages: list[list[int]], message: str
) -> None:
    documents = [document("Home/120 Oak St", pages=p) for p in pages]
    with pytest.raises(PlanError, match=re.escape(message)):
        validate(proposal(*documents), batch(2), mirror)


# Pages 1-4 with a written card before page 2 and a blank card before page 4.
CARDS = (NoteCard(2, 2, ["note-01-front.png"]), NoteCard(4, 4, []))


@pytest.mark.parametrize(
    ("documents", "dropped"),
    [
        ([[1, 2], [3], [4]], []),
        ([[1], [2]], [[3, 4]]),
    ],
    ids=["document", "drop"],
)
def test_a_group_across_a_note_card_rejects_the_proposal(
    mirror: Path, documents: list[list[int]], dropped: list[list[int]]
) -> None:
    drops = [
        {"pages": p, "reason": "not-a-document", "detail": "insert", "matches": None}
        for p in dropped
    ]
    filed = [document("Home/120 Oak St", pages=p) for p in documents]
    with pytest.raises(PlanError, match="note card"):
        validate(proposal(*filed, dropped=drops), batch(4, *CARDS), mirror)


def test_note_cards_divide_the_plan_and_keep_their_readings(mirror: Path) -> None:
    filed = [document("Home/120 Oak St", pages=p) for p in ([1], [2, 3], [4])]
    plan = validate(
        proposal(*filed, notes=[{"card": 1, "reading": " Evidence packet "}]),
        batch(4, *CARDS),
        mirror,
    )
    assert [d.pages for d in plan.documents] == [[1], [2, 3], [4]]
    assert plan.notes == [
        NoteReading(1, 2, [2, 3], "Evidence packet"),
        NoteReading(2, 4, [4], ""),
    ]


def test_a_note_the_agent_did_not_read_says_so(mirror: Path) -> None:
    plan = validate(proposal(document("Home/120 Oak St")), batch(1, *CARDS[:1]), mirror)
    assert plan.notes == [NoteReading(1, 2, [], NOT_REPORTED)]
