# Tandoor ↔ Bring! Sync

**English** · [Deutsch](README.de.md)

A self-hosted bridge that sends shopping-list items from Tandoor Recipes to Bring!
and keeps linked items checked or unchecked in both apps. Sign in through your
existing Tandoor session and choose which lists to connect.

## What it does

- Send open Tandoor items with their names, amounts and units to Bring!.
- Sync completion and reopening in both directions for linked items.
- Set up independent connections with encrypted credentials and a preview before activation.
- Preserve unrelated Bring! items and pause conflicting changes for review.
- Resume paused and archived mappings after qualifying Tandoor changes or a reviewed manual archive action.

New Bring! items and free-text edits do not flow back to Tandoor. Deletion is off
by default. Optional Tandoor → Bring! removal has safeguards and limits. Run one
instance per data volume. [User guide](docs/USER_GUIDE.md)

## Quick Start

1. Use an existing Tandoor site at the root of an HTTPS origin. Download
   [`compose-traefik.yaml`](compose-traefik.yaml) for Traefik with the Docker
   provider, or [`docker-compose.yml`](docker-compose.yml) for nginx or Caddy.
   Save [`.env.example`](.env.example) as `.env` alongside it.
2. Set `TANDOOR_URL` to your public Tandoor HTTPS origin (no path or trailing
   slash). Generate a UUIDv4 once with `cat /proc/sys/kernel/random/uuid` on
   Linux or `[guid]::NewGuid().ToString()` in PowerShell. Set it as
   `TANDOOR_INSTANCE_ID` and keep it with your configuration and matching
   backups. Leave `IMAGE_TAG=latest` to pull the latest public GHCR image,
   which can include a beta.
3. Route `/bring-sync/` on the same HTTPS origin to the bridge and strip
   `/bring-sync` once. Pass `Cookie` and `Origin` headers unchanged. Set
   `TANDOOR_SESSION_COOKIE` if Tandoor uses a name other than `sessionid`, and
   ensure the cookie covers `/bring-sync/`. Keep the backend port private and
   preserve `Referrer-Policy: same-origin`. [Proxy requirements](docs/REVERSE_PROXY.md)
   - **Traefik:** Set `TANDOOR_HOST` to the hostname and `TRAEFIK_NETWORK` to
     the existing shared Docker network. Match `TRAEFIK_ENTRYPOINT` and
     `TRAEFIK_CERT_RESOLVER` to your HTTPS setup. [Traefik configuration](docs/REVERSE_PROXY.md#traefik)
   - **nginx or Caddy:** On the Docker host, use `127.0.0.1:8080` (or the
     loopback port set by `BRIDGE_PORT`). For a containerized proxy, use a
     restricted shared Docker network. [nginx](docs/REVERSE_PROXY.md#nginx-on-the-docker-host) · [Caddy](docs/REVERSE_PROXY.md#caddy-on-the-docker-host) · [Proxy in Docker](docs/REVERSE_PROXY.md#nginx-or-caddy-in-docker)
4. **Compose:** Save the chosen file as `docker-compose.yml` and run
   `docker compose pull && docker compose up -d` in that directory.
   **Portainer:** In a Docker Standalone environment, go to **Stacks → Add stack → Upload**.
   Upload the Compose file, use **Load variables from .env file** to load your
   edited `.env`, and deploy the stack.
5. Sign in to Tandoor and open `/bring-sync/` on the same site. Enter Tandoor
   API tokens and Bring! credentials only in the authenticated wizard.

[Detailed installation](docs/INSTALL.md) · [Install a fixed version](docs/INSTALL.md#get-two-files) · [Backup and rollback](docs/MAINTENANCE.md#backup-and-rollback)

Corresponding container sources and licensing information are available under [Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases).

## Screenshots

Screenshots from the bridge with synthetic test data.

### Dark mode

<img src="docs/screenshots/connection-status-en.png" alt="Connection overview in dark mode with source lists, destination, and successful sync status" width="720">

<details>
<summary>Setup wizard and Bring! sign-in help</summary>

<img src="docs/screenshots/setup-wizard-en.png" alt="Bring! setup step with expandable Google, Apple, and Facebook guides above the credential fields" width="720">

</details>

### Light mode

<img src="docs/screenshots/connection-status-en-light.png" alt="Connection overview in light mode with a successful sync status" width="720">

## Documentation

- [Use the bridge](docs/USER_GUIDE.md)
- [Update, back up and recover](docs/MAINTENANCE.md)
- [Configure a reverse proxy](docs/REVERSE_PROXY.md) and [troubleshoot](docs/TROUBLESHOOTING.md)
- [Security](SECURITY.md), [compatibility](docs/COMPATIBILITY.md) and [third-party notices](THIRD_PARTY_NOTICES.md)
- [Complete English and German documentation index](docs/INDEX.md)

## Project status

Beta software. See [GHCR tags and availability](docs/GHCR.md#tags-and-availability)
and [compatibility and verification boundaries](docs/COMPATIBILITY.md).

This is an unofficial integration independent of Tandoor Recipes and Bring! Labs AG.
It uses an unofficial Bring! API that can change. [Changelog](CHANGELOG.md)

## Acknowledgments

Thanks to the developers and contributors of [Tandoor Recipes](https://github.com/TandoorRecipes/recipes)
and [bring-api](https://github.com/miaucl/bring-api) for making this integration
possible. [Detailed third-party notices](THIRD_PARTY_NOTICES.md)
