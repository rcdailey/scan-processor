# scan-processor

Development commands are in `README.md`; domain terms in `GLOSSARY.md`.

## Checks

- CI also runs `shellcheck pi/install pi/scan-upload pi/scan-to-inbox .github/actions/*/*.sh`.

- Tests marked `opencloud` skip silently without `OPENCLOUD_TEST_URL`, so a local pass does not
  cover the filer or mirror. To run them, with `<image>` taken from `.github/workflows/ci.yaml`:

  ```sh
  IMAGE=<image> .github/actions/opencloud/start.sh
  OPENCLOUD_TEST_URL=http://localhost:9200 uv run pytest -m opencloud
  docker rm -f opencloud-test
  ```

- Run real OCR only in tests whose contract is the OCR settings; start other tests from an already
  cleaned batch or a PDF with a text layer (see `prepared` in `tests/test_pipeline.py` and
  `text_pdf` in `tests/scans.py`).

## Boundaries

- Agent output reaches the filer only through `plan.validate`.
- Any new agent tool or readable path MUST be covered by the `confine` hook in `agent.py`; it keeps
  credentials out of the agent's reach.
- `docs/filing-standard.md` is part of the agent's system prompt, and `standard.py` encodes its
  checkable rules; change both together.
- Files outside the package are read through `settings.share_dir()`; each needs a `COPY` into
  `/app/share` in `Dockerfile`.
- Each deployed build installs `pi/` on the scanner Pi; read `pi/README.md` before editing it.
- Personal values (addresses, accounts, tokens, hosts) come only from environment variables; use
  `example.test` placeholders in tests and docs.
