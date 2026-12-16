"""One Claude run per batch: proposes how the batch splits, and where each document is filed.

Claude runs through the Claude Agent SDK with the subscription token from the environment. It may
only read: Read, Glob, and Grep are its only tools, and a hook confines them to the mirror and the
batch's preview images, so it cannot see credentials elsewhere on the filesystem. Its answer is a
structured proposal (see `plan.PROPOSAL_SCHEMA`) that `plan.validate` checks before anything is
filed.
"""

import json
import logging
import os
from dataclasses import asdict
from datetime import date
from http import HTTPStatus
from importlib import resources
from pathlib import Path
from typing import Any, cast

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    HookMatcher,
    RateLimitEvent,
    ResultMessage,
    query,
)
from claude_agent_sdk.types import EffortLevel, HookContext, HookInput, HookJSONOutput

from scan_processor.index import DocumentIndex
from scan_processor.pages import PreparedBatch
from scan_processor.plan import PROPOSAL_SCHEMA
from scan_processor.standard import AREAS, is_matter

log = logging.getLogger(__name__)

PAGE_TEXT_LIMIT = 8000
MAX_TURNS = 60
TOOLS = ["Read", "Glob", "Grep"]


class UsageLimited(Exception):
    """The subscription's usage limit was reached; retry after `resets_at` (Unix time)."""

    def __init__(self, resets_at: float | None) -> None:
        super().__init__("Claude usage limit reached")
        self.resets_at = resets_at


class AgentFailed(Exception):
    """The run ended without a usable proposal."""


def standard_text() -> str:
    share = os.environ.get("SCAN_PROCESSOR_SHARE")
    path = (
        Path(share) / "filing-standard.md"
        if share
        else Path(__file__).parents[2] / "docs" / "filing-standard.md"
    )
    return path.read_text()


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
) -> str:
    pages = [
        {
            **asdict(page),
            "text": page.text[:PAGE_TEXT_LIMIT],
            "preview": str(previews / f"page-{page.page:03d}.png"),
            "duplicate_candidates": [asdict(c) for c in index.candidates(page.text)],
        }
        for page in batch.pages
    ]
    body = {
        "today": date.today().isoformat(),
        "folders": folder_tree(mirror),
        "pages": pages,
    }
    prompt = f"File this batch.\n\n```json\n{json.dumps(body, indent=1)}\n```"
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


async def propose(
    batch: PreparedBatch,
    work: Path,
    mirror: Path,
    index: DocumentIndex,
    model: str,
    effort: EffortLevel,
    feedback: str | None = None,
) -> dict[str, Any]:
    """Run the agent once and return its proposal; raises UsageLimited or AgentFailed."""
    previews = work / "pages"
    options = ClaudeAgentOptions(
        model=model,
        effort=effort,
        system_prompt=system_prompt(),
        tools=TOOLS,
        allowed_tools=TOOLS,
        permission_mode="dontAsk",
        setting_sources=[],
        cwd=str(mirror),
        add_dirs=[str(previews)],
        max_turns=MAX_TURNS,
        output_format={"type": "json_schema", "schema": PROPOSAL_SCHEMA},
        hooks={
            "PreToolUse": [
                HookMatcher(
                    matcher="|".join(TOOLS),
                    hooks=[confine([mirror, previews])],
                    on_failure="block",
                )
            ]
        },
    )
    prompt = batch_prompt(batch, previews, mirror, index, feedback)

    resets_at: float | None = None
    limited = False
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, RateLimitEvent):
            if message.rate_limit_info.status == "rejected":
                limited = True
                resets_at = message.rate_limit_info.resets_at
        elif isinstance(message, AssistantMessage) and message.error == "rate_limit":
            limited = True
        elif isinstance(message, ResultMessage):
            if limited or message.api_error_status == HTTPStatus.TOO_MANY_REQUESTS:
                raise UsageLimited(resets_at)
            if message.is_error or not isinstance(message.structured_output, dict):
                detail = "; ".join(message.errors or []) or message.subtype
                raise AgentFailed(f"the agent ended without a proposal ({detail})")
            log.info(
                "agent finished in %d turns, %.0f s", message.num_turns, message.duration_ms / 1000
            )
            return message.structured_output
    if limited:
        raise UsageLimited(resets_at)
    raise AgentFailed("the agent ended without a result")
