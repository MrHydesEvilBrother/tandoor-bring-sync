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

## Install

The [installation guide](docs/INSTALL.md) walks through Docker Compose or
Portainer and the HTTPS reverse proxy. A public GHCR image can be pulled
anonymously using `docker-compose.yml` and `.env`. A GitHub source release and a container
image are published separately.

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
