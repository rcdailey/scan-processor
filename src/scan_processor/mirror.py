"""One-way mirror of the Documents space on local disk, kept current by OpenCloud's events.

OpenCloud pushes a server-sent event to every member of a space when a file in it finishes
uploading, or is moved, renamed, or deleted. Each burst of events for our space triggers one
`rclone sync` from OpenCloud to the local directory; so does every (re)connect, which covers
changes made while the stream was down. rclone only pulls, so nothing written locally can reach
OpenCloud, and the next sync removes it.

Ceiling: each sync lists the whole space. That is a few seconds for a few hundred folders;
revisit if a sync takes longer than about 30 seconds.
"""

import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path

import httpx
from httpx_sse import aconnect_sse

log = logging.getLogger(__name__)

SSE_PATH = "/ocs/v2.php/apps/notifications/api/v1/notifications/sse"
DEBOUNCE_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 60.0


class Mirror:
    def __init__(
        self, opencloud_url: str, space_id: str, user: str, app_token: str, target: Path
    ) -> None:
        self._base = opencloud_url.rstrip("/")
        self._space_id = space_id
        self._auth = (user, app_token)
        self._user = user
        self._app_token = app_token
        self._obscured: str | None = None
        self.target = target
        self._requested = 0
        self._completed = 0
        self._changed = asyncio.Condition()

    async def run(self) -> None:
        """Follow events and sync until cancelled."""
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._sync_loop())
            tasks.create_task(self._event_loop())

    async def wait_fresh(self) -> None:
        """Return once a sync that started after this call has finished."""
        async with self._changed:
            self._requested += 1
            wanted = self._requested
            self._changed.notify_all()
            await self._changed.wait_for(lambda: self._completed >= wanted)

    async def _request_sync(self) -> None:
        async with self._changed:
            self._requested += 1
            self._changed.notify_all()

    async def _event_loop(self) -> None:
        backoff = 1.0
        # The event stream stays open indefinitely, so only connecting has a time limit.
        timeout = httpx.Timeout(30, read=None)
        async with httpx.AsyncClient(
            base_url=self._base, auth=self._auth, timeout=timeout
        ) as client:
            while True:
                try:
                    async with aconnect_sse(client, "GET", SSE_PATH) as source:
                        source.response.raise_for_status()
                        log.info("following OpenCloud events")
                        backoff = 1.0
                        await self._request_sync()
                        async for event in source.aiter_sse():
                            if self._is_ours(event.data):
                                await self._request_sync()
                except (httpx.HTTPError, ValueError) as error:
                    log.warning("OpenCloud event stream lost (%s); retrying", error)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)

    def _is_ours(self, data: str) -> bool:
        with contextlib.suppress(ValueError, AttributeError):
            return bool(json.loads(data).get("spaceid") == self._space_id)
        return False

    async def _sync_loop(self) -> None:
        backoff = 1.0
        while True:
            async with self._changed:
                await self._changed.wait_for(lambda: self._requested > self._completed)
            await asyncio.sleep(DEBOUNCE_SECONDS)
            started = self._requested
            if await self._sync():
                backoff = 1.0
                async with self._changed:
                    self._completed = started
                    self._changed.notify_all()
            else:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)

    async def _sync(self) -> bool:
        self.target.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "RCLONE_CONFIG_DOCS_TYPE": "webdav",
            "RCLONE_CONFIG_DOCS_URL": f"{self._base}/dav/spaces/{self._space_id}",
            "RCLONE_CONFIG_DOCS_VENDOR": "infinitescale",
            "RCLONE_CONFIG_DOCS_USER": self._user,
            "RCLONE_CONFIG_DOCS_PASS": await self._obscured_token(),
        }
        process = await asyncio.create_subprocess_exec(
            "rclone",
            "sync",
            "docs:",
            str(self.target),
            "--create-empty-src-dirs",
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await process.communicate()
        if process.returncode != 0:
            log.warning("mirror sync failed: %s", stderr.decode(errors="replace")[-500:])
            return False
        return True

    async def _obscured_token(self) -> str:
        """rclone wants passwords obscured; the token goes in on stdin, never on a command line."""
        if self._obscured is not None:
            return self._obscured
        process = await asyncio.create_subprocess_exec(
            "rclone",
            "obscure",
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await process.communicate(self._app_token.encode())
        self._obscured = stdout.decode().strip()
        return self._obscured
