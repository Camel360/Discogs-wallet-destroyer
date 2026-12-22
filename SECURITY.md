# Security and risk register

Use the web interface on a trusted computer. The server handles the API
token, username, wantlist and marketplace queries. Private LAN access extends
that trust to authenticated devices. See [access settings](README.md) and
[control details](SECURITY_REVIEW.md).

| Risk | Implemented control and evidence | Remaining action |
|---|---|---|
| Account disclosure | Loopback default, host and origin checks, HTTPS and Basic authentication for LAN. See tests/test_security.py. | Keep the host private and use a unique LAN password. |
| Spreadsheet injection | Literal text cells and approved listing links. Tests reopen a workbook. | Treat other exports as untrusted. |
| Resource exhaustion | Request budget, single search and job expiry | Monitor quotas and avoid multi-worker deployment. |
| Data retention | Temporary in-memory search results, ignored local files | Remove unneeded exports and caches manually. |
| Credential disclosure | Server-side environment loading and generic error messages | Revoke exposed tokens at Discogs. Never share console captures or account exports. |

Stop the application before deleting local data. Review seller_cache.json,
exchange_rates.json, sellers.txt, chaos_results.xlsx, exports/ and browser
downloads. Remove only files you no longer need. Removing .env does not
revoke a token. Debug and verbose terminal output may contain public listing
details or seller identifiers. Avoid collecting it in shared CI logs.

## Reporting and verification

Use GitHub's private vulnerability reporting if enabled, or a private channel
agreed with the maintainer. If neither is available, request a private channel
without posting details. Include the affected revision, impact and a synthetic
reproduction. Never post credentials or real account files.

Install requirements-security.txt in a separate Python 3.12 environment.
Run the following there from the project root.

```sh
pre-commit install
pre-commit run --all-files
pip-audit --disable-pip --no-deps -r requirements-lock.txt
bandit -r -lll -x ./tests,./.venv,./.venv-security .
cyclonedx-py requirements requirements-lock.txt --output-reproducible --of JSON -o sbom.json
```

The local hook checks staged files. CI checks the tracked snapshot, audits
pinned Python packages, blocks high-severity Bandit findings and runs Linux
and Windows tests. Review lower-severity findings separately. Review every
new fingerprint before accepting a baseline change. Never regenerate the
baseline just to pass a check. Rescan history before public release.

The CycloneDX inventory covers the application and test lockfile. It excludes
operating system packages, CI tooling and separately bundled assets. Regenerate
it when dependencies change. Dependabot proposes weekly updates. Review pins,
transitive dependencies and regression results together.

See [third-party inventory](THIRD_PARTY.md) for dependency and API terms.
