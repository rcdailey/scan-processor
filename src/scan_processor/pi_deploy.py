"""Installs this build's Pi scripts on the scanner Pi.

At start, the processor asks the Pi for its installed bundle version over SSH. When it differs
from this build's, it sends the `pi/` directory plus the Pi's upload settings as a tar to the
installer, the only command the Pi lets this key run. It retries every minute until the Pi
answers, so a Pi that is off picks up the change once it is back.

The Pi's host key is trusted on first use and kept on the data volume, so a replaced Pi needs its
old key removed from `known_hosts` there.
"""

import asyncio
import io
import logging
import shlex
import tarfile
import tempfile
from pathlib import Path

from scan_processor.settings import Settings

log = logging.getLogger(__name__)

RETRY_SECONDS = 60
UNVERSIONED = "dev"


def bundle(pi_dir: Path, version: str, upload_url: str, upload_token: str) -> bytes:
    """The tar the Pi installer expects: `pi/` plus upload.env and version."""
    env = f"UPLOAD_URL={shlex.quote(upload_url)}\nUPLOAD_TOKEN={shlex.quote(upload_token)}\n"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path in sorted(pi_dir.rglob("*")):
            if path.is_file():
                tar.add(path, arcname=path.relative_to(pi_dir).as_posix())
        for name, content in (("upload.env", env), ("version", f"{version}\n")):
            info = tarfile.TarInfo(name)
            info.size = len(content.encode())
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(content.encode()))
    return buffer.getvalue()


class PiDeployer:
    def __init__(self, settings: Settings, pi_dir: Path) -> None:
        self._settings = settings
        self._pi_dir = pi_dir
        self._ssh_dir = settings.data_dir / "ssh"

    async def run(self) -> None:
        version = self._settings.pi_bundle_version
        if version == UNVERSIONED:
            log.info("unversioned build; not installing Pi scripts")
            return
        while True:
            try:
                await self._deploy(version)
                return
            except (OSError, RuntimeError) as error:
                log.warning("Pi install failed (%s); retrying in %d s", error, RETRY_SECONDS)
                await asyncio.sleep(RETRY_SECONDS)

    async def _deploy(self, version: str) -> None:
        installed = (await self._ssh("version")).decode().strip()
        if installed == version:
            log.info("Pi scripts are current (%s)", version)
            return
        payload = bundle(
            self._pi_dir,
            version,
            self._settings.pi_upload_url,
            self._settings.upload_token,
        )
        output = await self._ssh("install", payload)
        log.info("Pi scripts updated from %s: %s", installed, output.decode().strip())

    def _write_key(self, directory: Path) -> Path:
        """ssh reads the key from a file; it lives in a private temporary directory."""
        self._ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = directory / "id"
        key.touch(mode=0o600)
        key.write_text(self._settings.pi_ssh_key.strip() + "\n")
        return key

    async def _ssh(self, command: str, stdin: bytes | None = None) -> bytes:
        with tempfile.TemporaryDirectory() as directory:
            key = await asyncio.to_thread(self._write_key, Path(directory))
            process = await asyncio.create_subprocess_exec(
                "ssh",
                "-i",
                str(key),
                "-o",
                "BatchMode=yes",
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "StrictHostKeyChecking=accept-new",
                "-o",
                f"UserKnownHostsFile={self._ssh_dir / 'known_hosts'}",
                "-o",
                "ConnectTimeout=10",
                f"{self._settings.pi_ssh_user}@{self._settings.pi_ssh_host}",
                command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate(stdin)
        if process.returncode != 0:
            raise RuntimeError(
                f"ssh {command} exited {process.returncode}: {stderr.decode()[-300:]}"
            )
        return stdout
