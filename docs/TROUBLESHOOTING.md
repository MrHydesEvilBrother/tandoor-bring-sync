# Troubleshooting

**English** · [Deutsch](TROUBLESHOOTING.de.md)

| Symptom | What to do |
| --- | --- |
| Missing variable or port already in use | Load the edited `.env` from the Compose directory or into the Portainer stack. Set the required [configuration values](INSTALL.md#get-two-files). For a port conflict, set a free `BRIDGE_PORT` and update the host proxy upstream. |
| Image pull fails | Check the exact tag and supported platforms in the [public package](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/pkgs/container/tandoor-bring-sync). |
| HTTP 401 | Sign in to Tandoor on the same HTTPS origin. Check the cookie name, domain, path and expiry, and confirm the bridge can reach Tandoor over HTTPS. |
| HTTP 403 while submitting a form | Keep the browser's original `Origin` header and the bridge's `Referrer-Policy: same-origin`. Reload the form after checking the [proxy settings](REVERSE_PROXY.md). |
| HTTP 404 or 502 | For 404, confirm the route takes priority and strips `/bring-sync` once. For 502, check container health and the upstream address. A host proxy uses loopback and `BRIDGE_PORT`. A Docker proxy on the shared network uses `tandoor_bring:8080`. |
| Existing connections are gone or storage fails to open | Stop the bridge. Check the actual `/data` mount, project or stack name, file permissions, origin and UUID. Keep the original key and [restore the matching backup](MAINTENANCE.md#backup-and-rollback) if needed. |
| Setup succeeds but synchronization fails | Check that the signed-in user owns the Tandoor token and that it can read and write shopping lists. Check access to the selected lists in both services. Follow [safe next steps for conflicts](USER_GUIDE.md#conflicts-and-uncertain-results). |

Check recent connection activity and container logs in Portainer or with `docker compose logs tandoor_bring`. Share sanitized error codes and UTC timestamps. Keep credentials, cookies and list contents private.
