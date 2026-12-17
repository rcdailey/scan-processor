"""A replay compares against what was filed and ignores the batch's own filed documents."""

from pathlib import Path

from scan_processor.pages import KeptPage, PreparedBatch
from scan_processor.plan import DroppedDocument, FiledDocument, FilingPlan, validate
from scan_processor.replay import compare

BILL = "2024-03-15 Riverside Water - Water Bill.pdf"


def test_the_comparison_shows_same_and_changed_outcomes() -> None:
    filed = FilingPlan(
        [
            FiledDocument([1], "Home/120 Oak St", BILL),
            FiledDocument([2, 3], "Unfiled", "A - B.pdf"),
        ],
        [DroppedDocument([4], "not-a-document", "advertising insert")],
    )
    replayed = FilingPlan(
        [
            FiledDocument([1], "Home/120 Oak St", BILL),
            FiledDocument([2], "Health/Sam", "C - D.pdf"),
        ],
        [DroppedDocument([3, 4], "not-a-document", "advertising insert")],
    )
    assert compare(filed, replayed) == [
        f"same     page 1: Home/120 Oak St/{BILL}",
        "changed  page 2:",
        "  filed:  (split differently)",
        "  replay: Health/Sam/C - D.pdf",
        "changed  pages 2, 3:",
        "  filed:  Unfiled/A - B.pdf",
        "  replay: (split differently)",
        "changed  pages 3, 4:",
        "  filed:  (split differently)",
        "  replay: dropped (not-a-document: advertising insert)",
        "changed  page 4:",
        "  filed:  dropped (not-a-document: advertising insert)",
        "  replay: (split differently)",
    ]


def test_the_batch_s_own_filed_documents_do_not_count_against_a_replay(tmp_path: Path) -> None:
    (tmp_path / "Home" / "120 Oak St").mkdir(parents=True)
    (tmp_path / "Home" / "120 Oak St" / BILL).write_bytes(b"%PDF-1")
    own = frozenset({f"Home/120 Oak St/{BILL}"})
    proposal = {
        "documents": [
            {
                "pages": [1],
                "folder": "Home/120 Oak St",
                "name": BILL,
                "dispute_copies": [],
                "decisions": [],
            }
        ],
        "dropped": [
            {"pages": [2], "reason": "duplicate", "detail": "same bill", "matches": next(iter(own))}
        ],
        "notes": [],
    }
    pages = PreparedBatch([KeptPage(n, n, "front", "") for n in (1, 2)], [])
    plan = validate(proposal, pages, tmp_path, own)
    assert [d.path for d in plan.documents if d.unfiled_reason is None] == [
        f"Home/120 Oak St/{BILL}"
    ]
    assert plan.dropped == []
