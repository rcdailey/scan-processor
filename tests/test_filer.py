"""Filing uploads each planned document once, across crashes, and never overwrites."""

from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import SharedSpace

from scan_processor.batches import BatchState
from scan_processor.filer import Filer, FilingError
from scan_processor.plan import FiledDocument, FilingPlan

pytestmark = pytest.mark.opencloud

BILL = "2024-03-15 Riverside Water - Water Bill.pdf"
DISPUTE = "Legal/2024-07 Pool Builder Plaster Dispute"


class Crash(Exception):
    pass


def plan() -> FilingPlan:
    return FilingPlan(
        documents=[
            FiledDocument(
                [1],
                "Home/120 Oak St",
                BILL,
                created_folders=["Home", "Home/120 Oak St"],
                dispute_copies=[f"{DISPUTE}/{BILL}"],
            ),
            FiledDocument(
                [2], "Unfiled", "Unknown - Scanned Document.pdf", created_folders=["Unfiled"]
            ),
        ],
        dropped=[],
    )


def files(tmp_path: Path) -> list[Path]:
    paths = []
    for number in (1, 2):
        path = tmp_path / f"document-{number}.pdf"
        path.write_bytes(b"%PDF-1.7\n" + bytes([number]) * 5000)
        paths.append(path)
    return paths


def pdf_count(space: SharedSpace, folder: str) -> int:
    response = space.admin.request("PROPFIND", space.dav(folder), headers={"Depth": "1"})
    response.raise_for_status()
    return response.text.count(".pdf</d:href>")


def saver(crash_after: int | None) -> Callable[[BatchState], None]:
    saved = 0

    def save(_: BatchState) -> None:
        nonlocal saved
        saved += 1
        if crash_after is not None and saved == crash_after:
            raise Crash

    return save


def head(space: SharedSpace, path: str) -> int:
    return space.admin.request("HEAD", space.dav(path)).status_code


@pytest.fixture
def prepared_space(opencloud: SharedSpace) -> SharedSpace:
    opencloud.admin.request("MKCOL", opencloud.dav("Legal")).raise_for_status()
    opencloud.admin.request("MKCOL", opencloud.dav(DISPUTE)).raise_for_status()
    return opencloud


async def test_documents_land_at_their_planned_paths(
    prepared_space: SharedSpace, tmp_path: Path
) -> None:
    space = prepared_space
    filer = Filer(f"{space.url}{space.dav()}", space.user, space.app_token)
    state = BatchState("2026-12-10_182400", "x", "now")
    await filer.file(plan(), files(tmp_path), state, saver(None))
    filed = [d.path for d in plan().documents]
    links = await filer.links([*filed, "Home/never filed.pdf"])
    await filer.aclose()

    assert head(space, f"Home/120 Oak St/{BILL}") == 200
    assert head(space, f"{DISPUTE}/{BILL}") == 200
    assert head(space, "Unfiled/Unknown - Scanned Document.pdf") == 200
    # The report links each filed document; a path that is not there gets no link.
    assert sorted(links) == sorted(filed)
    assert all(link.startswith(f"{space.url}/f/") for link in links.values())


@pytest.mark.parametrize("crash_after", [1, 2, 3, 4, 5])
async def test_resuming_after_a_crash_files_each_document_once(
    prepared_space: SharedSpace, tmp_path: Path, crash_after: int
) -> None:
    space = prepared_space
    filer = Filer(f"{space.url}{space.dav()}", space.user, space.app_token)
    state = BatchState("2026-12-10_182400", "x", "now")
    with pytest.raises(Crash):
        await filer.file(plan(), files(tmp_path), state, saver(crash_after))
    # The crash hit after the step finished but, from the batch's view, before it was recorded.
    state.completed_steps.pop()
    await filer.file(plan(), files(tmp_path), state, saver(None))
    await filer.aclose()

    for folder in ("Home/120 Oak St", DISPUTE, "Unfiled"):
        assert pdf_count(space, folder) == 1, folder


async def test_an_existing_file_is_never_overwritten(
    prepared_space: SharedSpace, tmp_path: Path
) -> None:
    space = prepared_space
    space.admin.request("MKCOL", space.dav("Home")).raise_for_status()
    space.admin.request("MKCOL", space.dav("Home/120 Oak St")).raise_for_status()
    space.admin.put(space.dav(f"Home/120 Oak St/{BILL}"), content=b"someone else's file")

    filer = Filer(f"{space.url}{space.dav()}", space.user, space.app_token)
    state = BatchState("2026-12-10_182400", "x", "now")
    with pytest.raises(FilingError, match="already exists"):
        await filer.file(plan(), files(tmp_path), state, saver(None))
    await filer.aclose()

    content = space.admin.get(space.dav(f"Home/120 Oak St/{BILL}")).content
    assert content == b"someone else's file"
