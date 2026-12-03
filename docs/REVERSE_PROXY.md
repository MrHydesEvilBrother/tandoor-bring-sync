# Reverse proxy reference

**English** · [Deutsch](REVERSE_PROXY.de.md)

<a name="english"></a>

Extend your existing Tandoor HTTPS virtual host. Keep the normal Tandoor upstream,
including login and `/api/`. Set `TANDOOR_URL` to its exact public HTTPS origin
(scheme, hostname and port, with no path). Tandoor must run at the root of that
origin. The bridge must be able to reach the same origin and trust its TLS
certificate. The internal hop from proxy to bridge can use HTTP on loopback or a
restricted Docker network. Keep the backend port off public interfaces.

For a new volume, use the browser form of the origin, for example
`https://tandoor.example.invalid` or `https://tandoor.example.invalid:8443`.
At startup the bridge derives the expected browser Origin from the configured
HTTPS origin. It lowercases the host and omits port 443. Other ports stay part
of the comparison. Use an ASCII DNS name (Punycode for an international domain)
or a standard IP address. Ambiguous URL spellings fail startup.

Keep the existing `TANDOOR_URL` spelling for a bound volume, even if it contains
uppercase letters or an explicit port 443. The vault binding and item UUID seeds
still use that exact stored spelling. The browser must send the canonical
Origin. Foreign, missing, duplicate and `null` Origin headers are rejected, and
the existing session and CSRF checks still apply.

Route `/bring-sync/` to the bridge and strip the prefix once. Change both the proxy
route and strip rule if you change `PUBLIC_PATH`. Pass the browser's Cookie and
Origin headers unchanged. Use the existing Tandoor session cookie name in
`TANDOOR_SESSION_COOKIE`; its domain and Path must cover the bridge (normally
Path `/`). Keep Tandoor's cookie and CSRF protections. Preserve the app's
`Referrer-Policy: same-origin` on responses, including redirects and errors.
Overriding it with `no-referrer` can produce `Origin: null` on form submissions
and cause HTTP 403. Keep cookies, authorization headers and request bodies out of
proxy logs. [Security details](../SECURITY.md)

## Traefik

Use [`compose-traefik.yaml`](../compose-traefik.yaml) by itself
with your `.env`. Its labels match the Tandoor host and bridge path, strip the
prefix and send traffic to port 8080. Traefik must already have its Docker
provider, HTTPS entrypoint and certificate resolver configured. Both containers
must join the existing network named by `TRAEFIK_NETWORK`. Set
`TRAEFIK_ROUTER_PRIORITY` if needed so the bridge route wins over Tandoor's
catch-all router. Keep one bridge router per Tandoor origin.

## nginx on the Docker host

Add these locations inside the existing Tandoor TLS `server` block. Set the
upstream port to `BRIDGE_PORT` if you changed it. The trailing slash on
`proxy_pass` strips the prefix. Run `nginx -t` before reloading.

### nginx

```nginx
location = /bring-sync {
    return 308 /bring-sync/;
}
location ^~ /bring-sync/ {
    proxy_pass http://127.0.0.1:8080/;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 16k;
}
```

## Caddy on the Docker host

Inside the existing Tandoor HTTPS site block, add the redirect and
`handle_path` below. If Tandoor currently uses a bare `reverse_proxy` directive
for all requests, wrap that existing directive in a catch-all `handle { … }`
block in the same site. Keep your existing Tandoor upstream address and settings.

`handle_path` strips `/bring-sync` before forwarding to the bridge. Use the
loopback host port from [`BRIDGE_PORT`](INSTALL.md#check-the-host-port) in the
bridge's `reverse_proxy` directive. Run
`caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` (adjust the
config path as needed), then reload your running Caddy service.

```caddyfile
redir /bring-sync /bring-sync/ 308
handle_path /bring-sync/* {
    reverse_proxy 127.0.0.1:8080
}
```

## nginx or Caddy in Docker

In your local `docker-compose.yml`, remove the bridge's `ports` section and attach the
`tandoor_bring` service to a restricted network shared with the proxy. The proxy's
own loopback is its container. Use `tandoor_bring:8080` instead of
`127.0.0.1:8080` in the proxy examples and keep the trailing slash in nginx.
For example, add `networks: [proxy_net]` to the service and declare the existing
network at the top level. Replace the sample name with your network. Keep the
bridge's outbound HTTPS access to Tandoor and Bring! and preserve this local
Compose configuration at upgrades.

### YAML

```yaml
networks:
  proxy_net:
    external: true
    name: replace-with-your-proxy-network
```

<a name="deutsch"></a>

[Deutsche Fassung](REVERSE_PROXY.de.md)

<a name="nginx-oder-caddy-in-docker"></a>

[nginx oder Caddy in Docker](REVERSE_PROXY.de.md#nginx-oder-caddy-in-docker)
