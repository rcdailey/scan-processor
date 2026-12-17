"""Runtime settings, read once from environment variables at start.

Every personal or secret value (addresses, accounts, tokens) reaches the processor only through
these variables, so the repository itself stays free of personal data.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from email.errors import HeaderParseError
from email.headerregistry import Address
from pathlib import Path
from typing import cast, get_args

from claude_agent_sdk.types import EffortLevel


def share_dir() -> Path:
    """Files shipped beside the code: the filing standard and the Pi scripts.

    The image sets `SCAN_PROCESSOR_SHARE`; in a checkout they are read from the repository.
    """
    if share := os.environ.get("SCAN_PROCESSOR_SHARE"):
        return Path(share)
    return Path(__file__).parents[2]


class SettingsError(Exception):
    """A required environment variable is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    upload_token: str
    opencloud_url: str
    opencloud_space_id: str
    opencloud_user: str
    opencloud_app_token: str
    claude_oauth_token: str
    claude_model: str
    claude_effort: EffortLevel
    smtp_host: str
    smtp_port: int
    report_from: str
    report_to: tuple[str, ...]
    pi_ssh_host: str
    pi_ssh_user: str
    pi_ssh_key: str
    pi_upload_url: str
    data_dir: Path
    pi_bundle_version: str

    @property
    def documents_dir(self) -> Path:
        """The one-way copy of the Documents space; only the sync writes here."""
        return self.data_dir / "documents"

    @property
    def batches_dir(self) -> Path:
        return self.data_dir / "batches"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def space_dav_url(self) -> str:
        """WebDAV root of the Documents space."""
        return f"{self.opencloud_url.rstrip('/')}/dav/spaces/{self.opencloud_space_id}"


_REQUIRED = (
    "UPLOAD_TOKEN",
    "OPENCLOUD_URL",
    "OPENCLOUD_SPACE_ID",
    "OPENCLOUD_USER",
    "OPENCLOUD_APP_TOKEN",
    "REPORT_FROM",
    "REPORT_TO",
    "PI_SSH_HOST",
    "PI_SSH_KEY",
    "PI_UPLOAD_URL",
    "CLAUDE_CODE_OAUTH_TOKEN",
)

_DEFAULTS = {
    "CLAUDE_MODEL": "claude-opus-5-5",
    "CLAUDE_EFFORT": "high",
    "SMTP_HOST": "smtp-relay.network",
    "SMTP_PORT": "587",
    "PI_SSH_USER": "scan-deploy",
    "DATA_DIR": "/data",
    "PI_BUNDLE_VERSION": "dev",
}


def _addresses(name: str, value: str) -> tuple[str, ...]:
    """Parse comma-separated bare addresses.

    Checked at start because a bad address would otherwise surface only when a batch's report is
    sent, after its documents are filed.
    """
    addresses = []
    for part in filter(None, (part.strip() for part in value.split(","))):
        try:
            addresses.append(Address(addr_spec=part).addr_spec)
        except (ValueError, HeaderParseError) as error:
            raise SettingsError(f"{name} has an invalid address: {part}") from error
    if not addresses:
        raise SettingsError(f"{name} has no addresses")
    return tuple(addresses)


def load(env: Mapping[str, str] = os.environ) -> Settings:
    """Read settings, naming every missing variable at once.

    Values are stripped: secrets copied into a secret store often pick up a trailing newline,
    which would otherwise end up inside a password.
    """
    env = {name: value.strip() for name, value in env.items()}
    missing = [name for name in _REQUIRED if not env.get(name)]
    if missing:
        raise SettingsError(f"missing environment variables: {', '.join(missing)}")

    def get(name: str) -> str:
        return env.get(name) or _DEFAULTS[name]

    try:
        smtp_port = int(get("SMTP_PORT"))
    except ValueError as error:
        raise SettingsError("SMTP_PORT must be a number") from error

    effort = get("CLAUDE_EFFORT")
    if effort not in get_args(EffortLevel):
        raise SettingsError(f"CLAUDE_EFFORT must be one of {', '.join(get_args(EffortLevel))}")

    return Settings(
        upload_token=env["UPLOAD_TOKEN"],
        opencloud_url=env["OPENCLOUD_URL"],
        opencloud_space_id=env["OPENCLOUD_SPACE_ID"],
        opencloud_user=env["OPENCLOUD_USER"],
        opencloud_app_token=env["OPENCLOUD_APP_TOKEN"],
        claude_oauth_token=env["CLAUDE_CODE_OAUTH_TOKEN"],
        claude_model=get("CLAUDE_MODEL"),
        claude_effort=cast(EffortLevel, effort),
        smtp_host=get("SMTP_HOST"),
        smtp_port=smtp_port,
        report_from=env["REPORT_FROM"],
        report_to=_addresses("REPORT_TO", env["REPORT_TO"]),
        pi_ssh_host=env["PI_SSH_HOST"],
        pi_ssh_user=get("PI_SSH_USER"),
        pi_ssh_key=env["PI_SSH_KEY"],
        pi_upload_url=env["PI_UPLOAD_URL"],
        data_dir=Path(get("DATA_DIR")),
        pi_bundle_version=get("PI_BUNDLE_VERSION"),
    )
