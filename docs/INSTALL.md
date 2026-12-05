# Installation

**English** · [Deutsch](INSTALL.de.md)

You need Docker Compose v2 or Portainer (Docker Standalone) and Tandoor at the root of an existing HTTPS site. The bridge shares that site at `/bring-sync/`. See the [reverse proxy guide](REVERSE_PROXY.md).

## Get two files

Download [`compose-traefik.yaml`](../compose-traefik.yaml) for Traefik with the Docker provider or [`docker-compose.yml`](../docker-compose.yml) for nginx or Caddy. Save [`.env.example`](../.env.example) alongside it as `.env` and edit the values.

| Setting | Value |
| --- | --- |
| `TANDOOR_URL` | Exact public HTTPS origin, for example `https://tandoor.example.invalid`. Include a non-default port if used. Omit the path and trailing slash. |
| `TANDOOR_INSTANCE_ID` | Generate a UUIDv4 once for the Tandoor installation. On Linux, run `cat /proc/sys/kernel/random/uuid`. On PowerShell, run `[guid]::NewGuid().ToString()`. Keep it with the configuration and backups. |
| `IMAGE_TAG` | `latest` or the exact tag of a [published image](#image-and-compatibility). |
| `PUBLIC_PATH` | Default `/bring-sync`. Match the route and prefix stripping in the proxy if you change it. |
| `TANDOOR_SESSION_COOKIE` | Default `sessionid`. Match Tandoor's cookie name. |
| `BRIDGE_PORT` | Generic Compose file only. Default `8080` on host loopback. Choose a free port and use it in the host proxy. |
| `TANDOOR_HOST`, `TRAEFIK_NETWORK` | Traefik only. Tandoor hostname and existing shared Docker network. |
| `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERT_RESOLVER`, `TRAEFIK_ROUTER_PRIORITY` | Traefik only. Match your HTTPS configuration and give the bridge route priority over Tandoor's catch-all. |

Start with an empty `bridge_data` volume. Use one running bridge per volume and keep the volume, exact origin and UUID together. [Domain changes, replacement and backups](MAINTENANCE.md)

## Image and compatibility

Pull the public GHCR image without signing in. The [package tags](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/pkgs/container/tandoor-bring-sync) list available images for Linux amd64 and arm64. `latest` follows the most recent published image and can include a beta. For predictable updates, set `IMAGE_TAG` to an exact published tag in the form `v<version>`. See the [release notes](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases) for that version.

An operator tested a fresh install with **Tandoor 2.7.8**, including setup with Bring!, initial Tandoor → Bring! additions, bidirectional completion and reopening, and Tandoor token renewal. This is one tested setup. Try your own configuration with disposable lists before using it with everyday lists. The unofficial Bring! API can change independently of the bridge.

## Deploy

**Docker Compose:** Save the chosen Compose file as `docker-compose.yml` and run these commands next to `.env`.

```sh
docker compose config --quiet &&
  docker compose pull &&
  docker compose up -d &&
  docker compose ps
```

**Portainer:** In Docker Standalone, open **Stacks → Add stack → Upload**, name the stack, and upload the Compose file. Under **Environment variables**, choose **Load variables from .env file**, select the edited file and deploy. Keep the stack name for updates.

Once the proxy is routing requests, sign in to Tandoor and open `/bring-sync/` on the same site. Enter credentials only in the authenticated wizard. [User guide](USER_GUIDE.md) · [Troubleshooting](TROUBLESHOOTING.md)
