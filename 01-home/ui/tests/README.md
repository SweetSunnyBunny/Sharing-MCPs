# Anam tests

## The one rule: never write the live `data/` folder

Tests must never touch the live runtime (`data/anam.db`, `data/images/`, logs, the
Vault). `tests/conftest.py` enforces this for the Python suite: before `config` is
imported anywhere it points `ANAM_DATA_DIR` and `ANAM_DB_PATH` at a throwaway temp
directory, so migrations, log rotation, and generated media land there instead.
Any new test or helper must keep going through `config` paths (never a hardcoded
`data/...` path) so that redirect keeps working. Browser tests only talk to
synthetic pages, never to a running Anam server.

## Python suite

Use the same Python you run Anam with (3.11 or newer, with `requirements.txt`
installed). From the folder that holds this repository:

```powershell
python -m pytest tests -q -p no:cacheprovider          # whole suite
python -m pytest tests -x -q -p no:cacheprovider       # stop on first failure
python -m pytest tests -q -p no:cacheprovider -k timer # a subset by keyword
```

## JavaScript tests (Node, no browser)

```powershell
node --test tests/test_world_feed_ui.cjs tests/test_frontend_loading.mjs
node --test tests/test_gateway_worker.mjs
```

`tests/test_gateway_worker.mjs` runs against the sample gateway Worker in
`tests/fixtures/gateway-worker/`, so it needs nothing beyond Node.

## Browser test (Playwright)

`test_chat_reading_browser.cjs` needs a Playwright install. It loads Playwright
from the folder named in `ANAM_PLAYWRIGHT_MODULE` and runs against synthetic
messages only (no server needed). For example, with Playwright installed
globally through npm:

```powershell
$env:ANAM_PLAYWRIGHT_MODULE = "$env:APPDATA/npm/node_modules/playwright"
node tests/test_chat_reading_browser.cjs
```
