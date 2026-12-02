# Durable ownership and verified synchronization

**English** · [Deutsch](OWNERSHIP.de.md)

The enabled sequential worker now uses durable ownership and operation tracking
before **every** shopping-list write. Connection lifecycle writers update the same
protected ownership records in their existing Vault transactions. This replaces
the former production bypass. C1 preflight and legacy
C2a reservation objects remain evidence only; neither is a remote-write grant.

Independent connections use this protocol. Fresh sealed
activation evidence reserves all selected item assignments atomically with the
connection transition; it is never a remote-write grant. Reviewed owner catalogs
use immutable encrypted `independent_active` metadata. Unreviewed multiple records
retain their old pause. Global destination, duplicate-source/shared-list protections,
owner-qualified UI, sequential scheduling and the reverse-deletion ban remain. Forward removal is default-off and opt-in.
See [B2 activation and locking](CONNECTION_STORAGE.md#b2-management-foundation).
Before each B2 remote operation, fresh positive creator/membership facts are checked
against current competing selections. Dynamic overlap blocks the affected connection;
another independently safe connection can continue. Retained assignments prevent
item transfer even when membership moves.

## Identity, ownership and operation intents

Tandoor identity is `(canonical origin, positive entry ID)`: scheme, normalized
hostname and effective port; DNS aliases are not unified. List membership,
creator and names determine eligibility, never identity. One entry in several
selected lists is one item; equal names on distinct entries stay distinct.
Bring! destination identity is global and independent of account email/origin.
Existing `source_item_uuid` and legacy anchor seeds are unchanged.

Storage 5 separates:

1. **Long-lived assignments** for connection/destination and origin/entry, reused
   by many operations in the same connection. A destination is not acquired anew
   for each operation. Item UUID, original owner/connection and retained mapping/
   approval/archive evidence are encrypted with the assignment.
2. **Individual operation intents** with fresh operation UUID, exact pre/desired
   Tandoor+Bring snapshots, kind, configuration/generation, connection revision,
   attempt state and monotonic journal revision. One journal slot per item holds
   its latest intent; a completed intent can be replaced by a new intent, carrying
   a keyed digest of the previous record. This is compact lineage, not a complete
   per-operation audit archive. Attempted/uncertain slots cannot be overwritten.
3. **Historical protections**: assignments survive mapping removal, source edits
   and disconnect. Archive protection remains attached to the retired UUID. A different
   connection cannot acquire a still-archived entry. Replacement permits only an explicit
   same-owner successor handoff of eligible non-archive entries, retaining the original
   holder and exact completed history. Generic transfer remains blocked.
4. **Legacy C2a holds**, preserved byte-for-byte. A matching acquired C2a claim
   blocks production authorization, including for the same connection. It cannot
   be interpreted as a delivery capability or discarded to simplify upgrade.

An item assignment cannot transfer automatically. Explicit confirmed disconnect
retires that connection's destination assignment only when no production intent
is unresolved; it retains all item/archive evidence. A later setup may use that
retired destination, but cannot take its historical items or bypass C2a holds.
Source changes and ordinary deletion reject while a production intent is unresolved.
The owner can instead explicitly review retirement: a five-minute one-use,
session-bound confirmation binds the exact unresolved intents and configuration.
Retirement atomically deletes only the connection document/credentials and marks
all retained holders disconnected. Every intent and item claim remains; the pending
intent keeps even the disconnected destination fenced against successors.
No timeout, missing remote item or truncated history releases an item claim.

## Authoritative enabled write protocol

`worker.run_cycle` constructs `SynchronizationCoordinator(vault, owner, cid)` and
passes it explicitly into the existing `sync_profile`. The engine refuses to run
without the durable adapter. The synchronization engine and deterministic item
algorithms are reused; there is no second engine or concurrent scheduler.

For Bring ADD/COMPLETE/REMOVE and Tandoor PATCH:

1. Check the live token owner, destination access, selected-source access and exact
   entry identity/membership/creator. Read both current remote states, using bounded
   existing parsers and detail reads where needed. Compare with the operation's
   expected before states. C1 snapshots alone are insufficient.
2. In one `BEGIN IMMEDIATE`, qualify the connection by owner/ID and expected row
   revision/configuration, validate the entire encrypted assignment/intent graph
   and legacy ledger, check activation/retained/legacy conflicts, acquire/reuse
   item and destination ownership, save any pre-write local evidence and persist
   the exact intent as **attempted**. Commit before delivery. There is no network
   I/O or await in this transaction.

   The pinned Bring SDK's implicit 401/502/503/504 mutation retries are disabled.
   Its ETag cache is bypassed for fresh verification, and redirects are not followed.
   The shared aiohttp session also disables implicit PUT/DELETE retransmission on a
   lost keep-alive response; read failures can be retried safely on a later cycle.
   Local HTTP tests exercise the actual SDK/client, not just a mocked method call.

3. Recheck the durable delivery fence. Source editing/disconnect cannot overtake
   the unresolved intent; another handle cannot begin a competing attempt. Deliver
   at most the operation just recorded through the existing API client.
4. Read both services again and require exact desired equivalence, including the
   unchanged opposite-side value. A successful HTTP return alone is insufficient.
5. Atomically CAS-save the resulting mapping/baseline or permitted mapping removal,
   approval consumption, updated retained assignment and intent **completion**.
   The assignment and journal cross-bind operation UUID/revision, so a missing or
   replaced intent cannot masquerade as no prior attempt. Expose revision changes
   to the engine only after COMMIT.

Equivalent initial adoption performs fresh reads and commits mapping, assignment
and a completed local `adopt` intent together; it performs no remote write.
Unequal initial values still require an exact owner-confirmed approval. Consumption
is persisted before delivery; invalidation cannot rearm a consumed attempt.
Legacy attempted approvals without a new journal can recover through existing
read-only equality rules, never through a new unequal write.

All current production writers and transaction/remote boundaries are listed in
[WRITER_COORDINATION.md](WRITER_COORDINATION.md). Ordinary status/labels are
metadata-only: they do not invalidate long-lived assignments or configuration
bindings. Identity/baseline/approval changes validate and project protection inside
their transaction. Error handling re-reads the stored document and saves only safe
status, never a partially modified in-memory engine snapshot after interrupted I/O.

## Recovery and uncertainty

An exception, cancellation or process exit after attempted commit leaves an
attempted or uncertain record. Failed/interrupted delivery is never assumed to
have had no remote effect. A later cycle reads both services only. For non-deletion
operations it can complete the original operation if both exact desired states,
identity, eligibility and configuration/generation still match. It does not send
another write. If equality cannot be established, the operation stays uncertain,
ownership stays held, and that item is quarantined. The engine skips its baseline,
approval, mapping-level absence counters, scope/archive observations and all
mutation paths. Other
items continue only through their own live ownership and exact remote checks.
After a delivery failure it first restores fresh persisted state and validates the
configuration and authority graph, discarding uncommitted engine edits.

Verified credential renewal can carry forward the original operation's
eligibility for read-back under the same connection, accounts, target and source
generation. The recorded intent and configuration evidence remain intact. The
renewal binds eligibility to the exact open operation ID, while delivery still
requires the current connection revision and the intent's original configuration.
[Credential renewal in the vault](CONNECTION_STORAGE.md#credential-renewal-and-superseded-records)

If a complete Tandoor collection read omits the entry, automatic recovery uses
the persisted detail retry window, including for writes without a finalized
mapping. Detail checks stop after 24 hours of continuing absence. An unresolved
intent stays quarantined. Collection reappearance permits a fresh comparison
with the recorded result. Explicit recovery still reads fresh evidence.
[Retry behavior and evidence limits](COMPATIBILITY.md#deletion-evidence-boundary)

Warnings derive from owner-qualified durable pending intents, even with an empty
cached last_error. The dashboard reports partial synchronization, retains the last
fully successful timestamp as history and never reports full success while a pending
intent remains. Source edits stay blocked; reviewed retained-history retirement is
the safe local exit described above. Retirement cannot cancel an in-flight request,
resolve an unknown outcome, release ownership or authorize a new attempt.

Uncertain REMOVE/DELETE operations remain uncertain: absence/truncated history or
404 alone cannot establish deletion. An acknowledged deletion still requires its
normal post-write inspection before local completion. There is no automatic
operator override/release/retry interface. Successful non-deletion recovery may
resume ordinary processing; it never resets attempted to reserved.

A response lost after local COMMIT is handled by inspecting the existing slot;
a completed mapping is processed normally. New operations replace only completed
slots and use new operation UUIDs/revisions. Process tests cover exits before claim
acquisition, after uncommitted claim insertion, after attempted commit/before
I/O, after delivery, before/after verification, at completion-COMMIT entry and after
COMMIT. Restart checks complete local state and no blind redelivery. Tests do not
simulate hardware power loss at every byte of SQLite's COMMIT; FULL-synchronous
WAL supplies the local durability boundary.

SQLite cannot freeze remote membership or provide upstream compare-and-swap.
Read-only exact equivalence is observed at a point in time; it is not proof of
exactly-once delivery, permanent visibility or exclusive access by other clients.
Deletion recovery, identity transfer/reuse and overrides of unverifiable outcomes remain
disabled. The owner can request fresh exact non-destructive outcome verification
through the existing guarded recovery path, never redelivery. Modern mapped
conflicts can receive a new reviewed operation only without an unresolved intent;
the original completed journal slot advances with its existing digest chain.
Expired/invalidated approvals can be renewed only if all remaining decisions are
unused and have no journaled operation. Their original headers and decisions remain
in strictly validated encrypted `retained.approval_history` on each ownership holder
(20 renewals/256 KiB per identity, no eviction). The replacement and retained history
commit atomically. See the [user-facing review and rollback limits](USER_GUIDE.md#safe-conflict-and-uncertainty-guidance).
Quarantine may be permanent; retirement retains the destination fence
permanently while any intent is unresolved. Global authentication, malformed snapshots,
corrupt storage, shared approval invalidation and ownership conflicts may still pause
the connection when independent safety cannot be established. No timeout or elapsed
time supplies delivery evidence.

## Storage 5 and clean installation

Connection JSON uses schema **2** and retains the original `vault.key`/Fernet format. Storage 5 uses the connection, C2a operation/claim and production authority tables.
The production tables are:

```sql
CREATE TABLE ownership_assignments (identity_key TEXT PRIMARY KEY NOT NULL, ciphertext BLOB NOT NULL);
CREATE TABLE sync_intents (identity_key TEXT PRIMARY KEY NOT NULL, owner_key TEXT NOT NULL,
    revision INTEGER NOT NULL, ciphertext BLOB NOT NULL);
CREATE INDEX sync_intents_owner ON sync_intents(owner_key);
```

Identity keys reuse domain-separated HMAC `ledger.item.v1`/`ledger.destination.v1`;
owner-qualified intent indexes use `ledger.owner.v1`. Configuration and compact
previous-record digests use `sync.configuration.v1`/`sync.history.v1`. New table
indexes expose no credentials, raw owner/creator, origin, entry, item names or
Bring UUID. Counts, keyed relationships and Fernet timestamps remain observable.
Both new encrypted payload formats are version 1 with exact envelopes, identity/
owner/revision validation and bidirectional graph checks. Capacity is 50,000
assignments and journal slots, with at most 2,000 historical holders per identity; exhaustion fails closed without evicting history.

The vault checks ciphertext and ownership links on startup. Beta.7 starts on a
fresh data volume. Keep the old volume, image and configuration for rollback.
The local volume cannot undo remote writes. [Clean installation and rollback](MAINTENANCE.md#clean-installation-for-020-beta7)

## Item reactivation

A missing counterpart or an archive keeps its existing owner and source
assignment. Only a fresh positive Tandoor observation can arm automatic
reactivation. The baseline separates visible food name, numerical amount, unit
and checked state. A subsequent open-item edit or observed reopening can
authorize an ADD. Known access, scope or configuration changes require fresh
evidence. The archive action can supply reviewed consent for an unchanged open
item. Both entry points use the same ownership and delivery gates.

The journal reserves a UUID4 for the ADD and preserves the predecessor link
and exact completed intent. The previous target and the previous archive
remain protected until verified local completion, and their history remains
encrypted after it. The accepted UUID remains assigned to the same Tandoor
entry and connection. Retained history has a 50-record and 256 KiB limit per
holder. Capacity exhaustion leaves the item paused. A connection replacement
on the same Bring! list is blocked if it would lose an accepted UUID.

## Retained C1/C2a/C2b1 contracts

C1 `read_snapshot`, `evaluate_ownership` and `ownership_preflight` remain bounded,
owner-qualified diagnostics with process-local HMAC seals, full-document/catalog
bindings and a 60-second lifetime starting before I/O. Their reports always return
`authorizes_remote_writes == False`; `reserve_claims`/`release_claims` reject.
Their conservative full-document binding may expire after bookkeeping; production
long-lived assignments deliberately do not use that binding as ongoing ownership.

`OwnershipLedger`'s C2a proposal/acquisition/attempt/uncertain/completed/invalidated/
abandoned APIs remain backward-compatible evidence-only storage methods. Acquired
holds remain permanent; only unacquired proposals may be abandoned. Its
`complete_local` digest is an audit receipt, not a remote verifier. Existing tables,
encrypted payload version 1 and state graph remain validated and preserved.

`ConnectionLedgerCoordinator.reserve_with_labels` remains the internal
atomic label+reservation demonstration. Its preparation cannot cross a managed
transaction; public methods reject nesting and helpers reject autocommit/manual
BEGIN. It is not used to authorize production writes. Production uses the distinct
long-lived assignment and attempt functions in the **same ledger/Vault**, not
per-operation destination reacquisition or another database connection/framework.


## Connection management and reviewed archives

See the [user guide](USER_GUIDE.md#review-and-archive-mappings) for connection
management and archives. A batch reviews up to 20 identities. Fresh reads at
review and confirmation precede one all-or-nothing transaction. The transaction
binds owner, session, connection, exact set, identity, configuration and expiry.
Archives retain both identities and make no remote writes. Attempted or uncertain
operations, pending reconciliation and ownership conflicts block archival.

Each connection supports at most 10,000 archived mappings. Further archival is blocked at that limit; existing history is retained.

## Reviewed destination/account replacement

The management flow creates a new logical connection and permanently pauses its
predecessor in one immediate transaction with sealed activation, original row CAS,
new reservations and the handoff of eligible source assignments. No remote item
write occurs. Reciprocal encrypted connection metadata records lineage; archives
stay on their original holder and their source IDs remain excluded in successors.
Original destination reservations persist, even after an empty-source replacement.
Same-list account changes can share that reservation only through explicit lineage.

A holder's optional `retained.handoff` has exactly `to` and `completed_intent`.
The latter is null or the entire original completed journal record, validated with
its original owner/connection/revision and exact UUID. The old holder's live intent
pointer is cleared only when that completed slot has been retained, in the same
transaction. Unresolved slots and C2a holds block replacement. All historical
mapping, archive and approval evidence stays intact; only the new active holder
can use the live slot. Assignment checks follow same-owner non-archive handoff
chains, rejecting unrelated holders, disconnected chains and cycles. Archiving a
successor still fences that identity. No lineage grants a remote retry.

`retained.successor_connection` on the original destination holder binds its
historical connection to the successor. Older storage-4 binaries reject these new
strict retained fields instead of ignoring a pause and restarting a predecessor.
No startup migration, table/version/key change or down-migration is provided.
Rollback after first use requires the matching complete pre-replacement volume.
See [the full lifecycle and limitations](CONNECTION_STORAGE.md#future-destination-change-reviewed-successor-not-in-place-mutation).
