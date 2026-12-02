# Production writer coordination

**English** · [Deutsch](WRITER_COORDINATION.de.md)

The enabled sequential worker now uses durable ownership and attempted operation
intents before shopping-list mutations. Every connection lifecycle writer projects
retained identity protection in the same Vault transaction as its local change.
See [OWNERSHIP.md](OWNERSHIP.md) for the protocol, storage and recovery.

## Architecture and integration boundaries

`ownership_assignments` stores reusable destination and Tandoor-entry ownership;
`sync_intents` stores one latest individual intent per item. Completed slots may
advance to a new operation UUID with a revision/digest chain; unresolved slots
cannot be reused. Assignment and intent UUID/revision cross-bind each other.
`OwnershipLedger`'s original C2a bundles remain retained evidence-only compatibility
state. Matching legacy claims block production; a reservation is not promoted to
authority. There is one Vault handle/SQLite transaction framework and one sync
engine; no per-operation destination reacquisition or second scheduler.

The production `SynchronizationCoordinator` provides `begin`, `delivery_fence`,
`pending`, `uncertain`, `restore_quarantined`, `save` and `recover_verified`. The engine requires the
adapter explicitly, performs fresh remote checks using existing clients and routes
all writes through its one local `deliver` helper. No SQLite transaction spans a
network await. Verified local completion saves mapping, retained evidence, journal
and graph binding together. Ordinary metadata saves preserve claims/configuration.

## Complete writer inventory

All listed mutations retain owner-qualified access, expected row revision and
existing application gates. Identity-changing writes validate current encrypted
ledger/assignment/intent state; no historical conflict is assigned to a winner.
“Before/after” below refers to shopping mutations, not read-only preview/API calls.

| Writer and callers | Affected identities | Current transaction and remote ordering | Claim/attempt enforcement | Revision/generation evidence |
| --- | --- | --- | --- | --- |
| Creation: `__main__.setup_action(activate)` → `Vault.activate_connection`; internal foundation/legacy adapters remain guarded | New connection/destination, supplied mappings and Reconciliation decisions | Reviewed reads precede one insert + protection-projection transaction; no shopping write in setup | Global collision checks and durable retained destination/item conflicts; no archive transfer; sealed B2 full-catalog scope evidence for the additional-connection UI | Authenticated owner/ID, absence of new ID, complete validated catalog and reviewed setup; generation/UUID anchors preserved |
| Source/configuration: `setup_action` → `configure_sources` | Scope/opt-in removal preference and generation; existing claims/archives remain | One sealed B2 scope/catalog recheck + claim reservation/CAS/projection transaction after preview | Any unresolved production intent blocks edit; removed-source items retain ownership; approvals project retained protection | Expected row revision, incremented source generation, exact source/approval bindings; ordinary saves still cannot change configuration |
| Credential renewal → `renewal.renew` | Existing connection and source generation, same verified upstream accounts and lists | Session-bound read-only review, then a sealed row/journal CAS in one immediate transaction | Existing mappings, reservations, and open intents persist. Exact operation IDs may carry read-back eligibility | Credential generation invalidates stale write evidence. Delivery uses the original configuration and ordinary revision fence |
| Worker create/adopt: `sync_profile` → `SynchronizationCoordinator` | Exact origin/entry, deterministic Bring UUID, destination | Writes follow committed attempt; verified mapping and journal completion commit together. Adoption uses fresh reads and local completed intent, no remote mutation | Reuse own assignment/acquire unclaimed item, reject foreign/archive/legacy holds, fence unresolved slots; no destination conflict with another item in same connection | Connection CAS, original configuration hash/generation, operation UUID/journal revision; read-back exact t/b equivalence |
| Worker existing baseline/observation: existing-link branches → coordinator `save` → `_save` | Baselines, missing counts/timers, source/review notices, archive visibility | Local observations save in own transaction; mutation branches use the guarded attempt/verification protocol | Projection retains every identity/old mapping; unresolved item baselines cannot be overwritten; metadata does not release ownership | Row CAS and journal state; generation/configuration checked for each attempt/completion |
| Bidirectional checked/reopened/text: `sync_profile` → `deliver` | Tandoor checked flag and Bring purchase/recent/item baseline | Attempt commit → Bring ADD/COMPLETE or Tandoor PATCH → fresh inspection → atomic baseline/completion | Exact item/destination ownership and before/desired pair; one authorized operation; lost result blocks retry | Live owner/source/destination access, creator/membership, configuration/generation, row/operation CAS and exact after states |
| Retired legacy removal/deletion | Existing legacy mapping and retained operation history | No new legacy REMOVE or Tandoor DELETE delivery | Legacy mappings, timers, claims and historical intents remain retained; unresolved removals stay quarantined without retry | The source editor upgrades in place with the deployed UUID anchor; only reviewed modern opt-in forward removal below can remove an item |
| Worker opted-in forward removal: missing modern entry → existing `deliver` | Exact mapped entry/Bring UUID; retained item/destination ownership | Encrypted candidate persists first; fresh independent complete/detail reads 600+ seconds later → existing attempted intent/fence → one REMOVE → fresh verification → atomic mapping/journal completion | Explicit default-off consent; unchanged open baseline only; visible scope exits, archives, conflicts and any unresolved intent block removal. Scope edits, disabling and observable failures reset candidates | Preference/configuration/generation MAC, row CAS and unique assignment before candidacy and delivery. Ambiguous removal stays quarantined without retry |
| Worker cycle completion: final `save` | `last_success`, `last_error`, `source_sync_pending` and resulting document | After preceding operations/verified saves; metadata CAS transaction | Does not mark an unresolved attempt completed; pending items are quarantined and successful-cycle timestamps never advance while they remain | Latest row CAS; long-lived claims/configuration bindings unaffected by metadata |
| Worker error/pauses: `run_cycle` and `sync_profile.pause` | Safe status and stronger reconciliation invalidation | Error handler re-reads persisted document; metadata save after failed/interrupted I/O, or before writes for activation pause | Retains attempted/uncertain state and all claims; never saves partially modified engine baselines after an error | Fresh row revision for status; pending intent blocks unsafe item/approval changes; no automatic rearm |
| Reconciliation approval: activation → creation/`put`/`configure_sources` | Exact reconciliation t/b decisions, scope, destination and deadline | Approval and retained identity projection commit together after explicit reviewed reads | Pending/archived/conflicting identities protected; source changes cannot overwrite unresolved operation lineage | Existing owner/session/preview/expiry checks plus row revision and source/configuration binding |
| Reconciliation consumption/invalidation/recovery: pending branches → coordinator | Attempt flag, pending removal, new/recovered mapping | Reconciliation consumption persists before delivery; durable sync intent then fences shopping call; completion consumes mapping/decision atomically | Original single-attempt rules retained; adding terminal invalidation is allowed, replacing pending item state is blocked. Exact equality recovery only; no retry of unequal result | Exact reviewed values, deadline, current owner/access/eligibility, row/generation and operation CAS |
| Authenticated conflict/recovery review: `recovery_action` → existing engine/coordinator or `Vault.renew_reconciliation` | One reviewed mapped conflict; exact original non-destructive outcome; or unused approval renewal | Existing connection→owner locks, encrypted mapping-review tokens, repeat remote/session reads. Existing `deliver` fences writes; exact recovery completes the original slot. Renewal and original approval history commit together | No removal, redelivery, archive reset or claim release. Renewal rejects any consumed decision or journaled identity; permanent bounded history refuses capacity instead of pruning | Owner/session, Origin/CSRF, connection/item token, five-minute expiry, exact revision/evidence/membership/configuration, live ownership graph and journal CAS |
| Archival: `mapping_action(confirm)` → `resolve_mapping` → `_save(resolving=key)` | One retained mapping and protected UUID | Fresh read-only evidence/session checks, then archive + retained tombstone in one transaction; no shopping mutation | Original UUID stays protected; unresolved operations stay fenced | Expected row revision, generation, local fingerprint and exact fresh evidence; archive owner/UUID binding retained after disconnect |
| Item reactivation: worker or reviewed archive action → coordinator | Same source, owner and destination with a fresh Bring! UUID | One journaled ADD after independent reads. Read-back and activation commit together | Original UUID and exact predecessor history stay protected. Pending and uncertain operations stay fenced | Exact source evidence, previous and candidate UUIDs, catalog names, current revision and ownership |
| Display-label refresh: `refresh_names` → `save_connection` | Labels/expanded source names only | Read-only name/access checks then metadata CAS; no shopping mutation | Claims and pending intents stay intact; labels do not grant authority or alter configuration | Row CAS; configuration hash excludes labels/status/source names |
| Disconnect: `disconnect` / `disconnect_action(confirm)` → `delete_connection` / `retire_connection` | Connection document/credentials removed; historical items/archives persist | Confirmation/session/fingerprint checks, then retain tombstones + retire eligible destination + delete row atomically; no remote shopping deletion | Ordinary deletion rejects unresolved intents; explicitly reviewed retirement preserves every intent plus item/destination fences. Item/archive protection and C2a holds remain. A successor cannot take them | Owner/ID/expected row revision, one-use session confirmation/deadline; retirement additionally binds exact intents/configuration and requires retained-history acknowledgement; validated graph before/after lifecycle mutation |
| Legacy adapters: `put`, `delete`, `get` | Same creation/update/deletion identities; `get` read-only | Mutable adapters participate in projection/pending checks in their existing wrappers; no network calls | No alternate ownership bypass; multiple/expanded restrictions retained; same historical protection as modern writers | Validated owner/document, stored row revision under transaction; immutable configuration and pending guards |
| Startup: `_initialize` | Fresh or existing storage 5 | Offline `BEGIN IMMEDIATE` with schema and authority checks | Older beta data volumes are rejected before starting the worker | Exact schema, row identity and bidirectional ownership graph |

`Vault._save` is the shared internal CAS writer for coordinator saves, ordinary
saves, archival and legacy updates. It requires the managed outer transaction.
Changes to links/approvals validate/project protection before commit; plain
metadata updates leave durable ownership untouched. Source changes and disconnect
have dedicated guarded transactions. Missing/corrupt assignments or journal graph
fail closed rather than silently recreating authoritative history.

C1 readers, setup drafts and language preferences are not connection writers.
`bridge.BringClient.add` and `sync.tandoor_write` are raw transport helpers, not
authorization interfaces; the former has no production caller, and the latter is
called only from guarded `deliver`. Do not introduce another caller that bypasses
the coordinator. Synthetic SQL restoration/fault fixtures are not application paths.

## Locks and competing handles

Application order remains **connection lock → owner lock → SQLite**. The sequential
worker never fans out. Owner-only readers never wait for a connection lock. A
managed SQLite wrapper uses `BEGIN IMMEDIATE`, FULL-synchronous WAL and
`BaseException` rollback; nested public wrappers and manual-BEGIN helper bypasses
reject. The coordinator mutates caller revision only after commit.

Different handles serialize attempt acquisition and CAS-check the same durable
slot. An unresolved intent blocks source changes and ordinary deletion, including
from another handle. Reviewed retirement retains that slot and all fences atomically. A competing worker may inspect/strengthen uncertainty, but cannot create
another intent or redeliver the original attempt. Metadata races can make final
row CAS stale; verified remote effects then remain durable unresolved work for
read-only recovery, never an overwritten baseline or a new delivery.

Independent connection activation uses owner-only creation locks and target connection → owner
locks for selected operations. Creation never waits for a connection after taking
an owner lock; workers re-read after waiting. The sealed catalog binds other
owners' safety state without taking their connection locks. Future lock
sets must use canonical UUID order, then numeric owner order, then SQLite. See
[route/draft/lock details](CONNECTION_STORAGE.md#b2-management-foundation).

## Verification and remaining limits

Production-worker tests use real SQLite and synthetic services to exercise repeated
operations per destination, status propagation, source/unassigned membership,
shared-user overlap, equal names/distinct IDs, archive/disconnect lineage, local
adoption, disabled legacy deletion, retained deletion uncertainty and response loss. Subprocess tests exit at acquisition,
attempt, delivery, verification and completion/commit boundaries; recovery proves
no blind retry. Startup tests cover rejection of older beta volumes and exact encrypted state on restart.
Browser tests cover both languages, desktop/mobile layouts, safe uncertainty/
ownership explanations and existing Origin/CSRF/session protections.

There is no upstream CAS, distributed lease or exactly-once remote guarantee.
Uncertain deletion is not resolved by absence/404. An unchanged before-state after
an attempted write stays quarantined and blocks automatic retry/source edits. Other
independently verified items continue. Owner-reviewed retirement retains all intent
ciphertext and item/destination tombstones; no successor may acquire them.
`test_quarantine.py` and `test_quarantine_ui.py` cover partial progress, restart,
Independent approval consumption, before-delivery failure, inspection timeout,
atomic retirement/rollback/process exit, stale reviews and HTTP authorization.
Chromium additionally checks durable partial status and real retirement forms in
both languages and mobile layouts.
Ownership transfers use the reviewed connection lifecycle. Uncertain writes can
only be verified by reads. The worker runs sequentially and reverse deletion
is disabled. Forward removal is default-off and requires [explicit risk consent](USER_GUIDE.md#optional-automatic-tandoor--bring-removal). Old C2a holds can require independent review; they are never cleared
or treated as production grants. Full-volume offline backup and matching image/data
rollback are part of the documented private beta.7 clean installation.


B2 adds only a local activation writer and a positive-membership check to the existing
coordinator. `read_activation` never persists or delivers. `reserve_activation`
requires the managed outer transaction and checks the sealed authorization-relevant
catalog, configuration and request deadline. It checks retained and legacy holds
and acquires reusable assignments before connection insertion/configuration.
`mark_reviewed_owner` changes only capability metadata and
row revisions after successful checks. `_check_scope` rechecks membership against
current selections before attempted delivery and verified/adoption completion. All
shopping mutations still use the same C2 delivery helper and single-delivery transport.

## Diagnostic observations

Vault state saves derive bounded encrypted candidate/status observations. The
coordinator includes removal attempt/uncertainty/verification observations in the
same transactions as their existing journal transitions; verified means local
mapping and journal completion committed, not merely an HTTP response. After-commit
operator output contains only UTC and allowlisted codes. No diagnostic exception
can bypass a delivery fence, complete an unverified intent or authorize retry.
`activity` is known bookkeeping excluded from review fingerprints, with row CAS and
all configuration/baseline/pending-intent checks retained. Diagnostics never prune
protected journal/ownership/archival state and are not an audit substitute.

## Successor writer

`replacement_action` → `replacement.replace` takes the predecessor connection lock
then owner lock; network reads remain outside SQLite. A session-bound one-use review
binds the predecessor's authorization and synchronization state and both exact
destination snapshots. Fresh sealed B2
activation checks complete source scope and competing owners. One immediate
transaction checks the original catalog/row revision, rejects unresolved/C2a work,
records exact completed slots in retained predecessor holders, inserts the successor,
reserves its eligible source/destination assignments and permanently pauses the old
worker. It validates the complete encrypted graph before commit. Cancel/failed
commit changes no persistent state; restart cannot replay a draft. A committed
handoff never automatically reverses after a lost response or successor disconnect.

Original mappings/archives/approval history and destinations remain retained. Only
eligible same-owner source holds can follow explicit lineage; archived IDs remain
excluded. No remote writes, cleanup, generic transfer/release or retry grant occurs.
The ordinary coordinator/engine still authorizes and verifies every later operation.
Tests include real worker delivery/recovery, two owners/shared membership, failed
COMMIT and process exits before/after COMMIT. See CONNECTION_STORAGE.md for the
strict-envelope rollback boundary and unsupported cases.
