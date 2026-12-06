# PrjWorkfrontLoaderTool

A local, standard-library-only web app that loads CSV or JSON data (including nested Airtable JSON) into Adobe Workfront Core as programs, projects, issues and tasks. It runs on 127.0.0.1 only.

## Start

1. Install Python 3.10 or newer. Nothing else is needed.
2. Copy `config.example.json` to `config.json` and fill in your Workfront address and API key (the Airtable token and base ID are only needed for the schema import button).
3. Run `start.bat`, or `python src/server.py`, and open http://127.0.0.1:8770.

The database (`db/loader.db`) and the `data_input/` folder are created on first start. Put source files in `data_input/`.

A push is only sent to this machine (the mock server) until `workfront.allow_push` is set to `true` in `config.json`.

## Test

    python test/run_regression.py

Every suite runs in a throwaway copy of the project against mock Workfront and mock Airtable servers. Browser tests are skipped when Playwright is not installed.

## Layout and rules

See `CLAUDE.md` and `BUILD_ORDER.md`. The design is in `docs/` (the addendum wins over the others).
