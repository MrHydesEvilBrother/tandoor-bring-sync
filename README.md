# Tandoor ↔ Bring! Sync

**English** · [Deutsch](README.de.md)

A self-hosted bridge that sends open shopping-list items from Tandoor Recipes to Bring! and synchronizes completion and reopening for linked items in both directions. Sign in with your Tandoor session, choose your lists and review a preview before starting synchronization.

New Bring! items and text edits stay in Bring!. Linked Tandoor items can optionally be removed from Bring!, with [limits](docs/USER_GUIDE.md#optional-removal). The bridge is beta software and uses an unofficial Bring! API that can change.

## Quick Start

1. Run Tandoor at the root of an HTTPS site. Download [`compose-traefik.yaml`](compose-traefik.yaml) for Traefik or [`docker-compose.yml`](docker-compose.yml) for nginx or Caddy. Save [`.env.example`](.env.example) alongside it as `.env`.
2. Set `TANDOOR_URL` to the public HTTPS origin without a path or trailing slash. Generate a UUIDv4 once for `TANDOOR_INSTANCE_ID` and keep it with your backups. On Linux, run `cat /proc/sys/kernel/random/uuid`. On PowerShell, run `[guid]::NewGuid().ToString()`. Use `IMAGE_TAG=latest` or [pin a release](docs/INSTALL.md#image-and-compatibility).
3. Serve `/bring-sync/` on the same origin. With [Traefik](docs/REVERSE_PROXY.md#traefik), set `TANDOOR_HOST` and `TRAEFIK_NETWORK` for your existing proxy. With [nginx](docs/REVERSE_PROXY.md#nginx-on-the-docker-host) or [Caddy](docs/REVERSE_PROXY.md#caddy-on-the-docker-host) on the host, use `127.0.0.1:8080`. Both route and strip the prefix as shown in the examples. [Proxy in Docker](docs/REVERSE_PROXY.md#nginx-or-caddy-in-docker)
4. With Compose, save the chosen file as `docker-compose.yml` and run `docker compose pull && docker compose up -d`. With Portainer Docker Standalone, open **Stacks → Add stack → Upload**, select your Compose file, load your edited `.env` and deploy.
5. Sign in to Tandoor, open `/bring-sync/` on the same site and follow the setup wizard with test lists.

[Installation details](docs/INSTALL.md) · [Backup and rollback](docs/MAINTENANCE.md#backup-and-rollback)

## Screenshots

Screenshots use synthetic lists and accounts.

<img src="docs/screenshots/connection-status-en.png" alt="Connection status, linked lists and connection settings" width="720">

<details>
<summary>Bring! setup wizard</summary>

<img src="docs/screenshots/setup-wizard-en.png" alt="Bring! setup with password help for Google, Apple and Facebook sign-in" width="720">

</details>

## Documentation

- [Installation and tested compatibility](docs/INSTALL.md) · [Reverse proxies](docs/REVERSE_PROXY.md)
- [User guide](docs/USER_GUIDE.md) · [Maintenance](docs/MAINTENANCE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Security](SECURITY.md) · [Container sources](docs/CONTAINER_DISTRIBUTION.md) · [Changelog](CHANGELOG.md)
- [Report an issue](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/issues)

### Acknowledgments

Thanks to the developers and contributors of [Tandoor Recipes](https://github.com/TandoorRecipes/recipes) and [bring-api](https://github.com/miaucl/bring-api), and to everyone testing the bridge and providing feedback.

[Third-party notices and licenses](THIRD_PARTY_NOTICES.md)
