# Security review

The default web listener is local to a trusted single-user computer. Shared
access requires a separate HTTPS listener with authentication. The API token
stays server-side. The exchange-rate service receives a separate request
without the Discogs session. Check the Discogs API terms before redistribution.

The export path stores strings as literal cells and limits clickable links to
HTTPS Discogs addresses. The regression suite reopens a generated workbook
to verify both properties. Browser downloads use temporary object URLs.

A search accepts up to 250 sellers and 500 selections. One background search
runs at a time. At most 30 jobs remain in memory. A periodic sweep removes
completed jobs after 30 minutes, within one minute of expiry. The single
process limits POST requests and wantlist refreshes to 20 combined per minute.
POST requests need a declared length no larger than 8 MiB.

These controls assume one server process. Local users share its access and
request budget. The application does not isolate multiple accounts. Offline
tests cannot establish live marketplace availability, permissions or quotas.
