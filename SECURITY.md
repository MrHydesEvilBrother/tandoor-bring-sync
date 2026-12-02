# Security policy and trust boundaries

**English** · [Deutsch](SECURITY.de.md)

Report security issues through
[GitHub Private Vulnerability Reporting](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/security/advisories/new).
Include a minimal reproduction with test data, the affected commit, impact and
sanitized logs. Keep credentials, cookies and full profiles private.

## Authentication and storage

Each web request to a user route verifies the existing Tandoor session against the configured HTTPS `/api/user-preference/` endpoint. Within the bound installation, the authenticated numeric user ID authorizes access to its own encrypted connections. Connection IDs alone grant no access. The HTTP client does not retain upstream cookies between users. POSTs require the exact configured Origin, a URL-encoded bounded body and a constant-time-checked HMAC token bound to the current session. The language preference conveys no authority and its write endpoint uses the same checks. Responses use `Referrer-Policy: same-origin`: same-origin HTML form navigations retain their browser-generated Origin, while cross-origin destinations receive no Referer. Missing, foreign and `null` Origin values remain forbidden; proxies must never fabricate or rewrite Origin. Responses prohibit caching, framing and external content. Styling is served locally under the configured prefix; CSP allows same-origin styles and scripts without inline execution. API redirects are disabled to avoid forwarding credentials to an unexpected target; pagination is constrained to the expected endpoint.

Fernet authenticated encryption covers each profile, including credentials and item mappings. SQLite exposes opaque connection IDs, numeric owner IDs, optimistic revisions and row counts; credentials, source/destination identifiers and synchronization state remain encrypted. `vault.key` must be private (0600); the original key and database are required for recovery. Versioned storage checks run before the worker starts. Missing keys, existing keys with missing/empty/unrecognized databases, corrupt state and unknown schema versions fail startup before creating the synchronization worker. A fresh key/database pair is created only for a genuinely unused volume; existing databases are opened without creation. SQLite-managed statistics from ANALYZE are allowed with validated layouts; application schema/integrity checks remain strict. Rollback requires the complete matching pre-migration volume backup, original key, compatible image and configuration. Check both services before resuming synchronization because restoring local state leaves external changes in place. See [migration and rollback boundaries](docs/CONNECTION_STORAGE.md#backup-update-and-rollback). Old stored message strings remain readable but are not rendered verbatim in the UI. Encryption does not protect against the host, Docker/Portainer administrators, a compromised process, or theft of both key and database. All are trusted. Passwords exist in process memory and the unofficial Bring! library receives them for authentication.

Storage version 6 binds each volume to the exact configured HTTPS origin
and an operator-assigned UUIDv4 (`TANDOOR_INSTANCE_ID`) in an authenticated,
encrypted record. Startup requires a valid, matching binding. The bridge also
checks it before protected web requests, local write transactions and outbound
requests. The worker rejects stored connections from a different origin.

Version 5 volumes require explicit offline adoption after the operator verifies
the original Tandoor database and matching backups. Adoption checks connection
and ownership history origins and atomically records the binding. It preserves
the key, encrypted profiles, mappings, item UUIDs, reservations and pending
write intents. Earlier storage formats require a new volume.
[Installation binding and offline adoption](docs/INSTALL.md#tandoor-installation-binding)

Use exactly one replica and a dedicated volume per Tandoor installation. The examples drop capabilities, run as UID/GID 10001, use a read-only filesystem and keep persistent data outside the image. Use a [same-origin HTTPS reverse proxy](docs/REVERSE_PROXY.md). Do not disable TLS verification, expand cookie domains to unrelated services, rewrite Origin to bypass checks or publish the backend port. Protect proxy logs too. The UI omits raw exception text and old stored error strings. Synchronization activity and operator logs have separate privacy limits. [Diagnostic fields and retention](docs/CONNECTION_STORAGE.md#bounded-diagnostic-metadata)

## Remaining risks

Tandoor 2.7.2 exposes no stable database identity through its supported API.
The operator-assigned UUID records the deployment pairing. Replacing the
database at the same origin while retaining that pairing can leave the switch
undetected and let matching numeric user IDs access old connection data.
Stop the bridge before changing the upstream database. Use a new UUID and an
empty volume for an unrelated or reinitialized database. Restore only a
verified matching pair of Tandoor and bridge backups.
[Database replacement and restore](docs/INSTALL.md#domain-changes-restoration-and-replacement)

Before public release, verify the integration against real Tandoor and Bring!
services using disposable lists.
The [compatibility record](docs/COMPATIBILITY.md) distinguishes operator reports,
mocked tests and unverified scenarios. Optional Tandoor → Bring! removal is off
by default. Its ten-minute guard cannot distinguish persistent visibility loss
from deletion in all cases. Remote edits can race with writes. Review conflicts
and uncertain operations using the available reviews. Ownership checks reject
conflicting destinations and pause affected work. Run a single instance per
volume and avoid overlapping synchronizers on the same lists.

Source dependencies and the base image are pinned but require ongoing vulnerability review and deliberate updates. Pins and hashes are not a vulnerability scan. Runtime images enforce binary-wheel SHA-256 hashes and retain native/base/wheel notices. Public distribution still requires the platform-specific native/license inventory and source-obligation review. An unset image publication gate disables the corresponding path. Private mode rejects public packages. A future public release requires a separately approved existing public package, additional public gate, explicit typed public authorization and protected environment; the workflow never changes visibility. See [GHCR.md](docs/GHCR.md).

## Setup draft and activation boundaries

An unfinished wizard is not a profile and never participates in synchronization. Drafts are Fernet-encrypted in memory, keyed by user ID, bound to the session HMAC and limited to 100 drafts of at most 1 MiB each before encryption. They expire after 60 minutes from the start (activity does not extend the deadline), with checks on access and cleanup on worker cycles, and are discarded at restart/shutdown. Expiry during activation blocks persistence. Plaintext credentials necessarily exist while requests are processed; the trusted-host boundary still applies. No tokens/passwords are reflected into HTML, query strings, cookies, JavaScript or browser storage.

Every wizard POST keeps the existing session, exact-Origin, CSRF and body-size checks. Opaque single-use form revisions and per-user locks serialize stale/repeated tabs. Going back to change credentials discards later selections/preview. Preview reads only; activation revalidates token ownership, list access, snapshots and the current session before atomically saving the connection. A changed snapshot requires a new explicit confirmation. Shared-list exclusivity is checked again with no await before local persistence. This does not create a distributed transaction: remote changes after the final check still use the existing sync/conflict/deletion rules.

Optional list display names can be retrieved through a protected POST for older profiles. This reads remote metadata and updates only local display-name fields. No automatic token revocation, manual sync or remote deletion action is added to the dashboard. Browser-test authentication mocks are confined to `tests/browser_fixture.py`, bound to loopback and excluded from the image. Never deploy that fixture as the application.


The connection worker uses per-connection/per-owner locks and owner-bound optimistic saves; failures of a remote API affect only that connection. An unreadable local record prevents establishing global ownership and blocks remote work for that cycle. Run one process/replica per volume; local locks/revisions are not a distributed remote-operation lease. Restoring older local state never restores remote Tandoor/Bring! state. Keep full stopped-volume backups including key/database/sidecars and record the matching revision/image/stack configuration.


Worker ownership refreshes always query current database rows. Decoded records are reused within a cycle only if owner/ID/revision/ciphertext are unchanged, and mutable engine state is copied from the same refreshed catalog. A failed refresh cannot authorize remote work through stale cached ownership. Production reservation and delivery checks use the current catalog. [Writer coordination](docs/WRITER_COORDINATION.md)


## Initial reconnection approvals

Initial UUID matches are compared for normalized name, quantity/unit and completion; UUID identity alone never authorizes unequal baseline adoption. Read-only preview/final activation retain all session/Origin/CSRF/revision/expiry checks. Encrypted per-item approvals bind owner, connection ID, origin/source/destination/scope and exact snapshots. A five-minute maximum absolute deadline and persisted one-attempt consumption precede any overwrite. Worker revalidates token owner, list access and snapshots before writing, then verifies both representations. Failed or uncertain operations cannot be retried blindly. Only observed equality may safely recover a baseline for a supported non-deletion operation.

The remote services provide no atomic cross-service compare-and-swap. An external edit can race between the final read and write/verification. Verification detects observed divergence and pauses, but cannot prevent or undo an edit in that gap. Operators must use disposable lists for acceptance testing; no live write compatibility is certified. Historical established unequal baselines are preserved, not automatically repaired.

Before an operator-controlled update, stop the service and back up the complete volume, original key, revision/image and configuration. Do not run an older image against connections containing pending reconciliation: older code ignores this new field and retains the unsafe initial-adoption behavior. A rollback needs a matching pre-update backup and review of actual remote changes; restoring local state cannot undo remote writes.

<a name="deutsch"></a>

[Deutsche Fassung](SECURITY.de.md)

<a name="sicherheitsprobleme-melden"></a>

[Sicherheitsprobleme melden](SECURITY.de.md)

<a name="sicher-betreiben"></a>

[Sicher betreiben](SECURITY.de.md#authentication-and-storage)
