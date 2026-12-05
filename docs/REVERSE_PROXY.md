# Reverse proxy

**English** · [Deutsch](REVERSE_PROXY.de.md)

Extend the existing Tandoor HTTPS site. Keep Tandoor at the root and route `/bring-sync/` to the bridge, stripping `/bring-sync` once. If you change `PUBLIC_PATH`, change both proxy rules as well. The bridge must reach the exact public Tandoor origin and trust its TLS certificate. The private hop from the proxy to the bridge can use HTTP.

Pass the browser's `Cookie` and `Origin` headers unchanged. The Tandoor session cookie must cover the bridge path (normally `Path=/`). Preserve the bridge's `Referrer-Policy: same-origin`. A `no-referrer` override can cause form submissions to fail with HTTP 403. Keep port 8080 private and [protect sensitive request data](../SECURITY.md).

## Traefik

Use [`compose-traefik.yaml`](../compose-traefik.yaml) on its own. Its labels route the configured host and path to the bridge and strip the prefix. Traefik needs a Docker provider, HTTPS entrypoint and certificate resolver. Set `TRAEFIK_NETWORK` to the actual existing Docker network the proxy can use to reach the bridge. Increase `TRAEFIK_ROUTER_PRIORITY` if Tandoor's catch-all takes precedence.

## nginx on the Docker host

Add these locations to the existing Tandoor TLS `server` block. Use the configured `BRIDGE_PORT` if it differs from 8080. Keep the trailing slash on `proxy_pass` to strip the prefix. Run `nginx -t` before reloading.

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

Add these directives to the existing Tandoor HTTPS site block. Wrap Tandoor's existing catch-all `reverse_proxy` in a `handle { … }` block. `handle_path` strips the bridge prefix. Use the configured `BRIDGE_PORT` and run `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` before reloading.

```caddyfile
redir /bring-sync /bring-sync/ 308
handle_path /bring-sync/* {
    reverse_proxy 127.0.0.1:8080
}
```

## nginx or Caddy in Docker

In your local [`docker-compose.yml`](../docker-compose.yml), remove the bridge service's `ports` section and add `networks: [proxy_net]` to the `tandoor_bring` service. Declare the existing restricted network shared with the proxy at the top level. Use `tandoor_bring:8080` in place of `127.0.0.1:8080` in the proxy example. Keep outbound HTTPS access to Tandoor and Bring!.

```yaml
networks:
  proxy_net:
    external: true
    name: replace-with-your-proxy-network
```
