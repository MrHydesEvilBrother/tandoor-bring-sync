# Versioning, source releases, GHCR images and updates

**English** · [Deutsch](RELEASING.de.md)

Operator reference for GitHub source releases. See [GHCR](GHCR.md) for container images.

`selfservice/VERSION` is the authoritative application version. Python metadata,
`python -m selfservice.version`, and the footer read this packaged file. Runtime
Git access and environment version overrides are unnecessary. Docker's OCI
version label is a release-please-managed copy, checked against the source by
`tests/test_version.py`. The manifest tracks release automation state, not proof
that a release has been published. Never edit the footer independently.

Check [GitHub Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases)
for published source versions and prerelease status. The current policy produces
beta releases for real-world testing.

## Reviewed release PRs and automatic publication

The action remains pinned to release-please-action v4.4.1 commit
`5c625bfb5d1ff62eadeeb3772007f7f66fdcf071`, bundling release-please **17.3.0**.
CI regression tests use that same library. Keep the explicit prerelease versioning
strategy, `prerelease: true`, `prerelease-type: beta`, pre-major behavior and
unprefixed `v` tags. Fix, feature and breaking beta commits keep progressing along
the 0.2.0 beta line. Stable promotion needs a separate
reviewed policy change.

1. Merge ordinary development PRs through review and required CI, using
   Conventional Commit squash subjects. **Prepare reviewed releases** runs on
   main and prepares or updates a release PR; unmerged release PRs do not publish.
2. The workflow automatically requests exact-head CI for the open Release Please
   PR as described below. Review its release notes and version changes; wait for
   the required native **validate** check on its current head and any required
   merge-commit checks. If main advances, let Release Please update the PR and
   validate the new head. Never bypass protection or stale-review requirements.
3. Merge the reviewed release PR normally. **This merge authorizes publication.**
   The subsequent main workflow uses Release Please's normal behavior to create
   its beta prerelease and matching tag. No variable toggle or manual publication
   dispatch is required. `RELEASE_PUBLISH_ENABLED` is no longer read; an old
   repository variable can be removed without affecting this workflow.
4. Check the release/tag and workflow result. Release Please tracks publication
   labels and retries idempotently. Keep its labels intact; never move published
   tags or manually duplicate releases. Manual dispatch of the release workflow
   on main remains available for recovery and has the same publication behavior.

VERSION, OCI label, manifest and changelog are updated together in release PRs.

If the merged changes do not produce release notes on their own, prepare a
regular pull request with the release notes in its Conventional Commit subjects
and a `Release-As: <version>` footer. Keep the footer in the squash commit so
Release Please can prepare the versioned release PR after the reviewed merge.

<a name="current-open-release-pr"></a>

Check [open pull requests](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/pulls)
for the Release Please PR and validate its current head.

## Manually authorized image publication

The manually dispatched [GHCR procedure](GHCR.md) is authoritative for private
tests, private release images, separately approved public release images, and
recovery. Source release automation grants no image publication permission.

## First release in the clean repository

The reviewed import starts with VERSION and the OCI label at `0.2.0-beta.1`.
The manifest uses `0.0.0` to indicate that the repository has no release.
Use this message for the first commit on `main`.

```text
fix: align release metadata for the clean repository

Release-As: 0.2.0-beta.1
```

The footer selects the version for this import. The generated Release Please
PR updates the manifest and changelog. The next eligible change after the
reviewed release advances to `beta.2` with the same configuration.
Verify `tests/release_check.cjs`, the exact PR head and all version files
before the merge. [Private package commissioning](GHCR.md#commission-the-package-privately)
is a separate authorization.

## Required CI for GITHUB_TOKEN release PRs (no extra token)

GitHub suppresses ordinary follow-on PR events from `GITHUB_TOKEN`, but explicitly
supports `workflow_dispatch`. After the release action succeeds, a separate
**validate-release-pr** job uses `actions: write`, `contents: read` and
`pull-requests: read` to dispatch the existing **Validate development foundation**
workflow on the release branch, with its PR number and expected full head SHA.
The release job itself has only its existing contents/pull-request write scopes.

The dispatcher checks out only the immutable triggering main commit without
persisted credentials. It executes no release-branch code. It discovers exactly
one open `github-actions[bot]` PR with the expected branch, same head/base repository,
main base and `autorelease: pending` label. The CI workflow and guard file must
match reviewed main; policy edits on the release branch are rejected. It rechecks
main and PR head immediately before dispatch. Unknown identities, forks, changed
heads and stale main runs fail safely. Dispatch failures remain visible in Actions.

Existing active or successful workflow_dispatch runs for that branch/SHA are
reused; failed or cancelled runs can be retried. PR-event checks may target a
test merge commit and cannot replace this exact-head dispatch. Release workflow concurrency serializes automatic
dispatchers. No PAT, external service, check/status reporter, auto-merge or
`pull_request_target` is involved. CI retains its read-only **validate** job,
checkout of the dispatch event SHA, and identity/head guards before and after
all tests. No repository secrets are passed to PR test code. Keep release-branch
edits within the reviewed Release Please workflow; repository collaborators who
can change workflows remain trusted actors, not a supported source of untrusted
workflow definitions. External contributor code reaches this branch only through
reviewed main merges.

### Manual exact-head fallback

Use this when automatic dispatch fails or when explicitly retrying validation.
First ensure the release branch includes the current main CI policy. An operator
with repository write access can run the following locally with ordinary GitHub
CLI authentication (no additional credential is added to Actions):

```sh
repo=MrHydesEvilBrother/tandoor-bring-sync
release_pr=REPLACE_WITH_RELEASE_PR_NUMBER
release_branch=$(gh pr view "$release_pr" --repo "$repo" --json headRefName --jq .headRefName)
release_sha=$(gh pr view "$release_pr" --repo "$repo" --json headRefOid --jq .headRefOid)
gh workflow run ci.yaml --repo "$repo" --ref "$release_branch" \
  -f release_pr="$release_pr" -f expected_sha="$release_sha"
gh run list --repo "$repo" --workflow ci.yaml --branch "$release_branch" --event workflow_dispatch
# Use the run ID from this list, and verify headSha equals release_sha:
gh run view RUN_ID --repo "$repo" --json event,headBranch,headSha,status,conclusion
# Confirm the current PR head is still release_sha and its required checks pass:
gh pr view "$release_pr" --repo "$repo" --json headRefOid,statusCheckRollup
```

The Actions UI is also supported: select **Validate development foundation → Run
workflow**, choose the release PR branch, and enter its PR number and full current
40-character head SHA. **Do not run on main with a custom checkout input.**
GitHub associates native checks with the dispatch event's `GITHUB_SHA`; changing
checkout alone would validate different code while reporting on the wrong commit.
Here dispatch resolves the branch head to `GITHUB_SHA`, checkout uses that exact
immutable SHA without persisted credentials, and guards before and after tests
verify expected SHA, open PR, same repository, main base, release branch, pending
label and live PR head. Any intervening update fails the final guard; even an
update after completion has a new SHA without these successful checks and needs
a fresh dispatch and review.

The unchanged native job/check name is **validate**, produced by GitHub Actions
on the exact release head. Full Python/B2/C2, release regression, Compose, Docker
and Chromium validation runs in this same job. Preserve the existing required
check and its GitHub Actions source. Do not add an always-success reporter, new
required-check name or privileged workflow. Strict up-to-date requirements stay
in force: if main advances, update the release PR and dispatch its new SHA. If
GitHub also has a check on the test merge commit, its required checks must pass
too; never bypass that protection. No operator should approve/merge a different
head from the one validated.

Repository settings: allow Actions and Actions-created PRs; retain branch
protection/rulesets, required `validate` check/source and independent reviews
(prefer stale-review dismissal after new commits). Operators who dispatch need
write access. Do not add a PAT or relax protected-branch rules. Only the source release job has contents:write/pull-requests:write; the separately
gated image publisher alone has packages:write; its separate trusted-main
dispatch job has actions:write. Its GITHUB_TOKEN-created
tags/releases do not automatically trigger publishing workflows.

Event behavior references: [GITHUB_TOKEN event suppression and explicit dispatch](https://docs.github.com/en/actions/how-tos/writing-workflows/choosing-when-your-workflow-runs/triggering-a-workflow#triggering-a-workflow-from-a-workflow),
[workflow_dispatch ref/SHA semantics](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch),
[required checks on head and test merge commits](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches#require-status-checks-before-merging).

## Existing Portainer private Git stack

Older Git-based Portainer stacks should migrate to the standalone
`compose-traefik.yaml` with a published, approved image. The former
Portainer base and overlays are no longer maintained. Keep the old reviewed
Git revision and image until migration and rollback have been verified.
Follow [migration, backup and rollback](MAINTENANCE.md#move-an-existing-installation-to-the-prebuilt-image).
Do not create a second stack or remove its volume.

## Storage compatibility notes

Record in the release notes that formats predating the private beta.7 require an empty volume and format 5 requires offline adoption into format 6. Compatible updates within the same storage format retain the volume after backup. [Maintenance](MAINTENANCE.md) · [Distribution and license review](GHCR.md#distributionlicense-boundary).
