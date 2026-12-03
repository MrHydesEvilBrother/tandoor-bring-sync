# Container source and notices

[Deutsch](CONTAINER_DISTRIBUTION.de.md)

The application is MIT-licensed. Debian, CPython and wheel components retain
their own terms, including in OCI layers hidden by later deletions. The beta.1
source bundle applies to both audited manifests listed in
[the release lock](container-sources-beta.1.json). Its source SHA and original
manifest digests are unchanged by this documentation.

## Download and verify

For the public [beta.1 release](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases/tag/v0.2.0-beta.1), put the `*-container-sources-*.tar` files and the
matching `*-container-sources.SHA256SUMS` in the same GitHub Release as the
binary download instructions. Link that release beside the digest on the
package page. Download every part without registry credentials or additional
payment. The project supplying the binaries must maintain access to the matching
source for as long as it offers those binaries. Each part is a standalone tar
archive. Extract all parts into the same empty directory.

```sh
sha256sum -c tandoor-bring-sync-0.2.0-beta.1-container-sources.SHA256SUMS
mkdir container-sources
for part in tandoor-bring-sync-0.2.0-beta.1-container-sources-*.tar; do
  tar -xf "$part" -C container-sources
done
(cd container-sources && sha256sum -c SHA256SUMS)
```

`SOURCE-MANIFEST.json` maps both images and their layers to original sources and
SHA-256 checksums. Debian `.dsc` files, upstream archives, packaging patches and
build rules are together under `sources/debian/`. CPython, the pinned Docker
Official Image recipe, native sources and build references are under
`sources/native/`. The application source and Dockerfile are in
`sources/application.tar`. Python sdists include the packages shipped only in
lower layers. Rust source archives are checked against the exact Cargo
lockfiles. The two Rust standard-library source archives match the compiler
revisions embedded in the native wheels. The extracted license and copyright texts are under `notices/`.

GPL and LGPL source is provided for the shipped package versions. The notice
and build material preserves the ability to replace or rebuild LGPL components,
including static build inputs. MPL source is available for the covered orjson,
certifi and Debian CA-certificate files. Redistribution of the source and OCI
bytes retains component-specific license terms.

## Generate for beta.1

Requirements are Git, Python 3.11 or newer, curl, a few GB of free disk, and
HTTPS access to Debian Snapshot, PyPI, crates.io and the source hosts in the
release lock. Use the original private GitHub Actions ZIPs or their extracted
OCI `image.tar` files. Access to the Actions run requires GitHub authorization.

```sh
mkdir -p inputs
gh run download 46919101598 -R MrHydesEvilBrother/tandoor-bring-sync \
  -n image-amd64 -n image-arm64 -D inputs
git archive --format=tar f6445d7c0d4d5ab930f7426f0680c2a86571118d > inputs/application.tar
python3 scripts/container_sources.py \
  --amd64 inputs/image-amd64/image.tar --arm64 inputs/image-arm64/image.tar \
  --app-source inputs/application.tar --release-lock docs/container-sources-beta.1.json \
  --cache .container-source-cache --output container-source-assets
(cd container-source-assets &&
  sha256sum -c tandoor-bring-sync-0.2.0-beta.1-container-sources.SHA256SUMS)
```

If the CLI identity lacks Actions access, download the two named artifacts in
the GitHub run UI and pass the ZIP paths directly. Keep each variant's original
manifest. For the existing beta.1 tag, release owners can upload the verified
parts, checksums and distribution instructions as assets after approval.
[GitHub limits](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases#storage-and-bandwidth-quotas) require each release asset to be less than 2 GiB. The generator caps
each part at 1.8 billion bytes.

## Prepare a later release

1. Retain the tested OCI archives per architecture, original source commit and
   combined manifest. Keep the release lock beside these instructions.
2. Copy the prior release lock and update the version, commit and manifests.
   The generator walks every referenced layer, verifies OCI digests, derives
   Debian source versions from each package database (including Built-Using
   fields), checks `.dsc` SHA-256 data and deduplicates common inputs. Review
   only changed Python bootstrap contents, native wheel binaries and SBOMs, and supplemental
   native pins before updating their lock entries. Run the same command with
   `--inventory-only` and an empty output directory to write the observed
   version and checksum fields for comparison. For a new base or native
   dependency, record any newly bundled source, license and supplier build
   inputs in the lock. A mismatch stops the build.
3. Run the same command with the new lock and verify checksums. Retain the
   generated parts with the matching binaries and record any license notice
   attachment in the release notes.

## Convey the notices with the image

The beta.1 image already contains the bridge license, the original wheel
notices and Debian notices. The separate notices set adds, among other items,
the upstream yyjson copyright and license that accompany its compiled code, the
static libffi notice, and notices for OpenSSL, Rust crates and pip vendor code.
The source archive alone cannot make these accompany an independent registry
pull. For a direct public GHCR pull, include this notice set and both language
documents in a single additional OCI layer. Review
[the notice-only Dockerfile](container-notices.Dockerfile). The original
beta.1 OCI archives can still be distributed as part of a download that
conveys the notices with them and offers the matching source next to that
download.

To prepare a notice-only candidate, use an immutable base reference for the
audited multiarch digest. From a directory containing the verified, extracted
`container-sources/`, create a build context containing only the notices and documents.

```sh
BASE_IMAGE=ghcr.io/mrhydesevilbrother/tandoor-bring-sync@sha256:7280d0a3f2259d46c7c6201e195c000563ef06cc030a489478eb947a7d395149
mkdir notice-context
cp -R container-sources/notices notice-context/
cp container-sources/CONTAINER_DISTRIBUTION*.md container-sources/container-notices.Dockerfile notice-context/
docker buildx build --platform linux/amd64,linux/arm64 \
  --build-arg "BASE_IMAGE=$BASE_IMAGE" --provenance=false --sbom=false \
  --file notice-context/container-notices.Dockerfile \
  --output type=oci,dest=beta.1-with-notices.oci.tar notice-context
```

The example requires pull access to the staged original digest. Inspect the resulting native manifests
and check that the only new filesystem content is under
`/usr/share/doc/tandoor-bring-sync-container/`. Record the original and new
digests together and publish the approved candidate under a new image
reference. Keep the original beta.1 tag and any previously published immutable
image references.
