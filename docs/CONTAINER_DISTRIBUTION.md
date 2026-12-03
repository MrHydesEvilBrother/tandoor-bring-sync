# Container source and notices

[Deutsch](CONTAINER_DISTRIBUTION.de.md)

The application is MIT-licensed. Other components retain their own licenses,
including files in lower OCI layers. The public Compose installation uses an
anonymous GHCR pull of the version tag. The served image must contain the
required copyright and license notices and point to the matching source.

## Beta.1 build-only artifacts

The [preparation workflow](../.github/workflows/container-distribution.yaml)
uses the two original native artifacts from
[run 46919101598](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/actions/runs/46919101598).
It checks the fixed revision and OCI manifests, builds the source assets, and
appends the same notices layer to the tested amd64 and arm64 manifests. It
runs on updates to the first-party review branch and can run manually from
the default branch once available there. It has read-only GitHub permissions
and uses no registry credentials, Docker or WSL.

- `release-oci` contains `image.tar` and `container-distribution.json`.
- `release-sources` contains the GitHub Release source assets and checksums.
- The receipt records the original and final index and native manifests, the
  appended layer, the final archive SHA-256 and the exact source asset hashes.
  [Beta.1 digest record](container-beta.1-digests.json)

Use the [PowerShell instructions](CONTAINER_DISTRIBUTION.de.md#artefakte-mit-powershell-herunterladen)
to download and verify both artifacts. The initial GHCR version tag
`v0.2.0-beta.1` is intended for this final notice-bearing image. Preserve the
Git tag and use the exact prepared archive for any separately approved
commissioning. The ordinary Compose files continue to use that version tag.

## Corresponding source distribution

Put every `*-container-sources-*.tar` part and its `*.SHA256SUMS` in the
matching GitHub Release. Include the receipt as an asset and link the release
beside the digest on the GHCR package page. Offer source without additional
payment or an account for as long as the project offers the corresponding
binaries. The image includes
`/usr/share/doc/tandoor-bring-sync-container/SOURCE-OFFER.txt` with the release
URL and asset checksums. Every source part is a standalone TAR. Verify the
outer SHA-256 values, extract all parts to the same directory, then check
`SHA256SUMS` inside it.

`SOURCE-MANIFEST.json` maps both tested images to the exact sources. Debian
`.dsc`s, archives, patches and build rules are under `sources/debian/`. CPython,
the base Docker recipe, native library sources and Rust standard-library
sources are under `sources/native/`. The bridge source and Dockerfile are in
`sources/application.tar`. Python sdists include components hidden by lower
layer deletions, and crate archives are checked against Cargo.lock. Notices
are under `notices/`. Preserve these license and source terms for the
GPL, LGPL, MPL and permissive components of the binary distribution.

## Later releases

The existing authorized release workflow uses the corresponding-source
preparation job after testing native images. For beta.1 it uses the original
audited artifacts. Later versions use their tested native artifacts from the
same run. The job emits source assets and the final OCI archive before the
protected publisher. For an already public target the workflow checks the
exact Release asset hashes before any registry login. For private
commissioning, verify the release assets before changing visibility.

Routine releases reuse the reviewed component pins. The generator automatically
reads every layer, checks Debian `.dsc` files and deduplicates common inputs.
A change in CPython, bootstrap wheels, wheel hashes or a native SBOM stops
preparation with the reason. Run the same preparation command with
`--inventory-only --tested-identity --revision <sha> --version <version>` on
the new native artifacts to compare observed inputs with the lock. Review only
the changed components, their corresponding sources and notices, and update
the reviewed pins. Debian source and Rust registry versions are resolved and
verified from the shipped metadata and lockfiles. The source generator caps
each asset at 1.8 billion bytes, below GitHub's 2 GiB limit.

For an offline beta.1 preparation, download both original native artifacts,
use Git to create an uncompressed archive of the audited source revision and
run `scripts/prepare_container_distribution.py` with the two TARs, app archive
and `docs/container-sources-beta.1.json`. Python 3.11 or newer, Git, curl and
HTTPS access to the named upstream sources are required. The exact Windows
command is in the German instructions.
