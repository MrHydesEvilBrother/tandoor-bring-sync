# Reverse-Proxy-Referenz

[English](REVERSE_PROXY.md) · **Deutsch**

Ergänze deinen bestehenden Tandoor-HTTPS-Virtual-Host. Login und `/api/` bleiben
bei Tandoor. Setze `TANDOOR_URL` auf die öffentliche HTTPS-Origin mit Schema,
Host und gegebenenfalls Port, ohne Pfad. Tandoor muss unter dem Wurzelpfad
laufen. Die Bridge muss dieselbe Origin erreichen und ihrem TLS-Zertifikat
vertrauen. Zwischen Proxy und Bridge ist HTTP über Loopback oder ein
abgeschottetes Docker-Netz möglich. Halte den Backend-Port von öffentlichen
Schnittstellen fern.

Für ein neues Volume verwende die Origin in der Browser-Schreibweise, etwa
`https://tandoor.example.invalid` oder `https://tandoor.example.invalid:8443`.
Beim Start leitet die Bridge daraus die erwartete Browser-Origin ab. Sie
schreibt den Host klein und lässt den Port 443 weg. Andere Ports werden beim
Vergleich berücksichtigt. Verwende einen ASCII-DNS-Namen (Punycode für
internationale Domains) oder eine IP-Adresse in Standardschreibweise.
Mehrdeutige URLs verhindern den Start.

Behalte bei einem gebundenen Volume die bisherige Schreibweise von
`TANDOOR_URL` bei, auch mit Großbuchstaben oder explizitem Port 443. Die
Tresorbindung und die Berechnung der Artikel-UUIDs verwenden diese exakte
Schreibweise. Der Browser muss die kanonische Origin senden. Fremde, fehlende,
mehrfache und `null`-Origins werden abgewiesen. Die Sitzungs- und CSRF-Prüfung
gilt weiterhin.

Leite `/bring-sync/` an die Bridge weiter und entferne das Präfix genau einmal.
Wenn du `PUBLIC_PATH` änderst, passe Route und Präfixentfernung an. Leite Cookie
und Origin unverändert weiter. `TANDOOR_SESSION_COOKIE` muss dem Namen des
Tandoor-Sitzungscookies entsprechen. Domain und Pfad des Cookies müssen die
Bridge abdecken (normalerweise Pfad `/`). Behalte Cookie- und CSRF-Schutz bei.
Erhalte `Referrer-Policy: same-origin` auch bei Weiterleitungen und Fehlern.
`no-referrer` kann bei Formularen zu `Origin: null` und HTTP 403 führen. Halte
Cookies, Zugangsdaten und Anfrageinhalte aus Proxy-Logs fern. [Sicherheit](../SECURITY.de.md)

## Traefik

Nutze [`compose-traefik.yaml`](../compose-traefik.yaml) allein mit deiner `.env`.
Die Labels wählen Tandoors Host und Pfad, entfernen das Präfix und leiten an
Port 8080 weiter. Docker-Provider, HTTPS-Entrypoint und Zertifikatsresolver
müssen vorhanden sein. Proxy und Bridge müssen `TRAEFIK_NETWORK` nutzen.
Passe bei Bedarf `TRAEFIK_ROUTER_PRIORITY` an, damit die Route vor Tandoors
Auffangregel greift. Verwende pro Tandoor-Origin einen Router für die Bridge.

## nginx auf dem Docker-Host

Füge diese Regeln in den bestehenden TLS-`server`-Block ein. Passe den Zielport
an, falls du `BRIDGE_PORT` geändert hast. Der abschließende Schrägstrich bei
`proxy_pass` entfernt das Präfix. Führe vor dem Neuladen `nginx -t` aus.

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

Ergänze die Weiterleitung und den `handle_path` aus dem Beispiel im bestehenden
HTTPS-Site-Block für Tandoor. Wenn Tandoor bislang eine allgemeine
`reverse_proxy`-Direktive verwendet, verschiebe diese in einen eigenen
`handle { … }`-Block ohne Pfadangabe. Die bisherige Zieladresse für Tandoor und
ihre Einstellungen bleiben dabei erhalten.

`handle_path` entfernt `/bring-sync`, bevor Caddy die Anfrage an die Bridge
weiterleitet. Trage im `reverse_proxy` für die Bridge den Loopback-Port aus
[`BRIDGE_PORT`](INSTALL.de.md#host-port-prüfen) ein. Prüfe die Konfiguration mit
`caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile` (bei Bedarf
mit dem tatsächlichen Dateipfad) und lade anschließend den Caddy-Dienst neu.

```caddyfile
redir /bring-sync /bring-sync/ 308
handle_path /bring-sync/* {
    reverse_proxy 127.0.0.1:8080
}
```

## nginx oder Caddy in Docker

Entferne in deiner lokalen `docker-compose.yml` den Abschnitt `ports` und füge dem
Dienst `tandoor_bring` beispielsweise `networks: [proxy_net]` hinzu. Deklariere
das bereits vorhandene Proxy-Netz wie im folgenden Beispiel auf oberster Ebene und setze seinen tatsächlichen Namen ein. Nutze in den
Proxy-Beispielen `tandoor_bring:8080` statt `127.0.0.1:8080`. Behalte bei nginx den
abschließenden Schrägstrich. Der Loopback des Proxy-Containers zeigt auf den Proxy
selbst. Die Bridge braucht weiterhin ausgehendes HTTPS zu Tandoor und Bring!.
Bewahre deine lokale Compose-Konfiguration für Updates auf.

```yaml
networks:
  proxy_net:
    external: true
    name: replace-with-your-proxy-network
```
