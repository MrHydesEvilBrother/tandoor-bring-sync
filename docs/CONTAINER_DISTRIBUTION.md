# Container sources and notices

**English** · [Deutsch](CONTAINER_DISTRIBUTION.de.md)

Use the version and digest of your image to find the matching [GitHub release](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases). If you pulled `latest`, read the release URL and expected asset checksums in the image at `/usr/share/doc/tandoor-bring-sync-container/SOURCE-OFFER.txt`. The release's `container-distribution.json` records the image digests and asset checksums.

1. Download all `*-container-sources-*.tar` parts and the release's `*-container-sources.SHA256SUMS`. These assets are public and free of charge.
2. In the download directory, verify the SHA-256 of every part. On Linux, run `sha256sum -c <release-checksum-file>` with the actual filename. On PowerShell, compare `Get-FileHash -Algorithm SHA256` for each archive with its listed hash.
3. Extract each TAR into the same empty directory. Verify the extracted files against the inner `SHA256SUMS`.

`SOURCE-MANIFEST.json` maps the amd64 and arm64 images to their sources. The archive includes the bridge and its Dockerfile in `sources/application.tar`, dependency and base component sources, and the original notices under `notices/`. Preserve applicable licenses, copyright notices and source obligations when redistributing. See the [third-party notices](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/blob/main/THIRD_PARTY_NOTICES.md) for wheel credits and license locations in the image.
