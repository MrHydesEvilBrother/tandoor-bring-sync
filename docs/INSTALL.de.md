# Installation

[English](INSTALL.md) · **Deutsch**

Du brauchst Docker Compose v2 oder Portainer (Docker Standalone) sowie Tandoor im Stammverzeichnis einer bestehenden HTTPS-Website. Die Bridge läuft dort unter `/bring-sync/`. [Reverse-Proxy einrichten](REVERSE_PROXY.de.md)

## Zwei Dateien herunterladen

Lade [`compose-traefik.yaml`](../compose-traefik.yaml) für Traefik mit Docker-Provider oder [`docker-compose.yml`](../docker-compose.yml) für nginx oder Caddy herunter. Speichere [`.env.example`](../.env.example) im selben Verzeichnis als `.env` und passe die Werte an.

| Einstellung | Wert |
| --- | --- |
| `TANDOOR_URL` | Exakte öffentliche HTTPS-Adresse, zum Beispiel `https://tandoor.example.invalid`. Gib einen vom Standard abweichenden Port an. Lass den Pfad und den abschließenden Schrägstrich weg. |
| `TANDOOR_INSTANCE_ID` | Erzeuge einmalig eine UUIDv4 für diese Tandoor-Installation. Unter Linux geht das mit `cat /proc/sys/kernel/random/uuid`, in PowerShell mit `[guid]::NewGuid().ToString()`. Bewahre die UUID mit der Konfiguration und den Sicherungen auf. |
| `IMAGE_TAG` | `latest` oder der exakte Tag eines [veröffentlichten Images](#image-und-kompatibilität). |
| `PUBLIC_PATH` | Standardwert `/bring-sync`. Passe bei einer Änderung die Route und das entfernte Pfadpräfix im Proxy an. |
| `TANDOOR_SESSION_COOKIE` | Standardwert `sessionid`. Verwende denselben Cookie-Namen wie Tandoor. |
| `BRIDGE_PORT` | Nur für die allgemeine Compose-Datei. Standardwert `8080` auf der Loopback-Adresse des Hosts. Wähle einen freien Port und verwende ihn im Host-Proxy. |
| `TANDOOR_HOST`, `TRAEFIK_NETWORK` | Nur für Traefik. Tandoor-Hostname und bestehendes gemeinsames Docker-Netzwerk. |
| `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERT_RESOLVER`, `TRAEFIK_ROUTER_PRIORITY` | Nur für Traefik. Übernimm deine HTTPS-Einstellungen und gib der Bridge-Route Vorrang vor der allgemeinen Tandoor-Route. |

Beginne mit einem leeren `bridge_data`-Volume. Betreibe pro Volume eine Bridge und bewahre Volume, exakte HTTPS-Adresse und UUID zusammen auf. [Domainwechsel, Austausch und Sicherung](MAINTENANCE.de.md)

## Image und Kompatibilität

Das öffentliche GHCR-Image lässt sich ohne Anmeldung herunterladen. Die [Paket-Tags](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/pkgs/container/tandoor-bring-sync) zeigen die verfügbaren Images für Linux auf amd64 und arm64. `latest` verweist auf das zuletzt veröffentlichte Image, auch wenn es eine Beta-Version ist. Für planbare Updates setzt du `IMAGE_TAG` auf einen veröffentlichten Tag der Form `v<version>`. Siehe dazu die [Versionshinweise](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases).

Ein Betreiber hat eine Neuinstallation mit **Tandoor 2.7.8** erprobt. Dazu gehörten die Einrichtung mit Bring!, die erste Übertragung von Tandoor nach Bring!, das Abhaken und erneute Öffnen in beide Richtungen sowie die Erneuerung des Tandoor-Tokens. Das Ergebnis gilt für diese Testinstallation. Probiere deine Konfiguration zuerst mit Testlisten aus. Die inoffizielle Bring!-API kann sich unabhängig von der Bridge ändern.

## Starten

**Docker Compose:** Speichere die gewählte Compose-Datei als `docker-compose.yml` und führe diese Befehle im Verzeichnis mit der `.env` aus.

```sh
docker compose config --quiet &&
  docker compose pull &&
  docker compose up -d &&
  docker compose ps
```

**Portainer:** Öffne in Docker Standalone **Stacks → Add stack → Upload**, vergib einen Namen und lade die Compose-Datei hoch. Wähle unter **Environment variables** den Punkt **Load variables from .env file**, lade die bearbeitete Datei und starte den Stack. Behalte den Stack-Namen bei Updates bei.

Sobald der Proxy Anfragen weiterleitet, melde dich bei Tandoor an und öffne `/bring-sync/` auf derselben Website. Gib Zugangsdaten nur im Einrichtungsassistenten nach der Anmeldung ein. [Benutzerhandbuch](USER_GUIDE.de.md) · [Fehlerbehebung](TROUBLESHOOTING.de.md)
