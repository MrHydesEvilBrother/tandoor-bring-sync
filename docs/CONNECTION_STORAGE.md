# Connection storage, ownership ledger and startup

**English** · [Deutsch](CONNECTION_STORAGE.de.md)

Advanced reference for [Vault](../selfservice/vault.py) and
[activation](../selfservice/activation.py). For operational steps, see
[updates and backups](MAINTENANCE.md#backup-and-rollback).

## Storage version 6

SQLite uses storage version **6** and encrypted connection documents use
schema **2**. These versions are independent of the application version.
`profiles.sqlite3` holds the connection, assignment and operation tables.
`vault.key` (mode 0600) contains the original Fernet key.
[Ownership protocol and retained legacy holds](OWNERSHIP.md)

The single authenticated `tandoor_binding` row records the exact origin and
operator-assigned installation UUID. The offline adoption of version 5 validates
connection and ledger origins and commits only the new row and schema version.
All connection, assignment, reservation and intent ciphertexts remain intact.
[Installation binding and adoption](INSTALL.md#tandoor-installation-binding)

## Format and authorization boundary

| Stored data | Visibility and binding |
| --- | --- |
| `connections(id, uid, revision, ciphertext)`, indexed by `uid` | Opaque UUID, numeric owner, revision and row count are visible. The encrypted `connection_id`, `user_id`, `revision` and `schema` must agree with the row. |
| Configuration and status | Origin, sources, scope, destination UUID, credentials, mappings, comparison baselines, timers, notices, labels and status are encrypted. Suppression evidence and live target UUIDs are encrypted with the connection. |
| Assignment and intent tables | Keyed pseudonymous indexes, opaque IDs, revisions and row relationships are visible. Raw identities, snapshots and retained evidence are encrypted. |

New connection IDs use random UUID4 and confer no authority. HTTP uses the session-validated owner. A foreign,
unknown or deleted ID returns the same 404. Scoped `/connections/{cid}` routes
use route identity and server-held drafts, and read only owner-qualified data.
Unqualified management refuses to select among multiple profiles. Vault's
legacy adapters likewise refuse ambiguous owners. Only trusted activation and
worker code read the global authority catalog.

## Startup and storage validation

A fresh volume initializes only when the key and all database files are absent.
Existing databases open without creation. Vault checks the schema before WAL and
again in an offline `BEGIN IMMEDIATE` transaction. A fresh vault commits its
tables and storage version together. On restart Vault checks table and index
layouts, SQLite integrity, ciphertext and the ownership graph before the worker
starts. Invalid or incomplete state stops startup.

Upgrading from a storage format that predates the private beta.7 requires an empty volume. Keep the stopped
old volume and its image and configuration for rollback. [Clean installation](MAINTENANCE.md#clean-installation-for-020-beta7)

## Credential renewal and superseded records

Renewal binds an authenticated Bring! account UUID to the existing connection
and verifies the exact Tandoor account on the bound instance and the configured
source and destination lists. The preview and confirmation use fresh reads and a
single-use session-bound draft. The final immediate transaction checks the row
revision, instance binding and journal state and changes only credential fields
and their verification metadata. A new credential generation invalidates
previous removal timers and suppression evidence for future writes. Existing
assignments, mapping UUIDs, source generation and intent rows are preserved.
An exact original non-destructive outcome can still be confirmed with the new
credentials. That permission is bound to the original operation ID and source
generation and applies only to read-back. See the
[ownership protocol](OWNERSHIP.md#recovery-and-uncertainty).

A reviewed account or destination replacement removes the token, Bring! email
and password from the superseded connection in the same transaction as the
successor and ownership handoff. Its lineage, destination reservation, mapping
and archive evidence, and operation history remain protected. A superseded
record is excluded from setup credential reuse.

On startup, both readable storage versions use their existing immediate
transaction to remove the three credential fields from legacy superseded
connection records. The encrypted schema-2 document accepts all three fields
on a legacy superseded row only during this startup conversion. Live rows still
require credentials. SQLite table layouts and version numbers stay at 5/6.
The conversion runs with origin checks and full ownership validation before
commit. A failed or interrupted conversion rolls back, and subsequent starts
are idempotent. The conversion preserves row revisions and ledger ciphertexts.
Use the complete stopped pre-upgrade backup, original key, image and
configuration when rolling back to an older binary. Older binaries require
credentials on all connection rows and reject scrubbed history. SQLite pages,
WAL files, storage snapshots and historical backups may retain old ciphertext.
[Backup and rollback](MAINTENANCE.md#backup-and-rollback)

## History capacity

The validated catalog supports 2,000 connection records, including superseded
history. The ledger supports 2,000 legacy operation records, 50,000 records
each for claims, assignments and synchronization intents, and 2,000 holders
per assignment. A successor can carry up to 10,000 archived source exclusions.
Existing per-item approval and reactivation limits also apply. Capacity
diagnostics indicate which limit was reached. Preserve the vault and backups
for investigation. History is retained to prevent unauthorized reuse and replay.

## Suppression and item reactivation

A suppressed link stores canonical name, quantity, unit and checked evidence,
with source identity, membership and configuration. A verified successor's
Bring! UUID is stored in `item_targets` and stays bound to the assignment even
if the live mapping is later removed. The encrypted holder keeps each
predecessor link, archive evidence and the exact previous completed intent.
A new intent reserves its UUID before delivery. Active UUID rotation and
journal completion commit together after read-back. The original UUID
remains protected. [Ownership protocol](OWNERSHIP.md#item-reactivation)

<a name="c1-ownership-evidence-pr-11"></a>
<a name="retained-c2b1-compatibility-interface-pr-13"></a>

<a name="reusable-ownershipcollision-rules"></a>

## Reusable ownership and collision rules

See [ownership and retained C1/C2a/C2b1 interfaces](OWNERSHIP.md#retained-c1c2ac2b1-contracts).
The same owner cannot duplicate a canonical source. A shared list excludes
competing own/shared scopes. Separate owners' own scopes require different
destinations and current creator/membership evidence. Bring! destination UUIDs
are global even across logins. Compare normalized UUIDs while retaining stored
values. Overlapping known entries, even across different lists, or conflicting
legacy records block affected work. An eligible disconnect may resolve a legacy
collision, while historical item and unresolved-operation protections persist.

## B2 management foundation

### Activation and durable claims

Reviewed independent connections extend the owner-bound collection
reads. `read_activation` verifies token ownership, list access and complete
entry membership for the candidate and the other live connections of the same
owner. It also reads peers whose sources could overlap any of those connections.
Two own-only scopes with different creators are disjoint. A named-only scope
and an unassigned-only scope are also disjoint. Either proof uses validated
configuration on the bound Tandoor installation. Different named lists can
contain the same entry. If such a peer loses access and disjointness is uncertain,
the operation stops. Positive overlap and contradictory membership also block
activation. Every retained item and destination claim continues to apply.

Sealed evidence binds the candidate's configuration and revision and the
catalog's authorization and synchronization state. Worker timing, activity
and routine error status can change without invalidating the catalog evidence.
Credentials, selections, baselines, reconciliation, and safety-related
errors stay bound. The connection being changed still uses strict row CAS.
Preview checks Bring! access and compares current snapshots.

`Vault.activate_connection` and `configure_sources` check the seal and catalog,
validate the authority graph and legacy holds, reserve current entries and commit
the connection change in one immediate transaction. They create no attempted
shopping operation. Successful review records encrypted `independent_active`
metadata and advances affected revisions. Unreviewed multiple records for one
owner retain their pause until full review. Before later delivery the coordinator
rechecks positive source facts against current competing selections.

### Routes, drafts and locking

Use the [security reference](../SECURITY.md#setup-draft-and-activation-boundaries)
for draft lifetime and request checks. Connection-specific setup, name refresh,
mapping and disconnect routes select one owned record. Initial setup uses
`/setup/…`. Origin, session and CSRF still apply. Disconnect challenges bind
the selected record, configuration, generation and unresolved intents for
five minutes. Reviewed retirement requires an additional acknowledgment.

Writers lock **connection → owner → SQLite**. New setup locks **owner → SQLite**
and never waits for a connection. A single 60-second deadline per request covers
session checks, lock waits, both services' reads and entry into the commit.
SQLite lock waits are capped by the remaining time. If the deadline expires
before commit, the transaction rolls back. An in-progress durable SQLite commit
runs to completion. Comparing the sealed global catalog state catches concurrent
peer changes without locking every connection.
No SQLite transaction spans a network await. [Writer inventory](WRITER_COORDINATION.md)

<a name="future-destination-change-reviewed-successor-not-in-place-mutation"></a>

### Reviewed destination or account successor

Replacement keeps Tandoor origin, token, sources and scope fixed. The read-only
review checks the old list, the proposed new list, full open/purchased snapshots,
source access and competing ownership. It is session-bound, single-use and
five minutes long. Changed snapshots, local state, invalid session, failed
reads or restart require a new review. Known unequal successor UUIDs require
explicit reconciliation approval. Cancel makes no persistent change.

One immediate transaction validates the seal, exact catalog and original row,
inserts a fresh successor, reserves eligible claims and permanently pauses the
predecessor. Both records bind encrypted lineage. The successor uses new UUIDs
and starts with removal off and no copied baselines. Archived source IDs stay
excluded. Completed operation evidence stays in predecessor history. The old
destination remains reserved, and the same list can be shared only through
reviewed lineage. Unresolved/C2a work, conflicts, unavailable old access or
unrelated reserved destinations block the switch. It makes no shopping writes.
A later disconnect cannot revive the predecessor. [Retained graph](OWNERSHIP.md#reviewed-destinationaccount-replacement)

<a name="completed-sequence-and-remaining-work"></a>

## B1 source setup and reconfiguration

`source_selection` stores up to 100 sorted unique positive signed-64-bit list
IDs and `include_unassigned`. At least one source is required. An unassigned
entry has an explicitly empty `shopping_lists` array. UI sentinel IDs do not
belong in storage. Own/shared scope is independent. `source_selection_active`
records review of a foundation record, and optional `source_names` stores
labels for selected IDs only.

Source editing keeps credentials, destination, scope and historical ownership.
Preview fingerprints configuration, credentials, baselines, approvals, warnings,
timers and both snapshots. Ordinary bookkeeping such as row revision,
`last_success`, `source_sync_pending` and `activity` does not alone invalidate
the preview. Changed relevant state needs new confirmation. A confirmed edit
advances `source_config_revision`, so changing values and then restoring them
does not revive a stale review. The worker can run between wizard requests.

## Lifecycle, locking and Phase A worker

Creation and save validate owner, exact ID and row revision. A stale save
cannot overwrite a newer row or resurrect a deleted one. Ordinary worker
saves cannot change credentials, source configuration or review capability
metadata. Selected operations re-read the record after waiting on locks.

The worker processes sequentially, then sleeps 60 seconds. It skips a connection
already running. It reloads authoritative rows and only reuses decoded records
when owner, ID, revision and ciphertext match. The engine receives a copy.
An unreadable record prevents global validation and all remote work that cycle.
A remote API failure affects its own connection. Full catalog comparisons and
overlap scanning can still take quadratic work. One process per volume is
required. SQLite provides neither a distributed lease nor exactly-once delivery.

## Backup, update and rollback

Use the [offline backup and restore procedure](MAINTENANCE.md#backup-and-rollback).
Record the reviewed revision, image digest or artifact, stack files, environment
and actual volume/network identity. Back up the whole stopped volume including
the original key, database, sidecars, permissions and numeric owners.

The private beta.7 rejects volumes adopted into storage format 6. For rollback, use the
complete pre-adoption volume backup with its matching image and configuration. Local restore cannot undo shopping-list changes.
Keep keys, mappings, lineage and protected attempts together with the volume.

<a name="explicit-per-item-resolution-b1"></a>

[Per-item archival and recovery](USER_GUIDE.md#review-and-archive-mappings)

## Optional forward-removal state

Absent `auto_tandoor_delete` means off. Only enabled modern documents store
`true`. Reviewed setup/source edits bind this flag into activation and journal
configuration. Source changes and observed failures reset encrypted waiting
evidence (`deletion_candidate`), retaining mappings, claims, archives and
intents. Verified removal completes its journal but retains ownership.
Uncertain removal keeps its mapping and cannot recover from absence or retry.
[Operation and evidence limits](COMPATIBILITY.md#deletion-evidence-boundary)

## Bounded diagnostic metadata

Encrypted `activity` keeps up to 300 events per connection, 1 KiB JSON each,
with finite UTC timestamps, allowlisted codes, names up to 128 characters,
an entry ID up to 20 digits and optional candidate start time. Writers prune
records older than 14 days and readers filter expiry independently. Ordinary
saves preserve stored history. The field is excluded from `review_state`
fingerprints while revision, configuration and safety checks still apply.

Candidate observations join state transactions. Removal attempt, uncertainty and
verification join the corresponding journal transition. Operator JSON appears
after commit with UTC and allowlisted codes, without item or user identifiers,
shopping data, credentials or raw errors. `candidate_started` is an observation,
`removal_attempted` records durable intent, `removal_verified` follows verified
local completion and `removal_uncertain` blocks retry. `operation_uncertain`
covers other writes, and `sync_failed` gives coarse reasons. Compose rotates
logs at three files of 5 MB. There is no external telemetry or plaintext
activity file. Crashes can leave an attempt without a later diagnostic event.
Pruning preserves protected ownership and journal data and may leave SQLite's
allocated file size unchanged.
