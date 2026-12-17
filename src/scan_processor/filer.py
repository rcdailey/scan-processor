"""Uploads a batch's filing plan to OpenCloud over WebDAV, at most once per document.

Each completed step (a folder created, a document or dispute copy uploaded) is recorded in the
batch state before the next one starts. After a crash, recorded steps are skipped; an unrecorded
upload whose target already exists with the same size counts as done, because the crash fell
between the upload and the record. Uploads never overwrite: any other file at the target stops the
batch.
"""

import asyncio
import logging
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

import httpx
import pikepdf
from defusedxml import ElementTree

from scan_processor.batches import BatchState
from scan_processor.plan import FilingPlan

log = logging.getLogger(__name__)

_NS = {"oc": "http://owncloud.org/ns"}
_PRIVATE_LINK = (
    b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
    b"<d:prop><oc:privatelink/></d:prop></d:propfind>"
)


class OpenCloudUnavailable(Exception):
    """OpenCloud could not be reached or failed on its side; retry later."""


class FilingError(Exception):
    """OpenCloud refused a step; retrying will not help."""


def _record(state: BatchState, save: Callable[[BatchState], None], key: str) -> None:
    state.completed_steps.append(key)
    save(state)


def split_documents(prepared: Path, plan: FilingPlan, out_dir: Path) -> list[Path]:
    """One PDF per planned document, with its pages in plan order."""
    out_dir.mkdir(exist_ok=True)
    paths = []
    with pikepdf.open(prepared) as source:
        for number, document in enumerate(plan.documents, start=1):
            path = out_dir / f"document-{number:03d}.pdf"
            with pikepdf.new() as pdf:
                pdf.pages.extend(source.pages[page - 1] for page in document.pages)
                pdf.save(path)
            paths.append(path)
    return paths


class Filer:
    def __init__(self, space_dav_url: str, user: str, app_token: str) -> None:
        self._client = httpx.AsyncClient(
            base_url=space_dav_url.rstrip("/") + "/", auth=(user, app_token), timeout=120
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def file(
        self,
        plan: FilingPlan,
        files: list[Path],
        state: BatchState,
        save: Callable[[BatchState], None],
    ) -> None:
        for document, file in zip(plan.documents, files, strict=True):
            for folder in document.created_folders:
                key = f"folder:{folder}"
                if key not in state.completed_steps:
                    await self._make_folder(folder)
                    _record(state, save, key)
            for target in (document.path, *document.dispute_copies):
                key = f"upload:{target}"
                if key not in state.completed_steps:
                    await self._upload(file, target)
                    _record(state, save, key)

    async def links(self, paths: list[str]) -> dict[str, str]:
        """Each path's OpenCloud link, which opens the file in the web app for any space member.

        A path OpenCloud does not report a link for is left out.
        """
        found = {}
        for path in paths:
            response = await self._request(
                "PROPFIND", path, content=_PRIVATE_LINK, headers={"Depth": "0"}
            )
            if response.status_code != HTTPStatus.MULTI_STATUS:
                continue
            link = ElementTree.fromstring(response.content).findtext(".//oc:privatelink", None, _NS)
            if link:
                found[path] = link
        return found

    async def _make_folder(self, folder: str) -> None:
        response = await self._request("MKCOL", folder)
        if response.status_code not in (HTTPStatus.CREATED, HTTPStatus.METHOD_NOT_ALLOWED):
            raise FilingError(f"creating folder '{folder}' failed with {response.status_code}")

    async def _upload(self, file: Path, target: str) -> None:
        content = await asyncio.to_thread(file.read_bytes)
        size = len(content)
        existing = await self._request("HEAD", target)
        if existing.status_code == HTTPStatus.OK:
            if int(existing.headers.get("content-length", -1)) == size:
                log.info("'%s' is already uploaded", target)
                return
            raise FilingError(f"'{target}' already exists with different content")
        response = await self._request(
            "PUT", target, content=content, headers={"If-None-Match": "*"}
        )
        if response.status_code == HTTPStatus.PRECONDITION_FAILED:
            raise FilingError(f"'{target}' appeared while uploading; nothing was overwritten")
        if response.status_code not in (HTTPStatus.CREATED, HTTPStatus.NO_CONTENT):
            raise FilingError(f"uploading '{target}' failed with {response.status_code}")

    async def _request(
        self,
        method: str,
        path: str,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = "/".join(quote(part) for part in path.split("/"))
        try:
            response = await self._client.request(method, url, content=content, headers=headers)
        except httpx.TransportError as error:
            raise OpenCloudUnavailable(str(error)) from error
        if response.status_code >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise OpenCloudUnavailable(f"{method} {path} returned {response.status_code}")
        return response
