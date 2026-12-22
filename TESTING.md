# Discogs Chaos Finder testing record

**Six automated tests passed.** The maintainer also reported a successful
live browser smoke test on macOS. Automated runs use synthetic data and
require no Discogs credentials.

## Evidence

| Check | Environment | Result |
|---|---|---|
| [GitHub Actions run 51055152771](https://github.com/Camel360/Discogs-wallet-destroyer/actions/runs/51055152771) | 22 December 2026, commit `1f55a08`, Python 3.12 | Ubuntu and Windows regression jobs passed. The security job passed. |
| Local pytest rerun | Linux, Python 3.12, same commit | 6 passed, 1 test-client deprecation warning |
| Maintainer installation and pytest | macOS, Python 3.15 | Fresh installation worked. Terminal output showed 6 passed and the same warning. |
| Maintainer acceptance check | macOS, local web interface | A small live run worked. The maintainer also reported completing the Git checks for local environment files. |

The macOS report did not record a commit ID or individual outcomes for
currency conversion, listing links, exports or LAN access. Treat it as a
smoke test of the live workflow. Record separate results before claiming
coverage of those features on macOS.

## What the tests establish

The [six tests](tests/test_security.py) exercise the application through
FastAPI's test client and temporary files.

| Risk | Expected behaviour |
|---|---|
| Unintended access | Local mode binds to loopback. Invalid hosts, cross-origin requests and oversized bodies are rejected. The environment file is inaccessible over HTTP. |
| Shared network access | LAN mode requires configuration, HTTPS and authentication. |
| Unsafe exports | Reopening the workbook shows formula-like text stored literally. A file URL stays inactive and an approved listing link works as a hyperlink. |
| Resource exhaustion | A second simultaneous search is refused, completed jobs expire and requests above the configured budget receive HTTP 429. |
| Information disclosure | A simulated upstream exception does not expose its diagnostic text in the job response. |

## Repeat the checks

Activate a fresh Python 3.12 virtual environment in the repository root.

```sh
python -m pip install -r requirements-lock.txt
python -m pip check
python -m pytest -q
```

For an optional live check, follow the [account setup instructions](README.md).
Keep credentials in the ignored local environment file. Run these commands
from a Git checkout before starting the app.

```sh
git check-ignore -v .env
git status --short
python app.py
```

Confirm Git identifies the ignore rule and the status output excludes
`.env`. Stop if credentials appear as tracked files. Check that the intended
account loads, choose a small group of records and compare a known seller's
result with Discogs. For a full acceptance run, verify one price conversion,
open a listing and inspect a downloaded workbook. Record each outcome
separately. Stop the server with Ctrl+C and recheck Git status.

## Security and limitations

The [workflow](.github/workflows/security.yml) checks tracked files against
the reviewed secret baseline, audits pinned dependencies, blocks high-severity
Bandit findings and generates a CycloneDX inventory. See the
[risk register](SECURITY.md) for retention and reporting guidance.

Live stock, exchange rates and API limits can change between runs. Keep
tokens, seller lists, account details, exports and screenshots out of public
evidence. For future runs, record the commit, platform, Python version,
pass/fail totals, skipped checks and a sanitised explanation of failures.
