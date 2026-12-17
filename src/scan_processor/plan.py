"""The agent's proposal for a batch, and the checked filing plan the processor executes.

A proposal is what Claude returns: how the batch's pages split into documents, and each
document's folder and name. `validate` turns it into a filing plan by applying every rule of the
standard that code can check. A document that breaks one goes to `Unfiled` with the reason, so a
mistake by the agent never puts a file outside the standard. A proposal with a document across a
note card is rejected, like one that loses a page. Page numbers refer to `prepared.pdf` and start
at 1.
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from scan_processor import standard
from scan_processor.pages import PreparedBatch

UNFILED = "Unfiled"
FALLBACK_NAME = "Unknown - Scanned Document.pdf"

PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["documents", "dropped", "notes"],
    "properties": {
        "documents": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["pages", "folder", "name", "dispute_copies", "decisions"],
                "properties": {
                    "pages": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                    "folder": {"type": "string"},
                    "name": {"type": "string"},
                    "dispute_copies": {"type": "array", "items": {"type": "string"}},
                    "decisions": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "dropped": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["pages", "reason", "detail", "matches"],
                "properties": {
                    "pages": {"type": "array", "items": {"type": "integer", "minimum": 1}},
                    "reason": {"enum": ["duplicate", "not-a-document"]},
                    "detail": {"type": "string"},
                    "matches": {"type": ["string", "null"]},
                },
            },
        },
        "notes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["card", "reading"],
                "properties": {
                    "card": {"type": "integer", "minimum": 1},
                    "reading": {"type": "string"},
                },
            },
        },
    },
}
NOT_REPORTED = "(not reported)"


class PlanError(Exception):
    """The proposal cannot be filed as given; the message is fed back to the agent."""


@dataclass
class FiledDocument:
    pages: list[int]
    folder: str
    name: str
    created_folders: list[str] = field(default_factory=list)
    dispute_copies: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    unfiled_reason: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def path(self) -> str:
        return f"{self.folder}/{self.name}"


@dataclass
class DroppedDocument:
    pages: list[int]
    reason: str
    detail: str
    matches: str | None = None


@dataclass
class NoteReading:
    """A note card's note as the agent read it; empty when nothing is written on the card."""

    card: int  # 1-based, in batch order
    sheet: int
    pages: list[int]
    reading: str


@dataclass
class FilingPlan:
    documents: list[FiledDocument]
    dropped: list[DroppedDocument]
    notes: list[NoteReading] = field(default_factory=list)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls, path: Path) -> FilingPlan:
        data = json.loads(path.read_text())
        return cls(
            documents=[FiledDocument(**d) for d in data["documents"]],
            dropped=[DroppedDocument(**d) for d in data["dropped"]],
            # Plans made before note cards existed have none.
            notes=[NoteReading(**n) for n in data.get("notes", [])],
        )


def validate(
    proposal: dict[str, Any],
    batch: PreparedBatch,
    mirror: Path,
    ignore: frozenset[str] = frozenset(),
) -> FilingPlan:
    """Check `proposal`; `ignore` lists files filed from this batch earlier, for replays."""
    _check_pages(proposal, len(batch.pages))
    _check_note_cards(proposal, batch)
    taken: dict[str, set[str]] = {}
    documents: list[FiledDocument] = []
    dropped: list[DroppedDocument] = []

    for drop in proposal["dropped"]:
        matches = drop["matches"]
        if drop["reason"] == "duplicate" and (not _is_file(mirror, matches) or matches in ignore):
            documents.append(
                _unfiled(
                    drop["pages"],
                    FALLBACK_NAME,
                    [drop["detail"]],
                    f"proposed as a duplicate of '{matches}', which is not in the tree",
                )
            )
            continue
        dropped.append(DroppedDocument(drop["pages"], drop["reason"], drop["detail"], matches))

    for proposed in proposal["documents"]:
        folder, name = proposed["folder"].strip("/"), proposed["name"]
        problem = _folder_problem(folder, mirror) or standard.name_problem(name)
        if problem:
            fallback = name if standard.name_problem(name) is None else FALLBACK_NAME
            document = _unfiled(proposed["pages"], fallback, proposed["decisions"], problem)
            document.notes.append(f"proposed '{folder}/{name}'")
        else:
            document = FiledDocument(
                proposed["pages"], folder, name, decisions=list(proposed["decisions"])
            )
        document.name = _free_name(
            document.folder, document.name, mirror, taken, document.notes, ignore
        )
        document.created_folders = _missing_folders(document.folder, mirror)
        document.dispute_copies = _dispute_copies(
            proposed["dispute_copies"], document, mirror, taken, ignore
        )
        documents.append(document)

    documents.sort(key=lambda d: min(d.pages))
    return FilingPlan(documents, dropped, _note_readings(proposal, batch))


def _check_pages(proposal: dict[str, Any], page_count: int) -> None:
    assigned: list[int] = [
        page for group in (*proposal["documents"], *proposal["dropped"]) for page in group["pages"]
    ]
    expected = set(range(1, page_count + 1))
    problems = []
    if missing := expected - set(assigned):
        problems.append(f"pages {sorted(missing)} are not assigned")
    if extra := set(assigned) - expected:
        problems.append(f"pages {sorted(extra)} do not exist")
    if repeated := {p for p in assigned if assigned.count(p) > 1}:
        problems.append(f"pages {sorted(repeated)} are assigned more than once")
    if any(not group["pages"] for group in (*proposal["documents"], *proposal["dropped"])):
        problems.append("every document and drop needs at least one page")
    if problems:
        raise PlanError("; ".join(problems))


def _check_note_cards(proposal: dict[str, Any], batch: PreparedBatch) -> None:
    """A note card divides the batch: no document or drop has pages on both sides of one."""
    problems = []
    for group in (*proposal["documents"], *proposal["dropped"]):
        pages = group["pages"]
        for number, card in enumerate(batch.notes, start=1):
            if min(pages) < card.before_page <= max(pages):
                problems.append(
                    f"pages {sorted(pages)} span note card {number} (sheet {card.sheet}), which"
                    f" comes before page {card.before_page}; a document never continues past a"
                    " note card"
                )
    if problems:
        raise PlanError("; ".join(problems))


def _note_readings(proposal: dict[str, Any], batch: PreparedBatch) -> list[NoteReading]:
    readings = {note["card"]: note["reading"].strip() for note in proposal["notes"]}
    return [
        NoteReading(
            number,
            card.sheet,
            pages,
            readings.get(number, NOT_REPORTED) if card.images else "",
        )
        for number, (card, pages) in enumerate(
            zip(batch.notes, batch.note_pages(), strict=True), start=1
        )
    ]


def _unfiled(pages: list[int], name: str, decisions: list[str], reason: str) -> FiledDocument:
    return FiledDocument(pages, UNFILED, name, decisions=list(decisions), unfiled_reason=reason)


def _inside(mirror: Path, relative: str) -> Path | None:
    parts = PurePosixPath(relative).parts
    if not parts or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return None
    return mirror.joinpath(*parts)


def _is_file(mirror: Path, relative: str | None) -> bool:
    path = _inside(mirror, relative) if relative else None
    return path is not None and path.is_file()


def _folder_problem(folder: str, mirror: Path) -> str | None:
    """Why filing into `folder` breaks the standard's shape rules, or None."""
    if _inside(mirror, folder) is None:
        return f"'{folder}' is not a valid folder path"
    parts = folder.split("/")
    area = parts[0]
    if area not in standard.AREAS:
        return f"'{area}' is not one of the standard's areas"
    if len(parts) > standard.MAX_FOLDERS:
        return "the path is deeper than area, subject, matter"
    if area == UNFILED and len(parts) > 1:
        return "Unfiled has no folders inside it"

    for depth in range(1, len(parts)):
        name = parts[depth]
        if standard.is_matter(parts[depth - 1]):
            return "folders inside a matter are not filing targets"
        if (mirror / "/".join(parts[: depth + 1])).is_dir() or standard.is_matter(name):
            continue
        if depth == 1 and area not in standard.AREAS_WITHOUT_SUBJECTS:
            if area == "Taxes" and not standard.TAX_YEAR.match(name):
                return "a tax subject folder must be the four-digit tax year"
            continue
        return f"'{name}' would be a new folder that is neither a subject folder nor a matter"
    return None


def _missing_folders(folder: str, mirror: Path) -> list[str]:
    parts = folder.split("/")
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    return [p for p in prefixes if not (mirror / p).is_dir()]


def _free_name(
    folder: str,
    name: str,
    mirror: Path,
    taken: dict[str, set[str]],
    notes: list[str],
    ignore: frozenset[str],
) -> str:
    """`name`, or `name (2)`, `(3)`, ... when the folder already has it (ignoring case)."""
    directory = mirror / folder
    existing = (
        {p.name.lower() for p in directory.iterdir() if f"{folder}/{p.name}" not in ignore}
        if directory.is_dir()
        else set()
    )
    used = taken.setdefault(folder, set())
    stem = name.removesuffix(".pdf")
    candidate, number = name, 1
    while candidate.lower() in existing or candidate.lower() in used:
        number += 1
        candidate = f"{stem} ({number}).pdf"
    if candidate != name:
        notes.append(f"'{name}' already existed in {folder}; filed as '{candidate}'")
    used.add(candidate.lower())
    return candidate


def _dispute_copies(
    targets: list[str],
    document: FiledDocument,
    mirror: Path,
    taken: dict[str, set[str]],
    ignore: frozenset[str],
) -> list[str]:
    copies = []
    for target in targets:
        folder = target.strip("/")
        area, _, matter = folder.partition("/")
        valid = (
            area == "Legal"
            and standard.is_matter(matter)
            and "/" not in matter
            and _inside(mirror, folder) is not None
            and (mirror / folder).is_dir()
        )
        if not valid or document.unfiled_reason:
            document.notes.append(f"no copy made in '{folder}': not an existing dispute matter")
            continue
        notes: list[str] = []
        name = _free_name(folder, document.name, mirror, taken, notes, ignore)
        copies.append(f"{folder}/{name}")
    return copies
