# Compatibility and verification boundaries

**English** · [Deutsch](COMPATIBILITY.de.md)

This document records operator reports, implemented adapters and offline tests.

| Component | Confirmed/reference version information | Evidence and limits |
| --- | --- | --- |
| Tandoor Bring Sync | [Packaged version](../selfservice/VERSION) | See the [user guide](USER_GUIDE.md) for supported workflows and their limits. |
| Tandoor Recipes | Earlier operator reference **2.7.2** and [live test with **2.7.8**](#operator-validation) | The operator reports successful session validation, setup, Bring! authentication, shopping-list discovery, initial Tandoor → Bring! additions and bidirectional completion/reopening of linked items on disposable lists. The deployment was not independently inspected. |
| Tandoor REST API | Unversioned `/api/` routes in Tandoor 2.7.2 | [2.7.2 router](https://github.com/TandoorRecipes/recipes/blob/2.7.2/cookbook/urls.py) registers the endpoints below. Its OpenAPI view uses `TANDOOR_VERSION`, but [the checked-in version-info file](https://github.com/TandoorRecipes/recipes/blob/2.7.2/cookbook/version_info.py) is a build placeholder. No separate live API-version value has been verified here. |
| Unofficial Bring! Python client | **`bring-api==1.1.2`** | Exactly pinned in requirements; [upstream 1.1.2 README](https://github.com/miaucl/bring-api/blob/1.1.2/README.md) and wheel metadata. |
| Bring! service API | Unofficial; no independently confirmed public stable version | Do not interpret the Python package version as a service API version. Authentication/endpoints/history behavior can change independently. |

## Implemented Tandoor calls

| Endpoint | Use |
| --- | --- |
| `GET /api/user-preference/` | Validate existing browser session; verify API-token owner. Requires an unambiguous numeric user ID. |
| `GET /api/shopping-list/` | Discover readable source lists, paginate safely, revalidate preview/activation and retrieve labels. |
| `GET /api/shopping-list-entry/` | Fetch entries, validate pagination/identity and filter list membership and own-item scope. A potentially truncated 1000-entry response fails closed. |
| `GET /api/shopping-list-entry/{id}/` | Inspect tracked-entry visibility. HTTP 404 also covers access-filtered entries; neither summary absence nor 404 proves deletion. |
| `PATCH /api/shopping-list-entry/{id}/` | Update checked status during synchronization. |
| `DELETE /api/shopping-list-entry/{id}/` | Not used by synchronization; automatic Bring! → Tandoor deletion is disabled for all connections. |

These route registrations are verifiable against Tandoor 2.7.2 source. Their permissions, pagination and response shapes are implemented/tested against mocked services; that does not prove every behavior on every Tandoor release. Personal tokens must belong to the current user and provide shopping-list read/write permissions. Discovery/preview make no test write and therefore do not establish write permission. Tandoor 2-style `/settings/api` is the documented settings link; older/custom routing may need the UI's manual token-settings fallback.

## Bring! functionality and upstream provenance

The adapter uses login, list discovery, list snapshots and UUID-based `batch_update_list` operations (add, complete, remove). The [upstream 1.1.2 credits](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#credits) state that this fork diverged from the legacy implementation after 2024-02-11 to use the non-legacy API. Its [batch-update documentation](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#manipulating-lists-with-batch_update_list) describes the newer endpoint used by the Bring! app and UUID-addressed operations. This is evidence of **non-legacy functionality**, not a public stable service version or authorization from Bring! Labs AG.

List UUIDs identify shared destinations across accounts. Free-text Bring! edits cannot safely reconstruct structured Tandoor food/unit/amount values. Purchased-history truncation and uncertain writes require the existing conflict/recovery/deletion safeguards. Social-provider cards explain separate Bring! passwords; they are not OAuth login implementations.

## Operator validation

The operator reported a fresh two-file installation from a prebuilt image with
Tandoor 2.7.8, synchronization in both directions, Tandoor API token renewal and
healthy web and worker endpoints. A separate offline check adopted a copy of a
storage format 5 volume into format 6. Repeating adoption with the same instance
ID succeeded and a different ID was rejected. See [maintenance](MAINTENANCE.md)
for the supported backup, upgrade and rollback procedure.

The report covers one installation. Bring! credential renewal, multi-user
operation, live synchronization on the adopted volume and an operational rollback
were outside that check. The new release SHA and image digests require their own
validation.

## Other reported and automated checks

- **Earlier operator-reported integration checks:** Tandoor session, current setup flow, Bring! authentication, shopping-list discovery, initial Tandoor → Bring! additions and completion/reopening of linked items in both directions on disposable lists with the reference versions above. The operator report is the source for this claim; there was no independent production access.
- **Automated offline tests:** encrypted startup, restart and transaction rollback, ownership/collisions, independent state/worker errors, existing mock synchronization/conflict/deletion cases, setup revalidation and session/Origin/CSRF enforcement. Chromium submits actual HTML forms against the loopback fixture with mocked external APIs.
- **Local build/runtime checks:** pinned-dependency Docker build, Compose validation, non-root/read-only/capability restrictions and disposable-volume startup and persistence smoke checks. These validate the tested image/platform, not live service API compatibility.
- **Outside the reported scenarios:** no live coverage is recorded here for reconciliation approvals and overwrites, uncertain-response recovery, conflict handling, cross-list overlap, concurrent multi-connection behavior, all proxy/TLS variants or other upstream releases.

Record future operator tests with application revision, upstream versions, proxy configuration, scenario and observed result, without credentials or cookies. Do not promote a mocked regression into a live-integration claim.


Reconnection uses the pinned client's documented UUID-based `batch_update_list` ADD/COMPLETE operations with explicit itemId/spec fields; it never infers a structured Tandoor edit from Bring! text. Every approved overwrite is read back and checked. If an upstream operation cannot produce the reviewed name/spec/status, the connection pauses without accepting that baseline or automatically retrying. These behaviors are tested with mocks, including no-effect/uncertain responses; successful live reconciliation is unverified. Purchased-history absence is not evidence of deletion.


Stale reconciliation approvals persist an invalidation marker in the encrypted connection document. Previously paused approvals with the earlier reconciliation-required status are marked before any new network await. Returning to previously reviewed values never restores an approval automatically. The authenticated unused-approval review can replace an expired/invalidated approval only after fresh evidence and new explicit confirmation, preserving the original in encrypted ownership history. Every remaining decision must be unattempted, with no journaled operation on those identities. A durably consumed attempt can only recover through exact visible post-state equality, without another write. Offline regressions cover source/destination changes, missing snapshots, expiry, partial progress, restart, retained history, revision validation and the user-confirmed resolution paths. This automated evidence does **not** establish successful live conflict resolution or reconciliation; upstream APIs provide no remote compare-and-swap.

## Deletion evidence boundary

Inspected upstream Tandoor **2.7.2**, immutable commit
[`d0a587832523a3e561932ce649c018b535fd43b5`](https://github.com/TandoorRecipes/recipes/blob/d0a587832523a3e561932ce649c018b535fd43b5/cookbook/views/api.py#L2338).
`ShoppingListEntryViewSet.get_queryset` applies space and creator/household filters
before `if not self.detail`; recipe and meal-plan visibility filters also apply
to detail requests. The recent-completion filter and the 1,000-entry cap apply
to the collection. DRF's detail lookup uses that filtered queryset: an entry
excluded by these filters can return 404 without having been deleted. Valid token
identity and readable selected lists do not establish continued entry/recipe access.

The shopping-entry API in 2.7.2 and in the inspected upstream development revision
offers a paginated collection and single-entry reads. The `updated_after` filter
narrows the visibility-limited collection. The `bulk` action uses POST for writes.
Neither supplies a batch detail read, deletion tombstones or visibility events.
The bridge continues polling the full collection and bounds routine detail checks
to the first 24 hours after the first detail check for a mapped entry omitted
from a complete collection read. Previously stored retry records use their last
recorded 404 time as the start of that window.
Entry-level permission changes that appear only as detail 404s and produce no
collection or connection signal cannot be detected while routine checks are inactive.
[Upstream shopping-entry API implementation](https://github.com/TandoorRecipes/recipes/blob/22b5841a7828f56c75b32567c45f50bd6c46acbc/cookbook/views/api.py#L2320-L2423)

Automatic verification of a pending write uses the same stored retry window
even when the write left no mapping. A missing entry or an expired window
leaves the operation in quarantine. Collection reappearance allows a fresh
comparison with the recorded post-write state. Explicit recovery and ownership
reviews use fresh reads when needed. A missing-entry detail check for automatic
removal bypasses the window only after current removal and ownership checks.
Other guarded writes still require positive source evidence and fresh verification.

The current read contract supplies no affirmative deletion receipt/tombstone.
Two complete successful snapshots and detail 404s, even 600 seconds apart, cannot
distinguish persistent access filtering from deletion. Default-off behavior and
the underlying guards have automated regression coverage.

The optional per-connection best-effort mode now explicitly accepts that ambiguity
with one-time informed consent. It does not improve upstream deletion certainty.
Only an unchanged open mapped Bring! item is eligible after a durable candidate,
600+ seconds and independent fresh checks through the existing ownership/journal
protocol. Observable failures, scope changes, completed/modified/absent counterparts
and conflicts remain non-destructive. Modern reverse deletion is still disabled.
All new connections use modern source selection with removal off by default.
Legacy automatic deletion in both directions is retired; legacy data and
non-destructive synchronization remain supported, with in-place source-editor upgrades.

Tests simulate waiting/restart, reappearance, hidden history, failed reads,
permissions, scope/owner exits, multiple connections/users, fresh-read races and
uncertain removal without retries. They use actual SQLite/coordinator with mocked
services. Start with disposable lists before relying on this optional mode. See the disposable-list procedures in the
[English](USER_GUIDE.md#optional-automatic-tandoor--bring-removal) and
[German](USER_GUIDE.de.md#optionales-automatisches-entfernen-tandoor--bring) user guides.

<a name="deutsch"></a>
<a name="unterstützte-nutzung-und-testgrenzen"></a>

[Unterstützte Nutzung und Testgrenzen](COMPATIBILITY.de.md)

## Item reactivation

The pinned Bring! 1.1.2 SDK carries a caller-supplied UUID in its ADD payload
and reports item UUIDs in the purchase and recently buckets. An offline loopback
test checks payload, locale translation and read-back with the real SDK.
Bring! ADD can update an existing UUID. The bridge uses a fresh UUID and checks
both visible buckets for prior UUIDs and same-name items before an attempt.
It reads back the exact visible result before accepting the new mapping.
Live UUID isolation and hidden purchase-history behavior require a disposable-list
check. [Pinned SDK contract](https://github.com/miaucl/bring-api/blob/1.1.2/README.md#manipulating-lists-with-batch_update_list)

Tandoor 2.7.x provides item values but no edit actor or event history to the
bridge. An edit first seen with the disappearance of the Bring! item seeds
the baseline. A check-and-reopen between polls may be invisible. The APIs
offer no conditional create or cross-service compare-and-swap. An ambiguous
attempt stays quarantined and allows read-only verification.
