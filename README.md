# Tandoor ↔ Bring! Sync

**English** · [Deutsch](README.de.md)

A self-hosted bridge that sends open shopping-list items from Tandoor Recipes to Bring! and synchronizes completion and reopening for linked items in both directions. Sign in with your Tandoor session, choose your lists and review a preview before starting synchronization.

New Bring! items and text edits stay in Bring!. Linked Tandoor items can optionally be removed from Bring!, with [limits](docs/USER_GUIDE.md#optional-removal). The bridge is beta software and uses an unofficial Bring! API that can change.

## Quick Start

**Prerequisites:** Tandoor at its own HTTPS origin without a subpath, Docker Compose v2 or Portainer (Docker Standalone).

### 1. Download the files

Choose the Compose file for your setup:

- [Traefik](compose-traefik.yaml)
- [nginx or Caddy](docker-compose.yml)

Also download [`.env.example`](.env.example). Save the Compose file as `docker-compose.yml` and the template as `.env` in the same directory.

### 2. Configure

Generate a UUIDv4:

```bash
cat /proc/sys/kernel/random/uuid
```

Alternatively, in PowerShell: `[guid]::NewGuid().ToString()`.

Set these values in `.env`:

```dotenv
IMAGE_TAG=latest
TANDOOR_URL=https://tandoor.example.invalid
TANDOOR_INSTANCE_ID=<your-uuid>
```

Replace the origin and UUID with your own values. Do not include a path or trailing slash in the origin. Keep the UUID for updates and backups. [Pin a release](docs/INSTALL.md#image-and-compatibility)

### 3. Configure the reverse proxy

Serve the bridge at `/bring-sync/` on the same HTTPS origin as Tandoor. The proxy must strip the path prefix.

- [Traefik](docs/REVERSE_PROXY.md#traefik): Set `TANDOOR_HOST` and `TRAEFIK_NETWORK` and match your proxy's HTTPS settings.
- [nginx](docs/REVERSE_PROXY.md#nginx-on-the-docker-host) or [Caddy](docs/REVERSE_PROXY.md#caddy-on-the-docker-host) on the host: Route requests to `127.0.0.1:8080` (or your configured `BRIDGE_PORT`).
- [nginx or Caddy in Docker](docs/REVERSE_PROXY.md#nginx-or-caddy-in-docker): Use a shared Docker network.

### 4. Start the container

**Docker Compose**

```bash
docker compose pull && docker compose up -d
```

**Portainer**

Open **Stacks → Add stack → Upload**, upload the Compose file, import your edited `.env` using **Load variables from .env file**, and deploy the stack.

### 5. Set up a connection

Sign in to Tandoor and open the bridge on your Tandoor site, for example:

`https://tandoor.example.invalid/bring-sync/`

Follow the setup wizard. Start with disposable lists.

[Installation details](docs/INSTALL.md) · [User guide](docs/USER_GUIDE.md) · [Backup and rollback](docs/MAINTENANCE.md#backup-and-rollback)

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
