"""One Claude run per batch: proposes how the batch splits, and where each document is filed.

Claude runs through the Claude Agent SDK with the subscription token from the environment. It may
only read: Read, Glob, and Grep, plus `filed_text` for a filed document's text from the index, are
its only tools, and a hook confines them to the mirror and the batch's preview images, so it
cannot see credentials elsewhere on the filesystem. Its answer is a
structured proposal (see `plan.PROPOSAL_SCHEMA`) that `plan.validate` checks before anything is
filed.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from http import HTTPStatus
from importlib import resources
from pathlib import Path
from typing import Any, TextIO, cast

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    HookMatcher,
    RateLimitEvent,
    ResultMessage,
    SdkMcpTool,
    create_sdk_mcp_server,
    query,
    tool,
)
from claude_agent_sdk.types import EffortLevel, HookContext, HookInput, HookJSONOutput

from scan_processor.index import OCR_PAGES, TEXT_PAGES, DocumentIndex
from scan_processor.pages import PreparedBatch
from scan_processor.plan import PROPOSAL_SCHEMA
from scan_processor.settings import Settings, share_dir
from scan_processor.standard import AREAS, is_matter

log = logging.getLogger(__name__)

PAGE_TEXT_LIMIT = 8000
MAX_TURNS = 60
TOOLS = ["Read", "Glob", "Grep"]
# Returns a filed document's text from the index: far fewer tokens than reading the PDF or image,
# which Claude receives as a picture of every page.
FILED_TEXT_SERVER = "index"
FILED_TEXT_TOOL = f"mcp__{FILED_TEXT_SERVER}__filed_text"
# A file the agent reads comes back as one message from Claude Code, and the SDK fails the whole
# run when a message exceeds this size. A 452 KiB one-page PDF exceeded the SDK's 1 MiB default;
# the largest filed PDF is about 95 MiB, so this leaves room for it at the same ratio.
MAX_MESSAGE_BYTES = 256 * 2**20


class UsageLimited(Exception):
    """The subscription's usage limit was reached; retry after `resets_at` (Unix time)."""

    def __init__(self, resets_at: float | None) -> None:
        super().__init__("Claude usage limit reached")
        self.resets_at = resets_at


class AgentFailed(Exception):
    """The run ended without a usable proposal."""


def standard_text() -> str:
    return (share_dir() / "docs" / "filing-standard.md").read_text()


def system_prompt() -> str:
    instructions = resources.files("scan_processor").joinpath("instructions/filing-agent.md")
    return f"{instructions.read_text()}\n\n---\n\n{standard_text()}"


def folder_tree(mirror: Path) -> list[str]:
    """Areas, subject folders, and matters: every folder a document can be filed in."""
    folders = []
    for area in AREAS:
        root = mirror / area
        if not root.is_dir():
            continue
        folders.append(area)
        for child in sorted(p for p in root.iterdir() if p.is_dir()):
            if child.name.startswith("."):
                continue
            folders.append(f"{area}/{child.name}")
            if is_matter(child.name):
                continue
            folders.extend(
                f"{area}/{child.name}/{matter.name}"
                for matter in sorted(child.iterdir())
                if matter.is_dir() and not matter.name.startswith(".")
            )
    return folders


def batch_prompt(
    batch: PreparedBatch,
    previews: Path,
    mirror: Path,
    index: DocumentIndex,
    feedback: str | None,
    ignore: frozenset[str],
) -> str:
    pages = [
        {
            **asdict(page),
            "text": page.text[:PAGE_TEXT_LIMIT],
            "preview": str(previews / f"page-{page.page:03d}.png"),
            "duplicate_candidates": [
                asdict(c) for c in index.candidates(page.text) if c.path not in ignore
            ],
        }
        for page in batch.pages
    ]
    notes = [
        {
            "card": number,
            "sheet": card.sheet,
            "first_page": covered[0] if covered else None,
            "last_page": covered[-1] if covered else None,
            "images": [str(previews / name) for name in card.images],
        }
        for number, (card, covered) in enumerate(
            zip(batch.notes, batch.note_pages(), strict=True), start=1
        )
    ]
    body = {
        "today": date.today().isoformat(),
        "folders": folder_tree(mirror),
        "notes": notes,
        "pages": pages,
    }
    prompt = f"File this batch.\n\n```json\n{json.dumps(body, indent=1)}\n```"
    if ignore:
        listed = "\n".join(f"- {path}" for path in sorted(ignore))
        prompt += (
            "\n\nThese files in the tree were filed from this same batch earlier. Treat them as"
            f" if they did not exist; they are not duplicates:\n{listed}"
        )
    if feedback:
        prompt += f"\n\nYour previous answer for this batch was rejected: {feedback}. Fix it."
    return prompt


def confine(roots: list[Path]) -> Any:
    """A PreToolUse hook that denies any read outside `roots`."""
    resolved = [root.resolve() for root in roots]

    def allowed(value: str | None) -> bool:
        if not value:
            return True  # defaults to the working directory, which is a root
        if ".." in Path(value).parts:
            return False
        path = Path(value)
        if not path.is_absolute():
            return True
        target = path.resolve()
        return any(target == root or root in target.parents for root in resolved)

    async def hook(
        hook_input: HookInput, _tool_use_id: str | None, _context: HookContext
    ) -> HookJSONOutput:
        event = cast(dict[str, Any], hook_input)
        tool_input: dict[str, Any] = event.get("tool_input", {})
        values = [tool_input.get(key) for key in ("file_path", "path", "pattern", "glob")]
        if event.get("tool_name") == "Grep":
            values = [tool_input.get("path"), tool_input.get("glob")]
        if all(allowed(v) for v in values):
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "only the documents tree and the batch can be read",
            }
        }

    return hook


def filed_text_tool(index: DocumentIndex, mirror: Path) -> SdkMcpTool[Any]:
    """The agent's tool for reading filed documents' text from the index."""

    @tool(
        "filed_text",
        f"The text of a filed PDF or image, by its path in the documents tree (relative to the"
        f" tree root, or absolute). Covers the first {TEXT_PAGES} pages ({OCR_PAGES} for scans"
        f" without a text layer); says so when the file has no readable text.",
        {"path": str},
    )
    async def filed_text(args: dict[str, Any]) -> dict[str, Any]:
        path = Path(str(args["path"]))
        if path.is_absolute() and path.is_relative_to(mirror):
            path = path.relative_to(mirror)
        text = await asyncio.to_thread(index.text, path.as_posix())
        if text is None:
            reply = "Not in the index: only PDFs and images inside an area are indexed."
            return {"content": [{"type": "text", "text": reply}], "is_error": True}
        return {"content": [{"type": "text", "text": text.strip() or "(no readable text)"}]}

    return filed_text


def _without_file_data(value: Any) -> Any:
    """`value` with every base64-encoded file replaced by its length. Files the agent reads
    arrive encoded in the messages; the tool call before each names the file."""
    if isinstance(value, list):
        return [_without_file_data(item) for item in value]
    if not isinstance(value, dict):
        return value
    cleaned = {key: _without_file_data(item) for key, item in value.items()}
    if value.get("type") == "base64" and isinstance(value.get("data"), str):
        cleaned["data"] = f"<{len(value['data'])} base64 characters omitted>"
    if isinstance(value.get("base64"), str):
        cleaned["base64"] = f"<{len(value['base64'])} base64 characters omitted>"
    return cleaned


async def propose(
    batch: PreparedBatch,
    work: Path,
    mirror: Path,
    index: DocumentIndex,
    model: str,
    effort: EffortLevel,
    oauth_token: str,
    record: Path,
    build: str,
    feedback: str | None = None,
    ignore: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Run the agent once and return its proposal; raises UsageLimited or AgentFailed.

    Everything about the run is written to `record`: the prompt, every message (tool calls,
    their results without the content of files read as images or PDFs, and summarized
    reasoning), and `run.json` with the outcome, usage, and raw proposal. `ignore` lists files
    filed from this batch earlier, for replays.
    """
    previews = work / "pages"
    options = ClaudeAgentOptions(
        model=model,
        effort=effort,
        thinking={"type": "adaptive", "display": "summarized"},
        env={"CLAUDE_CODE_OAUTH_TOKEN": oauth_token},
        system_prompt=system_prompt(),
        tools=TOOLS,
        mcp_servers={
            FILED_TEXT_SERVER: create_sdk_mcp_server(
                FILED_TEXT_SERVER, tools=[filed_text_tool(index, mirror)]
            )
        },
        allowed_tools=[*TOOLS, FILED_TEXT_TOOL],
        permission_mode="dontAsk",
        setting_sources=[],
        cwd=str(mirror),
        add_dirs=[str(previews)],
        max_turns=MAX_TURNS,
        max_buffer_size=MAX_MESSAGE_BYTES,
        output_format={"type": "json_schema", "schema": PROPOSAL_SCHEMA},
        hooks={
            "PreToolUse": [
                HookMatcher(
                    matcher="|".join([*TOOLS, FILED_TEXT_TOOL]),
                    hooks=[confine([mirror, previews])],
                    on_failure="block",
                )
            ]
        },
    )
    prompt = await asyncio.to_thread(
        _start_record, record, batch, previews, mirror, index, feedback, ignore
    )
    run: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(),
        "build": build,
        "model": model,
        "effort": effort,
        "feedback": feedback,
        "ignore": sorted(ignore),
        "outcome": "no result",
    }
    transcript = await asyncio.to_thread(_open_transcript, record)
    try:
        return await _run(prompt, options, transcript, run)
    finally:
        transcript.close()
        run["finished_at"] = datetime.now(UTC).isoformat()
        await asyncio.to_thread(_write_run, record, run)


def _start_record(
    record: Path,
    batch: PreparedBatch,
    previews: Path,
    mirror: Path,
    index: DocumentIndex,
    feedback: str | None,
    ignore: frozenset[str],
) -> str:
    """Build the prompt, which reads the tree and the index, and save it to the record."""
    prompt = batch_prompt(batch, previews, mirror, index, feedback, ignore)
    record.mkdir(parents=True, exist_ok=True)
    (record / "prompt.md").write_text(prompt)
    return prompt


def _open_transcript(record: Path) -> TextIO:
    return (record / "transcript.jsonl").open("w")


def _write_run(record: Path, run: dict[str, Any]) -> None:
    (record / "run.json").write_text(json.dumps(run, indent=2, default=str))


Proposer = Callable[[PreparedBatch, Path, str | None, Path], Awaitable[dict[str, Any]]]


def proposer(
    settings: Settings, index: DocumentIndex, ignore: frozenset[str] = frozenset()
) -> Proposer:
    """`propose` bound to the deployment's settings, as the worker and replays call it."""

    async def bound(
        batch: PreparedBatch, work: Path, feedback: str | None, record: Path
    ) -> dict[str, Any]:
        return await propose(
            batch,
            work,
            settings.documents_dir,
            index,
            settings.claude_model,
            settings.claude_effort,
            settings.claude_oauth_token,
            record,
            settings.pi_bundle_version,
            feedback,
            ignore,
        )

    return bound


async def _run(
    prompt: str, options: ClaudeAgentOptions, transcript: TextIO, run: dict[str, Any]
) -> dict[str, Any]:
    resets_at: float | None = None
    limited = False
    async for message in query(prompt=prompt, options=options):
        entry = _without_file_data({"type": type(message).__name__, **asdict(message)})
        transcript.write(json.dumps(entry, default=str) + "\n")
        if isinstance(message, RateLimitEvent):
            if message.rate_limit_info.status == "rejected":
                limited = True
                resets_at = message.rate_limit_info.resets_at
        elif isinstance(message, AssistantMessage) and message.error == "rate_limit":
            limited = True
        elif isinstance(message, ResultMessage):
            run.update(
                session_id=message.session_id,
                turns=message.num_turns,
                duration_s=message.duration_ms / 1000,
                usage=message.usage,
                cost_usd=message.total_cost_usd,
                subtype=message.subtype,
                errors=message.errors,
                proposal=message.structured_output,
            )
            if limited or message.api_error_status == HTTPStatus.TOO_MANY_REQUESTS:
                run["outcome"] = "usage limit"
                raise UsageLimited(resets_at)
            if message.is_error or not isinstance(message.structured_output, dict):
                run["outcome"] = "no proposal"
                detail = "; ".join(message.errors or []) or message.subtype
                raise AgentFailed(f"the agent ended without a proposal ({detail})")
            run["outcome"] = "proposal"
            log.info(
                "agent finished in %d turns, %.0f s", message.num_turns, message.duration_ms / 1000
            )
            return message.structured_output
    if limited:
        run["outcome"] = "usage limit"
        raise UsageLimited(resets_at)
    raise AgentFailed("the agent ended without a result")
