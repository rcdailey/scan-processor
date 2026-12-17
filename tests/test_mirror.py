"""The mirror follows another user's changes in OpenCloud and never pushes back."""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from conftest import SharedSpace

from scan_processor import mirror as mirror_module
from scan_processor.mirror import Mirror

pytestmark = pytest.mark.opencloud


@pytest.fixture
async def mirror(
    opencloud: SharedSpace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Mirror]:
    # The production pause gathers a burst of events into one sync; tests make single changes.
    monkeypatch.setattr(mirror_module, "DEBOUNCE_SECONDS", 0.1)
    running = Mirror(
        opencloud.url, opencloud.space_id, opencloud.user, opencloud.app_token, tmp_path / "docs"
    )
    task = asyncio.create_task(running.run())
    await asyncio.wait_for(running.wait_fresh(), 30)
    yield running
    task.cancel()


async def eventually(check: Callable[[], bool], seconds: float = 20) -> None:
    """Wait for a file system change the mirror makes on its own schedule."""
    for _ in range(int(seconds / 0.2)):
        if check():
            return
        await asyncio.sleep(0.2)
    raise AssertionError(f"condition not met within {seconds} s")


async def test_a_file_added_by_someone_else_appears(opencloud: SharedSpace, mirror: Mirror) -> None:
    opencloud.admin.request("MKCOL", opencloud.dav("Health")).raise_for_status()
    opencloud.admin.put(opencloud.dav("Health/2024-01-02 Clinic - Visit.pdf"), content=b"%PDF-1")
    # No wait_fresh: the event from OpenCloud alone must trigger the sync.
    await eventually((mirror.target / "Health" / "2024-01-02 Clinic - Visit.pdf").exists)


async def test_a_file_deleted_in_opencloud_disappears(
    opencloud: SharedSpace, mirror: Mirror
) -> None:
    opencloud.admin.put(opencloud.dav("note.pdf"), content=b"%PDF-1").raise_for_status()
    await eventually((mirror.target / "note.pdf").exists)
    opencloud.admin.request("DELETE", opencloud.dav("note.pdf")).raise_for_status()
    await eventually(lambda: not (mirror.target / "note.pdf").exists())


async def test_local_changes_never_reach_opencloud(opencloud: SharedSpace, mirror: Mirror) -> None:
    (mirror.target / "local-only.pdf").write_bytes(b"%PDF-1")
    await asyncio.wait_for(mirror.wait_fresh(), 30)

    listing = opencloud.admin.request("PROPFIND", opencloud.dav(), headers={"Depth": "1"})
    assert "local-only.pdf" not in listing.text
    assert not (mirror.target / "local-only.pdf").exists()


async def test_wait_fresh_includes_changes_made_before_the_call(
    opencloud: SharedSpace, mirror: Mirror
) -> None:
    opencloud.admin.put(opencloud.dav("fresh.pdf"), content=b"%PDF-1").raise_for_status()
    await asyncio.wait_for(mirror.wait_fresh(), 30)
    assert (mirror.target / "fresh.pdf").exists()
