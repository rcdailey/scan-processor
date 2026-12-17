"""The agent can read the documents tree and the batch, and nothing else on the machine."""

import functools
import json
from pathlib import Path
from typing import Any

import fake_claude
import pytest
from scans import RECEIPT, text_pdf

from scan_processor import agent
from scan_processor.agent import FILED_TEXT_TOOL, confine, filed_text_tool, folder_tree
from scan_processor.index import DocumentIndex
from scan_processor.pages import KeptPage, NoteCard, PreparedBatch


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
        (FILED_TEXT_TOOL, {"path": "Home/bill.pdf"}, "allow"),
        (FILED_TEXT_TOOL, {"path": "{mirror}/Home/bill.pdf"}, "allow"),
        (FILED_TEXT_TOOL, {"path": "/etc/passwd"}, "deny"),
        (FILED_TEXT_TOOL, {"path": "{mirror}/../secret"}, "deny"),
    ],
)
async def test_reads_are_confined(
    tmp_path: Path, tool: str, tool_input: dict[str, str], expected: str
) -> None:
    mirror, previews = tmp_path / "documents", tmp_path / "work" / "pages"
    hook = confine([mirror, previews])
    filled = {k: v.format(mirror=mirror, previews=previews) for k, v in tool_input.items()}
    assert await decision(hook, tool, filled) == expected


RECEIPT_PATH = "Home/2024-06-02 Corner Hardware - Receipt.pdf"
STAMP_PATH = "Home/2019-05-18 Employer - Pay Stub.pdf"


@pytest.fixture
async def filed_text(tmp_path: Path) -> Any:
    """The agent's filed_text tool over a tree with a receipt and a scan carrying only an app's
    stamp as text (the index's OCR skips such pages, so it holds no readable text)."""
    mirror = tmp_path / "documents"
    text_pdf(mirror / RECEIPT_PATH, RECEIPT)
    text_pdf(mirror / STAMP_PATH, ["Scanned with CamScanner"])
    index = DocumentIndex(mirror, tmp_path / "index")
    await index.refresh()
    tool = filed_text_tool(index, mirror)

    async def answer(path: str) -> tuple[str, bool]:
        result = await tool.handler({"path": path.format(mirror=mirror)})
        return result["content"][0]["text"], bool(result.get("is_error"))

    return answer


@pytest.mark.parametrize("path", [RECEIPT_PATH, f"{{mirror}}/{RECEIPT_PATH}"])
async def test_filed_text_returns_a_documents_text(filed_text: Any, path: str) -> None:
    text, is_error = await filed_text(path)
    assert RECEIPT[0] in text
    assert not is_error


async def test_filed_text_says_when_a_document_has_no_readable_text(filed_text: Any) -> None:
    assert await filed_text(STAMP_PATH) == ("(no readable text)", False)


async def test_filed_text_says_when_a_file_is_not_indexed(filed_text: Any) -> None:
    text, is_error = await filed_text("Home/notes.md")
    assert text.startswith("Not in the index")
    assert is_error


async def test_the_transcript_names_files_read_but_leaves_out_their_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Path(__file__).with_name("fake_claude.py")
    monkeypatch.setenv("CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK", "1")
    monkeypatch.setattr(
        agent, "ClaudeAgentOptions", functools.partial(agent.ClaudeAgentOptions, cli_path=fake)
    )
    mirror, work = tmp_path / "documents", tmp_path / "work"
    (mirror / "Home").mkdir(parents=True)
    (work / "pages").mkdir(parents=True)
    record = work / "agent" / "attempt-1"
    batch = PreparedBatch(pages=[KeptPage(1, 1, "front", "Riverside Water")], dropped=[])
    index = DocumentIndex(mirror, tmp_path / "index")

    proposal = await agent.propose(
        batch, work, mirror, index, "model", "high", "token", record, "build"
    )

    assert proposal == {"documents": [], "dropped": [], "notes": []}
    transcript = (record / "transcript.jsonl").read_text()
    assert fake_claude.FILE in transcript
    assert fake_claude.ENCODED not in transcript
    assert f"<{len(fake_claude.ENCODED)} base64 characters omitted>" in transcript


async def test_the_prompt_gives_each_note_card_its_pages_and_readable_images(
    tmp_path: Path,
) -> None:
    mirror, previews = tmp_path / "documents", tmp_path / "work" / "pages"
    mirror.mkdir()
    batch = PreparedBatch(
        pages=[KeptPage(n, n + 1, "front", "") for n in (1, 2, 3)],
        dropped=[],
        notes=[NoteCard(1, 1, []), NoteCard(3, 3, ["note-02-front.png", "note-02-back.png"])],
    )
    index = DocumentIndex(mirror, tmp_path / "index")

    prompt = agent.batch_prompt(batch, previews, mirror, index, None, frozenset())

    body = json.loads(prompt.split("```json\n")[1].split("\n```")[0])
    assert [(n["first_page"], n["last_page"]) for n in body["notes"]] == [(1, 2), (3, 3)]
    images = [image for note in body["notes"] for image in note["images"]]
    assert images == [str(previews / "note-02-front.png"), str(previews / "note-02-back.png")]
    hook = confine([mirror, previews])
    assert [await decision(hook, "Read", {"file_path": image}) for image in images] == [
        "allow",
        "allow",
    ]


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
