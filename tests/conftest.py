"""Fixtures for tests that need a real OpenCloud server.

Set `OPENCLOUD_TEST_URL` to a throwaway server started by `.github/actions/opencloud/start.sh`
(admin password `admin`, basic auth on). Without it, those tests are skipped.
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import httpx
import pytest

SPACE_EDITOR_ROLE = "58c63c02-1d89-4572-916a-870abc5a1b7d"


@dataclass
class SharedSpace:
    url: str
    space_id: str
    user: str
    app_token: str
    admin: httpx.Client

    def dav(self, path: str = "") -> str:
        return f"/dav/spaces/{self.space_id}/{path}"


@pytest.fixture
def opencloud() -> Iterator[SharedSpace]:
    """A fresh project space, with a member account that signs in with an app token."""
    url = os.environ.get("OPENCLOUD_TEST_URL")
    if not url:
        pytest.skip("OPENCLOUD_TEST_URL is not set")

    name = f"proc{uuid.uuid4().hex[:8]}"
    password = f"Pw-{uuid.uuid4().hex}"
    with httpx.Client(base_url=url, auth=("admin", "admin"), timeout=30) as admin:
        user = admin.post(
            "/graph/v1.0/users",
            json={
                "onPremisesSamAccountName": name,
                "displayName": name,
                "mail": f"{name}@example.test",
                "passwordProfile": {"password": password},
            },
        )
        user.raise_for_status()
        space = admin.post("/graph/v1.0/drives", json={"name": name, "driveType": "project"})
        space.raise_for_status()
        space_id = space.json()["id"]
        admin.post(
            f"/graph/v1beta1/drives/{space_id}/root/invite",
            json={
                "recipients": [
                    {"objectId": user.json()["id"], "@libre.graph.recipient.type": "user"}
                ],
                "roles": [SPACE_EDITOR_ROLE],
            },
        ).raise_for_status()
        token = httpx.post(
            f"{url}/auth-app/tokens", params={"expiry": "1h"}, auth=(name, password), timeout=30
        )
        token.raise_for_status()

        yield SharedSpace(url, space_id, name, token.json()["token"], admin)
