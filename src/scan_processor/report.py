"""The email sent for each batch: what was filed where, what was dropped, and every judgment call.

The report is the only place a person sees what the processor decided, so it lists everything
that could need checking against the paper: each filed document with the agent's decisions, each
dropped page and why, documents sent to Unfiled and why, dispute copies, and delays.
"""

import smtplib
from email.message import EmailMessage

from scan_processor.batches import RETENTION_DAYS, BatchState
from scan_processor.pages import PreparedBatch
from scan_processor.plan import FilingPlan


def _pages(numbers: list[int], batch: PreparedBatch) -> str:
    sides = {p.page: f"sheet {p.sheet} {p.side}" for p in batch.pages}
    label = "page" if len(numbers) == 1 else "pages"
    return f"{label} {', '.join(str(n) for n in numbers)} ({'; '.join(sides[n] for n in numbers)})"


def _footer(state: BatchState, build: str) -> list[str]:
    return [
        "",
        f"Batch {state.id}, processor build {build[:12]}. The original scan, cleaned pages, and",
        f"Claude's full session are kept for {RETENTION_DAYS} days; replay with",
        f"`scan-processor replay {state.id}` in the processor pod.",
    ]


def filed_report(
    state: BatchState, batch: PreparedBatch, plan: FilingPlan, build: str
) -> EmailMessage:
    count = len(plan.documents)
    subject = f"Scan filed: {count} document{'s' if count != 1 else ''}"
    sheets = {p.sheet for p in batch.pages} | {d.sheet for d in batch.dropped}
    lines = [
        f"Batch {state.id}, received {state.received_at}: {len(sheets)} sheets, "
        f"{len(batch.pages)} pages with content.",
        "",
    ]

    filed = [d for d in plan.documents if d.unfiled_reason is None]
    unfiled = [d for d in plan.documents if d.unfiled_reason is not None]
    if filed:
        lines.append("Filed:")
        for document in filed:
            lines.append(f"- {document.path}")
            lines.append(f"  {_pages(document.pages, batch)}")
            lines.extend(f"  New folder: {folder}" for folder in document.created_folders)
            lines.extend(f"  Copy in dispute: {copy}" for copy in document.dispute_copies)
            lines.extend(f"  Decision: {decision}" for decision in document.decisions)
            lines.extend(f"  Note: {note}" for note in document.notes)
        lines.append("")
    if unfiled:
        lines.append("Sent to Unfiled (please sort by hand):")
        for document in unfiled:
            lines.append(f"- {document.path}")
            lines.append(f"  {_pages(document.pages, batch)}")
            lines.append(f"  Reason: {document.unfiled_reason}")
            lines.extend(f"  Decision: {decision}" for decision in document.decisions)
            lines.extend(f"  Note: {note}" for note in document.notes)
        lines.append("")

    drops = [
        f"- sheet {d.sheet} {d.side}: "
        + ("blank" if d.reason == "blank" else f"fed twice ({d.detail})")
        for d in batch.dropped
    ]
    drops += [
        f"- {_pages(d.pages, batch)}: "
        + (f"duplicate of {d.matches} ({d.detail})" if d.reason == "duplicate" else d.detail)
        for d in plan.dropped
    ]
    if drops:
        lines += ["Dropped:", *drops, ""]
    if state.delays:
        lines += ["Delays:", *(f"- {delay}" for delay in state.delays), ""]
    if not plan.documents and not plan.dropped and not batch.pages:
        lines += ["Every page was blank, so nothing was filed.", ""]

    return _message(subject, "\n".join(lines + _footer(state, build)))


def failure_report(state: BatchState, build: str) -> EmailMessage:
    reason = (state.failure or "unknown error").splitlines()[0][:120]
    body = "\n".join(
        [
            f"Batch {state.id}, received {state.received_at}, could not be finished.",
            "",
            f"Error: {state.failure}",
            "",
            "The scan is kept on the processor and is tried again from this point the next",
            "time the processor restarts, for example after a fix is deployed.",
            *_footer(state, build),
        ]
    )
    return _message(f"Scan needs attention: {reason}", body)


def _message(subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message.set_content(body)
    return message


class Mailer:
    """Sends through an unauthenticated relay inside the cluster."""

    def __init__(self, host: str, port: int, sender: str, recipient: str) -> None:
        self._host, self._port = host, port
        self._sender, self._recipient = sender, recipient

    def send(self, message: EmailMessage) -> None:
        # A retried send gets the same message; replace rather than repeat the headers.
        del message["From"], message["To"]
        message["From"] = self._sender
        message["To"] = self._recipient
        with smtplib.SMTP(self._host, self._port, timeout=60) as smtp:
            smtp.send_message(message)
