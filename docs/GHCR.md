# GHCR images and publication

**English** · [Deutsch](GHCR.de.md)

Image: **`ghcr.io/mrhydesevilbrother/tandoor-bring-sync`**. A GitHub source
release and a published image are separate artifacts.

## Tags and availability

| Tag | Meaning |
| --- | --- |
| `latest` | The newest explicitly approved and verified public image, including beta releases. |
| `v<version>` | Immutable release tag, such as the published `v0.2.0-beta.1`. A repeat requires the same OCI digest. |
| `dev-<full main SHA>` | Private testing only. Keep these tags out of any package intended for public visibility. |

Set `IMAGE_TAG` in `.env` or the Portainer stack variables. Use `latest` once
it is available, or choose a fixed version for controlled upgrades and rollback.
To update a running container, pull the image and redeploy after backing up
the data volume. Public images can be pulled anonymously.
[Installation](INSTALL.md) · [Backup and rollback](MAINTENANCE.md)

## Commission the package privately

For beta.1 use the [verified distribution archive](CONTAINER_DISTRIBUTION.md).
The first version tag must point to its notice-bearing index.

This is a one-time, separately approved maintainer procedure. Start from the
reviewed first Release Please tag and exact successful main CI. On native
amd64 and arm64 runners build from that SHA with the OCI source, revision and
version labels intact. Follow the build, content check, smoke and scan steps
in [image-build.yaml](../.github/workflows/image-build.yaml). Build both
platforms in an isolated context, run the container and two-file Compose
tests, and record the manifest digests, scan results and provenance. Retain
the checked OCI archives privately and combine them with
[`scripts/image_bundle.py`](../scripts/image_bundle.py). Check the combined
index against the tested native manifests.

Require an independently verified free package namespace and approved private
registry access before the owner copies the exact, tested OCI index to the new
private package. Use the exact version tag and digest-preserving multi-platform
transport. Keep all previous packages, versions and related evidence private.
The initial target package must contain only approved contents. Verify its
private visibility, version, platform digests and repository link immediately.

## Target identity and permissions

Verify the target repository and package with an owner-authorized metadata reader.
Confirm their IDs, canonical owner and name, container type, creation times,
current visibility and the package link to the target repository. Set these
values outside the source tree:

| Setting | Scope |
| --- | --- |
| `GHCR_TARGET_REPOSITORY_ID`, `GHCR_TARGET_PACKAGE_ID` | Repository Actions variables containing the verified numeric IDs. |
| `GHCR_APPROVED_IDENTITY` | Secret on each protected publication environment that has been approved for use. Its value is the two verified decimal IDs in `repository-id:package-id` order. |
| `GHCR_METADATA_READ_TOKEN` | Optional protected environment secret for a narrowly scoped read credential when the workflow token omits the complete repository association. Used only for metadata, never registry login. |
| `GHCR_PRIVATE_TEST_ENABLED`, `GHCR_RELEASE_ENABLED`, `GHCR_PUBLIC_RELEASE_ENABLED` | Repository Actions variables. Set only the specifically approved gate to `true`. Public release needs the release and public gates. |

Protect `ghcr-private-publication` and `ghcr-public-publication` with the
reviewed main ref, required reviewers and admin bypass disabled. If the account
cannot enforce approval for the private environment, keep automated private
publication disabled. Grant package access only to authorized identities and the
new approved Actions repository. Verify settings independently before dispatch.

The workflow binds the dispatch, repository, existing package and explicit
confirmation to the configured IDs and visibility. Repository and package
creation times exclude objects that predate the clean repository. The read-only
preflight can build when a scoped token omits the package link. The protected
publisher requires the complete repository ID and full name from the Packages
API before registry login and verifies them again after publishing. If the
authorized reader cannot retrieve both fields, publication remains blocked.

## Authorize an image run

Dispatch [images.yaml](../.github/workflows/images.yaml) from current `main`.
Confirm the full source SHA and verified package ID for every run. For a release,
specify the exact existing tag from a merged, reviewed Release Please PR and
supply `publish-private-release` or `publish-public-release` as appropriate.
Both repository and package must already have the explicitly approved visibility.
A private test requires `publish-private-test` and produces an exact SHA tag.
The protected publisher verifies the immutable version tag first. For a public
release, it then creates or advances `latest` to that exact OCI digest if it is
the newest version. Beta and stable releases share the same version ordering.
A stable release sorts above betas with the same version number. Only a
protected, explicitly approved public release run can update `latest`.

The workflow does not change visibility. Before an independently approved public
visibility change, enumerate all package versions, including untagged manifests,
and check that no historical or private test contents would become accessible.
After the visibility change, verify anonymous manifest and image pulls with
an empty registry credential store. GitHub does not allow a public package to
return to private visibility.

## Roll out the public `latest` tag

1. Keep the published `v0.2.0-beta.1` in `.env.example` while `latest` is absent.
2. After the publication workflow is reviewed and merged, run it on current
   `main` with `mode=release`, `visibility=public`, `authorization=publish-public-release`,
   the verified package ID, and the exact source SHA and Git tag of the approved
   release. To initialize from beta.1, cross-check its SHA, public version digest
   and matching release assets against the [beta.1 digest record](container-beta.1-digests.json).
   The workflow reuses the audited bundle and keeps the existing version tag
   intact. Alternatively, initialize `latest` during beta.2 publication after
   its tested image and corresponding sources are ready. Complete the protected
   environment approval in either case.
3. From an unauthenticated registry client, verify that `latest` and the selected
   version tag resolve to the same verified multi-platform digest. Test a fresh
   public pull. Then change `.env.example` to `IMAGE_TAG=latest`.

## Distribution/license boundary

Use the [container source and notices guide](CONTAINER_DISTRIBUTION.md) to
generate the matching source assets and convey the required notices.

Review the exact amd64 and arm64 digests, image contents, vulnerability scan
results and dependency and native component inventories before distribution.
Retain the application license and [third-party notices](../THIRD_PARTY_NOTICES.md);
verify corresponding-source obligations for the exact shipped components. The
unofficial Bring! integration remains subject to the service terms. See the
[compatibility report](COMPATIBILITY.md) for test boundaries.
