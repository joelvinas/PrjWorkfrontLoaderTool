# PrjWorkfrontLoaderTool

A local, standard-library-only web app that loads CSV or JSON data (including nested Airtable JSON) into Adobe Workfront Core as programs, projects, issues and tasks. It runs on 127.0.0.1 only.

## Start

1. Install Python 3.10 or newer. Nothing else is needed.
2. Copy `config.example.json` to `config.json` and fill in your Workfront address and API key (the Airtable token and base ID are only needed for the schema import button).
3. Run `start.bat`, or `python src/server.py`, and open http://127.0.0.1:8770.

The database (`db/loader.db`) and the `data_input/` folder are created on first start. Put source files in `data_input/`.

A push is only sent to this machine (the mock server) until `workfront.allow_push` is set to `true` in `config.json`.

## Demo

Run `start-demo.bat`, or `python src/server.py --demo`, and open http://127.0.0.1:8780. It starts mock Workfront and mock Airtable servers beside the tool, with fabricated sample data, in `tmp/demo`. Your own `config.json` and database are not touched, and every start is fresh. The steps are printed in the console and saved in `tmp/demo/DEMO_WALKTHROUGH.txt`.

## Test

    python test/run_regression.py

Every suite runs in a throwaway copy of the project against mock Workfront and mock Airtable servers. Browser tests are skipped when Playwright is not installed. `walkthrough_ui_test` clicks the whole flow through in a browser; set `UI_SHOTS` to a folder to keep screenshots.

## Layout and rules

See `CLAUDE.md` and `BUILD_ORDER.md`. The design is in `docs/` (the addendum wins over the others).
