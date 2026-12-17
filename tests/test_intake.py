from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from scan_processor.batches import RETENTION_DAYS, BatchStore, State
from scan_processor.service import Intake, create_app

SHARED = "abc123"
AUTH = {"Authorization": f"Bearer {SHARED}"}
PDF = b"%PDF-1.7\n" + b"x" * 10_000
BATCH = "2026-12-10_182400"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "batches"


def client(root: Path) -> TestClient:
    return TestClient(create_app(Intake(BatchStore(root), SHARED)))


def test_wrong_token_stores_nothing(root: Path) -> None:
    response = client(root).put(
        f"/batches/{BATCH}", content=PDF, headers={"Authorization": "Bearer nope"}
    )
    assert response.status_code == 401
    assert BatchStore(root).pending() == []


def test_created_means_the_scan_is_on_disk(root: Path) -> None:
    response = client(root).put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    assert response.status_code == 201
    store = BatchStore(root)
    assert store.scan_path(BATCH).read_bytes() == PDF
    assert [s.id for s in store.pending()] == [BATCH]


def test_retrying_the_same_upload_keeps_one_batch(root: Path) -> None:
    api = client(root)
    api.put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    response = api.put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    assert response.status_code == 200
    assert len(BatchStore(root).pending()) == 1


def test_different_content_under_the_same_id_conflicts(root: Path) -> None:
    api = client(root)
    api.put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    response = api.put(f"/batches/{BATCH}", content=PDF + b"more", headers=AUTH)
    assert response.status_code == 409
    assert BatchStore(root).scan_path(BATCH).read_bytes() == PDF


@pytest.mark.parametrize(
    ("batch_id", "body"),
    [("not-an-id", PDF), (BATCH, b"<html>not a pdf</html>"), (BATCH, b"")],
)
def test_invalid_uploads_are_rejected(root: Path, batch_id: str, body: bytes) -> None:
    response = client(root).put(f"/batches/{batch_id}", content=body, headers=AUTH)
    assert response.status_code == 400
    assert BatchStore(root).pending() == []


def test_a_retry_after_the_batch_finished_is_not_processed_again(root: Path) -> None:
    api = client(root)
    api.put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    store = BatchStore(root)
    state = store.load(BATCH)
    assert state is not None
    store.finish(state)

    response = api.put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    assert response.status_code == 200
    assert store.pending() == []


def test_a_finished_batch_is_kept_for_the_retention_period(root: Path) -> None:
    client(root).put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    store = BatchStore(root)
    state = store.load(BATCH)
    assert state is not None
    store.finish(state)

    store.prune_finished()
    assert store.scan_path(BATCH).read_bytes() == PDF

    state.finished_at = (datetime.now(UTC) - timedelta(days=RETENTION_DAYS + 1)).isoformat()
    store.save(state)
    store.prune_finished()
    assert not store.batch_dir(BATCH).exists()


@pytest.mark.parametrize("failed_in", [State.RECEIVED, State.PREPARED, State.FILING])
def test_a_restart_resumes_failed_batches_where_they_failed(root: Path, failed_in: State) -> None:
    client(root).put(f"/batches/{BATCH}", content=PDF, headers=AUTH)
    store = BatchStore(root)
    state = store.load(BATCH)
    assert state is not None
    state.state = failed_in
    state.completed_steps.append("upload:0")
    state.fail("boom")
    store.save(state)

    restarted = BatchStore(root)
    assert restarted.requeue_failed() == [BATCH]
    resumed = restarted.load(BATCH)
    assert resumed is not None
    assert resumed.state is failed_in
    assert resumed.completed_steps == ["upload:0"]
    assert resumed.failure is None
