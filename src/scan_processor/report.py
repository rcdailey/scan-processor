"""The email sent for each batch: what was filed where, what was dropped, and every judgment call.

The report is the only place a person sees what the processor decided, so it lists everything
that could need checking against the paper: each note card as the agent read it, each filed
document with the agent's decisions, each dropped page and why, documents sent to Unfiled and why,
dispute copies, and delays. Blank sides are only counted: a large two-sided scan of one-sided
papers has one per sheet, and none needs checking.

Each report is built once as sections of entries, then rendered by two templates in `templates/`:
HTML for mail clients and plain text for the rest, so the two parts cannot list different things.
The HTML template keeps its styles in a stylesheet, which is moved into `style` attributes before
sending because many mail clients drop `<style>` blocks.
"""

import smtplib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from itertools import groupby

import css_inline
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from scan_processor.batches import RETENTION_DAYS, BatchState
from scan_processor.pages import PreparedBatch
from scan_processor.plan import FiledDocument, FilingPlan, NoteReading

_templates = Environment(
    loader=PackageLoader("scan_processor"),
    autoescape=select_autoescape(["html"]),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


@dataclass
class _Entry:
    title: str
    subtitle: str | None = None
    facts: list[str] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    preformatted: str | None = None
    link: str | None = None


@dataclass
class _Section:
    heading: str
    entries: list[_Entry]
    tone: str = "normal"


def _when(timestamp: str) -> str:
    """`Wed, Dec 16 at 9:04 PM` in the processor's time zone."""
    local = datetime.fromisoformat(timestamp).astimezone()
    return f"{local:%a, %b} {local.day} at {local:%I:%M %p}".replace(" 0", " ")


def _ranges(numbers: list[int]) -> str:
    """`1-3, 5` for 1, 2, 3, 5."""
    runs = [
        [n for _, n in run]
        for _, run in groupby(enumerate(sorted(numbers)), key=lambda pair: pair[1] - pair[0])
    ]
    return ", ".join(str(r[0]) if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in runs)


def _pages(numbers: list[int], batch: PreparedBatch) -> str:
    """`Pages 1-6 (sheets 1-3, both sides)`: batch page numbers, which the decisions cite."""
    sheet_of = {p.page: (p.sheet, p.side) for p in batch.pages}
    sides: dict[int, set[str]] = {}
    for number in numbers:
        sheet, side = sheet_of[number]
        sides.setdefault(sheet, set()).add(side)
    label = {frozenset({"front", "back"}): "both sides", frozenset({"front"}): "front"}
    groups = []
    for kind, run in groupby(sorted(sides), key=lambda s: label.get(frozenset(sides[s]), "back")):
        sheets = list(run)
        noun = "sheet" if len(sheets) == 1 else "sheets"
        groups.append(f"{noun} {_ranges(sheets)}, {kind}")
    noun = "Page" if len(numbers) == 1 else "Pages"
    return f"{noun} {_ranges(numbers)} ({'; '.join(groups)})"


def _document(document: FiledDocument, batch: PreparedBatch, links: dict[str, str]) -> _Entry:
    facts = [_pages(document.pages, batch)]
    if document.unfiled_reason:
        facts.append(f"Reason: {document.unfiled_reason}")
    facts += [f"New folder: {folder}" for folder in document.created_folders]
    facts += [f"Copy in dispute: {copy}" for copy in document.dispute_copies]
    return _Entry(
        document.name,
        f"in {document.folder}",
        facts,
        document.decisions + document.notes,
        link=links.get(document.path),
    )


def _note(note: NoteReading, batch: PreparedBatch) -> _Entry:
    covered = _pages(note.pages, batch) if note.pages else "No pages followed it"
    reading = note.reading or "Nothing written; divider only"
    return _Entry(f"Note card on sheet {note.sheet}", facts=[covered], bullets=[reading])


def _footer(state: BatchState, build: str) -> str:
    return (
        f"Batch {state.id}, processor build {build[:12]}. The original scan, cleaned pages, and "
        f"Claude's full session are kept for {RETENTION_DAYS} days. To rerun planning with a "
        f"newer build, run `scan-processor replay {state.id}` in the processor pod."
    )


def filed_report(
    state: BatchState,
    batch: PreparedBatch,
    plan: FilingPlan,
    build: str,
    links: dict[str, str],
) -> EmailMessage:
    """`links` maps a filed document's path to its OpenCloud link; a missing one shows no link."""
    count = len(plan.documents)
    subject = f"Scan filed: {count} document{'s' if count != 1 else ''}"
    to_sort = sum(1 for d in plan.documents if d.unfiled_reason)
    if to_sort:
        subject += f", {to_sort} need{'s' if to_sort == 1 else ''} sorting"
    sheets = (
        {p.sheet for p in batch.pages}
        | {d.sheet for d in batch.dropped}
        | {n.sheet for n in batch.notes}
    )
    summary = (
        f"Scanned {_when(state.received_at)}: {len(sheets)} sheet{'s' if len(sheets) != 1 else ''},"
        f" {len(batch.pages)} page{'s' if len(batch.pages) != 1 else ''} with content"
    )
    blank = sum(1 for d in batch.dropped if d.reason == "blank")
    if blank:
        summary += f", {blank} blank side{'s' if blank != 1 else ''} dropped"
    summary += "."

    sections = []
    if plan.notes:
        sections.append(_Section("Notes", [_note(n, batch) for n in plan.notes]))
    unfiled = [_document(d, batch, links) for d in plan.documents if d.unfiled_reason]
    if unfiled:
        sections.append(_Section("Sent to Unfiled, please sort by hand", unfiled, "attention"))
    filed = [_document(d, batch, links) for d in plan.documents if not d.unfiled_reason]
    if filed:
        sections.append(_Section("Filed", filed))

    drops = [
        _Entry(f"Sheet {d.sheet} {d.side}", f"Fed twice: {d.detail}")
        for d in batch.dropped
        if d.reason == "double-feed"
    ]
    drops += [
        _Entry(
            _pages(d.pages, batch),
            f"Duplicate of {d.matches}" if d.reason == "duplicate" else "Not a document",
            bullets=[d.detail],
        )
        for d in plan.dropped
    ]
    if drops:
        sections.append(_Section("Dropped", drops))
    if state.delays:
        sections.append(_Section("Delays", [_Entry(delay) for delay in state.delays]))
    if not plan.documents and not plan.dropped and not batch.pages:
        summary += " Every page was blank, so nothing was filed."

    return _message(subject, [summary], sections, _footer(state, build))


def failure_report(state: BatchState, build: str) -> EmailMessage:
    failure = state.failure or "unknown error"
    reason = failure.splitlines()[0][:120]
    error = _Entry(reason, preformatted=failure if "\n" in failure else None)
    return _message(
        f"Scan needs attention: {reason}",
        [
            f"The scan from {_when(state.received_at)} could not be finished.",
            "It is kept on the processor and tried again from this point the next time the "
            "processor restarts, for example after a fix is deployed.",
        ],
        [_Section("Error", [error], "attention")],
        _footer(state, build),
    )


def _message(
    subject: str, paragraphs: list[str], sections: list[_Section], footer: str
) -> EmailMessage:
    context = {"paragraphs": paragraphs, "sections": sections, "footer": footer}
    html = _templates.get_template("report.html").render(context)
    message = EmailMessage()
    message["Subject"] = subject
    message.set_content(_templates.get_template("report.txt").render(context))
    message.add_alternative(css_inline.inline(html), subtype="html")
    return message


class Mailer:
    """Sends through an unauthenticated relay inside the cluster."""

    def __init__(self, host: str, port: int, sender: str, recipients: Sequence[str]) -> None:
        self._host, self._port = host, port
        self._sender, self._recipients = sender, recipients

    def send(self, message: EmailMessage) -> None:
        # A retried send gets the same message; replace rather than repeat the headers.
        del message["From"], message["To"]
        message["From"] = self._sender
        message["To"] = ", ".join(self._recipients)
        with smtplib.SMTP(self._host, self._port, timeout=60) as smtp:
            smtp.send_message(message)
