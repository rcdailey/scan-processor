# scan-processor

Turns each batch from a document scanner into straightened, searchable PDFs, splits the batch into
documents, names and files each one in an [OpenCloud][opencloud] space by the
[filing standard][standard], and emails a report.

A Raspberry Pi attached to the scanner uploads each batch to this service. The service cleans and
reads the pages with plain code, asks Claude (through the Claude Agent SDK) to decide where each
document splits, what it is called, and where it goes, checks those choices against the standard,
and uploads the results through WebDAV. It keeps a one-way copy of the space on its own disk to
choose folders and find duplicates. Terms are defined in the [glossary][glossary].

## Note cards

To tell Claude something the papers don't show, such as "this is the defendant's evidence packet for
the Smith case, keep it together", write it on a pink 4 by 6 inch index card and put the card on top
of those papers in the stack. Use a dark pen. Write on the back if you need more room.

- A note covers the pages after its card, up to the next card or the end of the scan. One scan can
  hold several cards.
- No document is filed across a card. A card with nothing written on it only separates papers.
- A note can say what the papers are, how they split, which case or matter they belong to, and how
  they are named. It cannot break the [filing standard][standard], for example by asking for a
  folder inside a matter; the report then says what was not followed.
- Cards are never filed. The report lists each card with Claude's reading of the note, so a misread
  note can be checked against the card.

The processor recognizes a card only by its size and pink color, so keep pink index cards out of
papers you scan for filing.

## Settings

All settings come from environment variables. Personal values live only there.

| Variable                  | Purpose                                                               |
| ------------------------- | --------------------------------------------------------------------- |
| `UPLOAD_TOKEN`            | Bearer token the Pi sends with each upload                            |
| `OPENCLOUD_URL`           | OpenCloud base URL                                                    |
| `OPENCLOUD_SPACE_ID`      | ID of the space documents are filed in                                |
| `OPENCLOUD_USER`          | OpenCloud account the processor uses                                  |
| `OPENCLOUD_APP_TOKEN`     | App token for that account                                            |
| `CLAUDE_CODE_OAUTH_TOKEN` | Token from `claude setup-token`                                       |
| `CLAUDE_MODEL`            | Model; default `claude-opus-5-5`                                      |
| `CLAUDE_EFFORT`           | Reasoning effort; default `high`                                      |
| `SMTP_HOST`, `SMTP_PORT`  | Mail relay; default `smtp-relay.network:587`, no authentication       |
| `REPORT_FROM`             | Sender of batch reports                                               |
| `REPORT_TO`               | Recipients of batch reports, comma-separated bare addresses           |
| `PI_SSH_HOST`             | The scanner Pi                                                        |
| `PI_SSH_USER`             | Login on the Pi limited to the install command; default `scan-deploy` |
| `PI_SSH_KEY`              | Private SSH key for that login                                        |
| `PI_UPLOAD_URL`           | Upload URL the Pi is configured with                                  |
| `DATA_DIR`                | Persistent data; default `/data`                                      |

## Diagnostics

Each batch keeps a record in `$DATA_DIR/batches/<batch>/` for 90 days after its report, named in the
report's last lines:

| Path                            | Contents                                                     |
| ------------------------------- | ------------------------------------------------------------ |
| `scan.pdf`                      | The upload, exactly as the Pi sent it                        |
| `state.json`                    | Processing state, completed filing steps, delays, failure    |
| `work/prepared.pdf`             | Cleaned, searchable pages                                    |
| `work/pages.json`               | Each kept page's sheet, side, and text; dropped sides; cards |
| `work/pages/`                   | The page and note card previews the agent saw                |
| `work/cleanup/`                 | Per scanned side: what show-through removal took away        |
| `work/agent/attempt-N/`         | One agent run: `prompt.md`, `transcript.jsonl`, `run.json`   |
| `work/agent/replay-N/`          | One replay, with its checked `plan.json`                     |
| `work/plan.json`                | The checked filing plan that was filed                       |

`transcript.jsonl` holds every message of the run: tool calls and their results, and Claude's
summarized reasoning. Files read as images or PDFs appear by path and size only; their content is
left out. `run.json` holds the build, model, effort, outcome, turns, usage, and the raw proposal
before the standard checks.

In `work/cleanup/`, `side-NNN-removed.jpg` shows what was taken from scanned side NNN, four times
darker than it was: show-through appears as the other side's mirrored print, and a lost mark as
itself. `measurements.json` holds, per side, the paper level, how the other side was lined up (blur,
offset, rotation), the show-through strength, the paper grain, and the share of the paper each step
lightened. Sides dropped as blank and note card sides are not cleaned, so they have no image and are
marked `skipped`.

To try changed instructions on a past batch, deploy them and run, in the processor's container:

```sh
scan-processor replay 2026-12-10_182400
```

It reruns planning with the running build, files nothing, and prints which documents would be filed
differently.

## Development

Page tests need Tesseract with the English (`eng`) and orientation (`osd`) data, Ghostscript, and
pngquant.

```sh
uv sync
uv run ruff check && uv run ruff format --check
uv run mypy
uv run pytest
```

[opencloud]: https://opencloud.eu
[standard]: docs/filing-standard.md
[glossary]: GLOSSARY.md
