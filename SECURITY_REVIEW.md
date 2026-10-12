# Security and repository hygiene review

Reviewed 12 October 2026. **The reviewed source is suitable for a private
repository using the updated ignore rules. Do not upload the whole folder.**
Runtime security findings below remain proposals; application source was unchanged.

## Credentials and scan scope

- The real Discogs token and personal account username occur only in `.env`.
  `main.py` already reads `DISCOGS_TOKEN`, `DISCOGS_USERNAME` and
  `SHIP_TO_COUNTRY` from environment variables or `.env`. No credential migration
  is needed. Existing credentials were preserved.
- `.env.example` contains placeholders and a non-sensitive country default.
- Inventoried all 8,352 existing files, including hidden files, dependencies,
  caches and binaries. Scanned their bytes for the actual local token/username
  and common secret patterns; also scanned unpacked workbook contents and
  inspected Python assignments and application/frontend/configuration code.
- No hardcoded real credentials were found in project Python, JavaScript, JSON,
  configuration or documentation. No project-owned CMD, BAT or PowerShell scripts
  exist; those in the virtual environment were included in the scan.
- Gitleaks and TruffleHog were unavailable on PATH; no cached Gitleaks executable
  was found. A local Python fallback scanned private-key headers, common provider
  tokens, credential URLs and secret assignments without printing values.
  Project pattern matches outside `.env` were placeholders. Dependency examples
  also produced heuristic matches; dependency internals were not individually
  audited. This fallback is narrower than Gitleaks and is not a guarantee that
  every possible secret has been detected.

## Git and commit scope

There is **no Git repository** in this directory or its parent chain. Git status,
tracked-file and log checks therefore returned “not a git repository.” There
were no accessible tracked files or commits to review. This does not establish
whether another copy or previous remote repository ever contained credentials.
No repository was initialized here, history rewritten, commit made or push run.

Safe to commit: `main.py`, `app.py`, `static/app.js`, `static/index.html`,
`static/style.css`, `requirements.txt`, `README.md`, `.gitignore`,
`.env.example` and this report.

The updated `.gitignore` covers local secrets, environments/dependencies,
bytecode, tooling caches, logs, build outputs, root local databases, exports and
local assistant settings. It retains source, tests, shared configuration,
documentation, manifests and lockfiles. Broad `*.csv`/`*.xlsx` exclusions were
replaced with specific generated-data paths so reviewed fixtures can be tracked.
Ignore rules do not protect already tracked files, forced additions or manual
GitHub uploads. Recheck the staged file list and run a redacted scanner before
the first commit; inspect history if importing an existing repository.

## Keep local / back up separately

| File or directory | Reason / handling |
| --- | --- |
| `.env` | Token and personal username; use protected secrets storage/backups. |
| `seller_cache.json` | 20.50 MiB, 1,667 entries containing sellers, locations and selected listings; personal search data. Back up only if useful. |
| `chaos_results.xlsx`, `exports/` | Personal result spreadsheets, about 13 KiB combined; back up separately. |
| `exchange_rates.json` | Regenerable exchange-rate cache, about 3 KiB. |
| `.venv/` | 159.02 MiB of installed dependencies, executable scripts and native binaries; recreate from requirements. |
| `__pycache__/` | Regenerable bytecode, about 0.09 MiB. |
| `.claude/settings.local.json` | Machine paths and local tool permissions; keep local. |
| `sellers.txt` if created | Personal candidate seller list; ignored. |

No application-owned local database or separate credential/key file was found.
No personal files or credentials were deleted or changed.

## Runtime findings to consider before wider use

1. **Unauthenticated LAN exposure:** `app.py:61` binds to `0.0.0.0`. Reachable
   clients can retrieve your username/wantlist, use the authenticated search
   service and create exports. The README's former local-only claim was corrected.
   For computer-only access use `python -m uvicorn app:app --host 127.0.0.1 --port 8000`.
   Consider making loopback the default with an explicit LAN opt-in, and adding
   authentication, request limits and host/origin validation before broader use.
2. **Excel formula injection:** reproduced with a harmless synthetic `=1+1`
   album value. `main.py:1418`–1422 writes external strings as formulas.
   Proposed fix: store untrusted text cells as literal strings and restrict
   listing hyperlink schemes to HTTP(S). The frontend also assigns listing URLs
   directly to links (`static/app.js:1107`). These fixes were not applied.

## Verification and rotation

Python/JavaScript syntax checks, all seven pinned dependency versions, imports,
environment override/auth-header construction, eight ASGI endpoint checks,
live loopback page/static serving, `.env` HTTP rejection and synthetic Excel
export passed. Git ignore checks in a disposable test repository confirmed
14 local paths excluded and 21 source/configuration/manifest/test paths retained.
Checksums confirmed `.env`, caches and original spreadsheets were unchanged.
The temporary server was stopped. Web checks needed execution outside the
sandbox because sandboxed event-loop startup stalled.

Discogs authentication and real wantlist/inventory requests were not exercised;
web API tests used placeholder credentials and synthetic data. No dependency
vulnerability audit was performed.

**Rotation:** no evidence in this copy requires rotation. If the token was ever
committed, uploaded, logged or shared elsewhere, revoke that exposed token and
replace it locally. A new token alone should not be assumed to revoke an old one.
No credentials were rotated. Publication is awaiting your approval.
