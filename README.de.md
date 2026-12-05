# Tandoor ↔ Bring! Sync

[English](README.md) · **Deutsch**

Die selbst gehostete Bridge überträgt offene Einkaufsartikel von Tandoor Recipes nach Bring! und gleicht das Abhaken und erneute Öffnen verknüpfter Artikel in beide Richtungen ab. Melde dich bei Tandoor an, wähle deine Listen und prüfe die Vorschau, bevor du den Abgleich startest.

Neue Bring!-Artikel und dort geänderte Texte bleiben in Bring!. Verknüpfte Tandoor-Artikel lassen sich unter [bestimmten Voraussetzungen](docs/USER_GUIDE.de.md#optionales-entfernen) auch aus Bring! entfernen. Die Bridge ist eine Beta-Version und verwendet eine inoffizielle Bring!-API, die sich ändern kann.

## Schnellstart

1. Betreibe Tandoor im Stammverzeichnis einer HTTPS-Adresse. Lade [`compose-traefik.yaml`](compose-traefik.yaml) für Traefik oder [`docker-compose.yml`](docker-compose.yml) für nginx oder Caddy herunter. Speichere [`.env.example`](.env.example) im selben Verzeichnis als `.env`.
2. Trage unter `TANDOOR_URL` die öffentliche HTTPS-Adresse ohne Pfad und abschließenden Schrägstrich ein. Erzeuge einmalig eine UUIDv4 als `TANDOOR_INSTANCE_ID` und bewahre sie mit deinen Sicherungen auf. Unter Linux geht das mit `cat /proc/sys/kernel/random/uuid`, in PowerShell mit `[guid]::NewGuid().ToString()`. Nutze `IMAGE_TAG=latest` oder [wähle eine feste Version](docs/INSTALL.de.md#image-und-kompatibilität).
3. Leite `/bring-sync/` unter derselben Adresse weiter. Setze für [Traefik](docs/REVERSE_PROXY.de.md#traefik) `TANDOOR_HOST` und `TRAEFIK_NETWORK` passend zu deinem Proxy. Für [nginx](docs/REVERSE_PROXY.de.md#nginx-auf-dem-docker-host) oder [Caddy](docs/REVERSE_PROXY.de.md#caddy-auf-dem-docker-host) auf dem Host verwende `127.0.0.1:8080`. Die Beispiele zeigen, wie der Proxy den Pfad weiterleitet und das Präfix entfernt. [Proxy in Docker](docs/REVERSE_PROXY.de.md#nginx-oder-caddy-in-docker)
4. Für Compose speicherst du die gewählte Datei als `docker-compose.yml` und führst `docker compose pull && docker compose up -d` aus. In Portainer mit Docker Standalone wählst du **Stacks → Add stack → Upload**, lädst die Compose-Datei und die bearbeitete `.env` hoch und startest den Stack.
5. Melde dich bei Tandoor an, öffne `/bring-sync/` auf derselben Website und folge dem Einrichtungsassistenten mit Testlisten.

[Installationsanleitung](docs/INSTALL.de.md) · [Sicherung und Rollback](docs/MAINTENANCE.de.md#sicherung-und-rollback)

## Bildschirmfotos

Die Bilder zeigen fiktive Listen und Konten.

<img src="docs/screenshots/connection-status-de.png" alt="Verbindungsstatus, verknüpfte Listen und Einstellungen" width="720">

<details>
<summary>Bring!-Einrichtungsassistent</summary>

<img src="docs/screenshots/setup-wizard-de.png" alt="Bring!-Einrichtung mit Passworthilfe für die Anmeldung mit Google, Apple und Facebook" width="720">

</details>

## Dokumentation

- [Installation und getestete Kompatibilität](docs/INSTALL.de.md) · [Reverse-Proxys](docs/REVERSE_PROXY.de.md)
- [Benutzerhandbuch](docs/USER_GUIDE.de.md) · [Wartung](docs/MAINTENANCE.de.md) · [Fehlerbehebung](docs/TROUBLESHOOTING.de.md)
- [Sicherheit](SECURITY.de.md) · [Container-Quellcode](docs/CONTAINER_DISTRIBUTION.de.md) · [Versionsverlauf (Englisch)](CHANGELOG.md)
- [Problem melden](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/issues)

### Danksagung

Danke an die Entwickler und Mitwirkenden von [Tandoor Recipes](https://github.com/TandoorRecipes/recipes) und [bring-api](https://github.com/miaucl/bring-api) sowie an alle, die die Bridge testen und Feedback geben.

[Drittanbieterhinweise und Lizenzen](THIRD_PARTY_NOTICES.de.md)
