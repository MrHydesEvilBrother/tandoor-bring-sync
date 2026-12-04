# Changelog

## [0.2.0-beta.3](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/compare/v0.2.0-beta.2...v0.2.0-beta.3) (2026-12-04)


### Bug Fixes

* add English and German installation Quick Starts for Docker Compose and Portainer ([998b714](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/commit/998b714dc3f66e7510d5309976d328c4a33de8f6))
* explain shared-list conflicts and suggest a separate household list ([998b714](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/commit/998b714dc3f66e7510d5309976d328c4a33de8f6))
* explain Tandoor household item visibility in the user guides and source-selection hints ([998b714](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/commit/998b714dc3f66e7510d5309976d328c4a33de8f6))
* use checksum-verified Crane for GHCR publication and verify OCI digests after tag updates ([998b714](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/commit/998b714dc3f66e7510d5309976d328c4a33de8f6))

## [0.2.0-beta.2](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/compare/v0.2.0-beta.1...v0.2.0-beta.2) (2026-12-03)


### Bug Fixes

* improve beta installation and German localization ([#6](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/issues/6)) ([4aaf529](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/commit/4aaf5299df3a4145ad17d60ca7fc7f61ea848c58))

## 0.2.0-beta.1 (2026-12-02)


### Bug Fixes

* align release metadata for the clean repository ([bcb24c0](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/commit/bcb24c0825272651a9786143fc1b5b28d925b223))

## Changelog

Release entries for this repository are generated from reviewed release pull requests.

## Upgrade notes for the initial beta

- Use a dedicated data volume per Tandoor installation. A fresh installation uses storage format 6.
- Adopt an existing format 5 volume offline after verifying a complete backup. Older incompatible formats need a fresh volume. Follow the [maintenance guide](docs/MAINTENANCE.md) for upgrades and rollback.
- Tandoor and the bridge require the same HTTPS origin. The reverse proxy must route and strip the bridge prefix. Keep a single bridge replica.
- Deletion propagation is opt-in and uses limited evidence. See the [user guide](docs/USER_GUIDE.md) and [compatibility boundaries](docs/COMPATIBILITY.md).
- GitHub source releases and GHCR images have separate publication steps. Use an available fixed image tag for a controlled upgrade.
