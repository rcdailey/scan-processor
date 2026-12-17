import argparse
import asyncio
import logging
import sys

from scan_processor import replay as replay_module
from scan_processor import service
from scan_processor import settings as settings_module


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="scan-processor",
        description="Turns scanned batches into named, filed, searchable PDFs in OpenCloud.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="receive scans and process them")
    serve.add_argument("--host", default="0.0.0.0")  # noqa: S104 (a container listens on all)
    serve.add_argument("--port", type=int, default=8080)
    replay = commands.add_parser(
        "replay", help="rerun planning for a past batch with this build; files nothing"
    )
    replay.add_argument("batch_id", help="the batch named in its report, such as 2026-12-10_182400")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # OCR libraries log every page and font subset at INFO, which buries the processor's own log.
    for noisy in ("ocrmypdf", "fontTools", "pikepdf", "PIL", "img2pdf", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    try:
        settings = settings_module.load()
    except settings_module.SettingsError as error:
        sys.exit(f"scan-processor: {error}")

    if args.command == "replay":
        try:
            print(asyncio.run(replay_module.replay(settings, args.batch_id)))
        except replay_module.ReplayError as error:
            sys.exit(f"scan-processor: {error}")
        return
    service.run(settings, host=args.host, port=args.port)
