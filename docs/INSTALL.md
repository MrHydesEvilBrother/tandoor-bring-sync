# Install Tandoor ↔ Bring! Sync

**English** · [Deutsch](INSTALL.de.md)

Fresh installations with the current code use storage format 6. The private beta.7 release uses format 5. An existing format 5 volume requires [offline adoption](#adopt-an-existing-version-5-volume). Upgrading from a storage format that predates the private beta.7 requires a [clean installation with an empty volume](MAINTENANCE.md#clean-installation-for-020-beta7).

## Prerequisites

- Running Tandoor at its own HTTPS origin (no path), with a reverse proxy.
- Docker with Compose v2 or Portainer (Docker Standalone).
- An available GHCR image tag. Public images can be pulled anonymously. A GitHub source release does not automatically include an image. [Available tags](GHCR.md#tags-and-availability)

## Get two files

Choose **one** Compose file and download [`.env.example`](../.env.example) as `.env`.

| Setup | Compose file |
| --- | --- |
| Traefik with Docker provider | [`compose-traefik.yaml`](../compose-traefik.yaml) |
| Other reverse proxies | [`docker-compose.yml`](../docker-compose.yml) |

Both files work with Compose and Portainer. The generic file binds the backend to host loopback; for nginx or Caddy in Docker, use a [shared network](REVERSE_PROXY.md#nginx-or-caddy-in-docker). Keep Tandoor and the bridge on the same HTTPS origin and strip `/bring-sync` once. [Proxy configuration](REVERSE_PROXY.md)

Edit `.env` before starting:

| Variable | Value |
| --- | --- |
| `TANDOOR_URL` | Public Tandoor HTTPS origin, e.g. `https://tandoor.example.invalid` (no path or trailing slash). |
| `TANDOOR_INSTANCE_ID` | Random UUIDv4 assigned once to the verified Tandoor installation. |
| `IMAGE_TAG` | Required. The example uses `latest`. Use a fixed tag such as `v0.2.0-beta.2` for controlled updates and rollback. |
| `PUBLIC_PATH` | Default: `/bring-sync`. |
| `TANDOOR_SESSION_COOKIE` | Default: `sessionid`; match Tandoor. |
| `BRIDGE_PORT` | Generic Compose only; default: `8080` on host loopback. |
| `TANDOOR_HOST` | Traefik only; Tandoor hostname, without scheme or port. |
| `TRAEFIK_NETWORK` | Traefik only; existing shared Docker network. |
| `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERT_RESOLVER` | Traefik only; match your existing HTTPS configuration. |
| `TRAEFIK_ROUTER_PRIORITY` | Traefik only; adjust if the Tandoor catch-all route takes precedence. |

For a custom path, adjust the proxy route and prefix stripping as well. See [proxy configuration](REVERSE_PROXY.md).

### Check the host port

With `docker-compose.yml` and a proxy running on the Docker host, check the
port on that host before deployment. For example, on Linux:

```sh
sudo ss -ltn 'sport = :8080'
docker ps --filter publish=8080
```

If either command lists a listener or a published port, choose another port
and check it the same way. For example, set `BRIDGE_PORT=8088` in `.env` (or
the Portainer stack variables) and point the host proxy at `127.0.0.1:8088`.
Keep the loopback binding. The bridge still listens on port 8080 inside the
container. Traefik and proxies on a shared Docker network use that internal
port directly.

### Find the existing Traefik network

Run this on the Docker host. Replace `TRAEFIK_CONTAINER` with the name or ID
of the Traefik container.

```sh
docker inspect --type container --format '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' TRAEFIK_CONTAINER
```

Choose the shared Docker provider network from the output. `proxy_net` is the
internal network identifier in the Compose file. Set `TRAEFIK_NETWORK` to the
actual name of the existing external Docker network. Compose uses that name to
attach the bridge, and the Traefik label selects the same network.

## Tandoor installation binding

Use one bridge volume for one Tandoor installation. Generate a random UUIDv4
once for that installation, for example on an administration machine:

- Linux: `cat /proc/sys/kernel/random/uuid`
- Windows PowerShell: `[guid]::NewGuid().ToString()`
- Python (optional): `python -c "import uuid; print(uuid.uuid4())"`

Installation requires no host Python. The container image includes Python
for commands run inside it. Set `TANDOOR_INSTANCE_ID` in `.env` and keep the
UUID with the configuration and matching backups. The administrator assigns
this UUID as the deployment identifier.

On an empty volume the bridge records the exact `TANDOOR_URL` and UUID with its
encrypted storage. For an existing storage version 5 volume, startup stops
until the administrator explicitly adopts it. A missing, damaged or mismatched
binding prevents the web application and worker from using the volume. The
bridge never reassigns connections based on a numerical Tandoor user ID.

### Adopt an existing version 5 volume

1. Stop the bridge and disable any automatic restarts or redeployments during
   maintenance. Back up the entire stopped bridge volume, including its original
   key and SQLite sidecars, and keep the matching Tandoor backup and deployment
   configuration. [Backup and rollback](MAINTENANCE.md#backup-and-rollback)
2. Independently verify from the previous deployment configuration and backup
   records that the volume belongs to the original Tandoor database and this
   exact origin. A matching domain, user ID or TLS certificate is insufficient.
   If provenance is ambiguous or the backups do not match, keep the bridge
   stopped and restore a verified pair or install on a new empty volume.
3. Set the exact original `TANDOOR_URL` and the UUID in `.env`. With the new
   image available and the normal Compose project and volume selected, run:

   ```sh
   docker compose stop tandoor_bring
   docker compose run --rm --no-deps tandoor_bring python -m selfservice --adopt-tandoor-instance
   docker compose up -d
   ```

   For Portainer, stop the stack's bridge service and run the same command
   inside a one-off container using the new image, the same volume mounted at
   `/data`, the same environment and UID 10001. Start the service only after
   adoption succeeds. Adoption performs no network operations. It records the
   binding atomically and preserves the existing encrypted rows, mappings,
   UUIDs and pending writes. Repeating it with the same pair is safe.

### Domain changes, restoration and replacement

- **Restart or upgrade of the original database.** Keep the binding and bridge
  volume. A restore of the original installation requires the matching Tandoor
  and bridge backups, original bridge key and exact binding configuration.
  Restoring local state cannot undo writes that already reached either service.
- **Domain change.** Keep the bridge on the original HTTPS origin as a
  compatibility hostname. Route both Tandoor and `/bring-sync/` there to the
  verified original installation, with a valid certificate and same-origin
  session cookies. Users must open and sign in on that origin for the bridge.
  If the old origin cannot be retained, keep the old volume offline. A direct
  in-place URL rewrite is unsupported because ownership records and legacy
  item UUIDs depend on the original origin. Review the existing Bring! lists
  before reconnecting a new bridge volume to avoid duplicate items.
- **New or reinitialized Tandoor database, including at the same domain.** Stop
  the bridge before switching the upstream. Assign a new UUID and a new empty
  bridge volume. Keep the old pair offline. Treat a restore with uncertain
  provenance or mismatched backups as a different installation until verified.
- **Rollback.** The previous application version rejects adopted storage.
  Restore the stopped pre-adoption volume backup, original configuration and
  compatible image together. If synchronization ran after the backup, review
  the external lists and pending operations before enabling the worker.

Tandoor 2.7.2 exposes no documented, stable database identity through the
supported API. If a same-domain database replacement keeps the old UUID and
configuration, the bridge cannot detect it reliably. Stop the bridge and follow
the replacement procedure before changing that database.

## Private image access

Skip this step for an available public image.

For private images, use a GitHub account with package read access and a classic personal access token with `read:packages`.

- Compose: run `docker login ghcr.io --username YOUR_GITHUB_LOGIN` and enter the token at the password prompt.
- Portainer: [add a custom registry](https://docs.portainer.io/admin/registries/add/custom) for `ghcr.io`, enable authentication and use your GitHub username and token. Make the registry available to the target environment and select it for the stack if prompted.

Do not put registry credentials in `.env` or Compose. [GHCR authentication](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-to-the-container-registry)

## Docker Compose

Put both files in one directory. If using `compose-traefik.yaml`, save it as `docker-compose.yml`. Run:

```sh
docker compose config --quiet &&
  docker compose pull &&
  docker compose up -d &&
  docker compose ps
```

## Portainer

1. Open **Stacks → Add stack → Upload** in the Docker Standalone environment.
2. Choose a stack name to keep for future updates and upload your chosen Compose file.
3. Under **Environment variables**, select **Load variables from .env file**, upload your edited `.env` and deploy.

[Portainer stack instructions](https://docs.portainer.io/user/docker/stacks/add)

## First use and updates

When the proxy route is ready and the container is healthy, sign in to Tandoor and open `/bring-sync/` on the same HTTPS site. Follow the [user guide](USER_GUIDE.md) and start with test lists. Enter Tandoor API tokens and Bring! credentials only in the authenticated wizard.

Keep the Compose project or Portainer stack name and `bridge_data` volume for updates. Stop the bridge and back up the entire volume before updating. A fixed tag pins
the version for controlled updates and rollback. `latest` follows the newest
approved public release, including betas. Pull the selected image and redeploy
the container to apply an update with either kind of tag.

[Updates and rollback](MAINTENANCE.md) · [Troubleshooting](TROUBLESHOOTING.md) · [Optional source builds](DEVELOPMENT.md#optional-source-builds)
