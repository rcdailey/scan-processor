"""The agent can read the documents tree and the batch, and nothing else on the machine."""

from pathlib import Path
from typing import Any

import pytest

from scan_processor.agent import confine, folder_tree


async def decision(hook: Any, tool: str, tool_input: dict[str, str]) -> str:
    result = await hook({"tool_name": tool, "tool_input": tool_input}, None, {"signal": None})
    return str(result.get("hookSpecificOutput", {}).get("permissionDecision", "allow"))


@pytest.mark.parametrize(
    ("tool", "tool_input", "expected"),
    [
        ("Read", {"file_path": "{mirror}/Home/bill.pdf"}, "allow"),
        ("Read", {"file_path": "{previews}/page-001.png"}, "allow"),
        ("Read", {"file_path": "Home/bill.pdf"}, "allow"),
        ("Read", {"file_path": "/proc/self/environ"}, "deny"),
        ("Read", {"file_path": "{mirror}/../secret"}, "deny"),
        ("Glob", {"pattern": "**/*.pdf"}, "allow"),
        ("Glob", {"pattern": "/etc/**"}, "deny"),
        ("Glob", {"pattern": "../**", "path": "{mirror}"}, "deny"),
        ("Grep", {"pattern": "/etc/passwd", "path": "{mirror}"}, "allow"),
        ("Grep", {"pattern": "token", "path": "/var/run"}, "deny"),
    ],
)
async def test_reads_are_confined(
    tmp_path: Path, tool: str, tool_input: dict[str, str], expected: str
) -> None:
    mirror, previews = tmp_path / "documents", tmp_path / "work" / "pages"
    hook = confine([mirror, previews])
    filled = {k: v.format(mirror=mirror, previews=previews) for k, v in tool_input.items()}
    assert await decision(hook, tool, filled) == expected


def test_the_folder_tree_lists_filing_targets_only(tmp_path: Path) -> None:
    for folder in (
        "Health/Sam/2024-05 Knee Surgery",
        "Legal/2024-07 Plaster Dispute/trial-prep",
        "Home/.cache",
        "OpenCode/notes",
    ):
        (tmp_path / folder).mkdir(parents=True)
    assert folder_tree(tmp_path) == [
        "Legal",
        "Legal/2024-07 Plaster Dispute",
        "Health",
        "Health/Sam",
        "Health/Sam/2024-05 Knee Surgery",
        "Home",
    ]
