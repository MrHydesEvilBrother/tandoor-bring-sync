# Reverse-Proxy

[English](REVERSE_PROXY.md) · **Deutsch**

Ergänze die bestehende HTTPS-Konfiguration für Tandoor. Tandoor bleibt im Stammverzeichnis. Leite `/bring-sync/` an die Bridge weiter und entferne das Präfix `/bring-sync` genau einmal. Falls du `PUBLIC_PATH` änderst, passe beide Proxy-Regeln an. Die Bridge muss die exakte öffentliche HTTPS-Adresse von Tandoor erreichen und deren TLS-Zertifikat vertrauen. Für die private Verbindung vom Proxy zur Bridge genügt HTTP.

Leite die Browser-Header `Cookie` und `Origin` unverändert weiter. Der Tandoor-Sitzungscookie muss für den Pfad der Bridge gelten (normalerweise `Path=/`). Behalte den Header `Referrer-Policy: same-origin` der Bridge bei. Ein Überschreiben mit `no-referrer` kann beim Absenden von Formularen zu HTTP 403 führen. Halte den Backend-Port 8080 privat und [schütze sensible Anfragedaten](../SECURITY.de.md).

## Traefik

Verwende [`compose-traefik.yaml`](../compose-traefik.yaml) als einzige Compose-Datei. Ihre Labels leiten Anfragen für den angegebenen Host und Pfad an die Bridge weiter und entfernen das Präfix. Traefik braucht einen Docker-Provider, einen HTTPS-Entrypoint und einen Zertifikatsresolver. Setze `TRAEFIK_NETWORK` auf das vorhandene Docker-Netzwerk, über das der Proxy die Bridge erreicht. Erhöhe `TRAEFIK_ROUTER_PRIORITY`, falls die allgemeine Tandoor-Route Vorrang hat.

## nginx auf dem Docker-Host

Ergänze den bestehenden TLS-`server`-Block von Tandoor um diese Routen. Verwende den konfigurierten `BRIDGE_PORT`, falls er von 8080 abweicht. Der abschließende Schrägstrich bei `proxy_pass` sorgt dafür, dass nginx das Präfix entfernt. Führe vor dem Neuladen `nginx -t` aus.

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

## Caddy auf dem Docker-Host

Ergänze den bestehenden HTTPS-Site-Block von Tandoor um diese Anweisungen. Setze die allgemeine `reverse_proxy`-Anweisung für Tandoor in einen eigenen `handle { … }`-Block. `handle_path` entfernt das Präfix. Verwende den konfigurierten `BRIDGE_PORT` und führe vor dem Neuladen `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` aus.

```caddyfile
redir /bring-sync /bring-sync/ 308
handle_path /bring-sync/* {
    reverse_proxy 127.0.0.1:8080
}
```

## nginx oder Caddy in Docker

Entferne in deiner lokalen [`docker-compose.yml`](../docker-compose.yml) den Abschnitt `ports` des Dienstes `tandoor_bring` und ergänze dort `networks: [proxy_net]`. Trage das bestehende, zugriffsbeschränkte Netzwerk des Proxys auf oberster Ebene ein. Ersetze in der Proxy-Konfiguration `127.0.0.1:8080` durch `tandoor_bring:8080`. Die Bridge braucht weiterhin ausgehenden HTTPS-Zugriff auf Tandoor und Bring!.

```yaml
networks:
  proxy_net:
    external: true
    name: replace-with-your-proxy-network
```
