"""Replays the planning step of a past batch with the current build, without filing anything.

A replay feeds the batch's stored cleaned pages to the agent again, checks the new proposal
against the standard, and compares it with what was filed. Changing the instructions or the
standard then becomes: edit, deploy, replay a few past batches, compare. Each replay is recorded
next to the original attempts (`work/agent/replay-N`), so results can be compared over time.

The documents the batch filed are in the tree by now, so the replay tells the agent and the
checker to treat them as absent; otherwise every document would look like its own duplicate.
"""

import json
from pathlib import Path

from scan_processor import agent, plan
from scan_processor.batches import BatchState
from scan_processor.index import DocumentIndex
from scan_processor.pages import PreparedBatch
from scan_processor.pipeline import next_record
from scan_processor.settings import Settings


class ReplayError(Exception):
    """The batch has no stored record to replay."""


def _filed_build(work: Path) -> str:
    for run_file in sorted((work / "agent").glob("attempt-*/run.json"), reverse=True):
        run = json.loads(run_file.read_text())
        if run.get("outcome") == "proposal":
            return str(run.get("build", "unknown"))
    return "unknown"


def _pages(numbers: list[int]) -> str:
    return (
        "page " + ", ".join(str(n) for n in numbers)
        if len(numbers) == 1
        else ("pages " + ", ".join(str(n) for n in numbers))
    )


def compare(filed: plan.FilingPlan, replayed: plan.FilingPlan) -> list[str]:
    """One line per page group: the same outcome, or the filed and replayed outcomes."""

    def outcomes(p: plan.FilingPlan) -> dict[tuple[int, ...], str]:
        found = {tuple(d.pages): d.path for d in p.documents}
        found |= {tuple(d.pages): f"dropped ({d.reason}: {d.detail})" for d in p.dropped}
        return found

    before, after = outcomes(filed), outcomes(replayed)
    lines = []
    for pages in sorted(before.keys() | after.keys()):
        old, new = before.get(pages, "(split differently)"), after.get(pages, "(split differently)")
        label = _pages(list(pages))
        if old == new:
            lines.append(f"same     {label}: {old}")
        else:
            lines += [f"changed  {label}:", f"  filed:  {old}", f"  replay: {new}"]
    return lines


async def replay(settings: Settings, batch_id: str) -> str:
    batch_dir = settings.batches_dir / batch_id
    work = batch_dir / "work"
    if not (work / "plan.json").exists() or not (work / "pages.json").exists():
        raise ReplayError(f"batch {batch_id} has no stored plan to replay")
    state = BatchState.from_json((batch_dir / "state.json").read_text())
    batch = PreparedBatch.load(work / "pages.json")
    filed = plan.FilingPlan.load(work / "plan.json")
    ignore = frozenset(
        path for document in filed.documents for path in (document.path, *document.dispute_copies)
    )

    index = DocumentIndex(settings.documents_dir, settings.index_dir)
    record = next_record(work, "replay")
    proposal = await agent.proposer(settings, index, ignore)(batch, work, None, record)
    replayed = plan.validate(proposal, batch, settings.documents_dir, ignore)
    replayed.save(record / "plan.json")

    lines = [
        f"Replay of batch {state.id} with build {settings.pi_bundle_version[:12]}"
        f" (filed with build {_filed_build(work)[:12]}).",
        "",
        *compare(filed, replayed),
        "",
        "Replay decisions:",
        *(
            f"- {d.path}: {decision}"
            for d in replayed.documents
            for decision in d.decisions + d.notes
        ),
        *(
            ["", "Note readings:", *(f"- card {n.card}: {n.reading}" for n in replayed.notes)]
            if replayed.notes
            else []
        ),
        "",
        f"Record: {record}",
    ]
    return "\n".join(lines)
