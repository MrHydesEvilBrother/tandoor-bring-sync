# Troubleshooting

**English** · [Deutsch](TROUBLESHOOTING.de.md)

<a name="english"></a>

| Symptom | What to check |
| --- | --- |
| Compose says a variable is required | Use the edited `.env` in the same directory as `docker-compose.yml`, or load it into Portainer's stack variables. Set `TANDOOR_URL` and `IMAGE_TAG`. For Traefik, check the host and shared network. Locally, shell exports can override `.env` values. |
| Host port already in use | Choose a free `BRIDGE_PORT` and update the host proxy upstream. [Check the host port](INSTALL.md#check-the-host-port) |
| Image pull fails | Check that the exact tag is published in GHCR. For private images, check package read access and the classic token's `read:packages` scope. Authenticate the tool doing the pull. Portainer has its own registry settings. [Installation](INSTALL.md#private-image-access) |
| HTTP 401 | Sign into Tandoor at the same HTTPS origin. Check cookie name, domain, Path and expiry, and that the bridge can validate the session over HTTPS. |
| HTTP 403 | Check the form POST's Origin and CSRF token. Origin must exactly match `TANDOOR_URL`. If it is `null`, check for an overriding `no-referrer` policy. Restore `same-origin` and reload the form. |
| HTTP 404 | Route `/bring-sync/` to the bridge and strip the prefix once. Check that the route wins over Tandoor's catch-all. |
| HTTP 502 or an unhealthy container | Check logs, startup configuration and network reachability. A host proxy uses `BRIDGE_PORT`. A proxy on the shared Docker network uses `tandoor_bring:8080`. |
| An existing installation looks empty or fails to open storage | Stop the bridge and inspect the actual `/data` mount. Check the project or stack name, the volume and its permissions. Restore the matching complete backup if needed. Preserve the original key. [Backup and rollback](MAINTENANCE.md#backup-and-rollback) |

Use `docker compose logs tandoor_bring` with your usual project and file options
or open the container's logs in Portainer. The health check confirms process
availability. For list-access or sync problems, check token ownership, required
read/write scope and Bring! account/list access with disposable lists. Share only
sanitized diagnostics in support requests. [Proxy reference](REVERSE_PROXY.md) · [User guide](USER_GUIDE.md)

<a name="deutsch"></a>

[Deutsche Fassung](TROUBLESHOOTING.de.md)
