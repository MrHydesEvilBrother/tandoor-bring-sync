# Tandoor ↔ Bring! Sync

[English](README.md) · **Deutsch**

Die selbst gehostete Bridge überträgt offene Einkaufsartikel von Tandoor Recipes nach Bring! und gleicht das Abhaken und erneute Öffnen verknüpfter Artikel in beide Richtungen ab. Melde dich bei Tandoor an, wähle deine Listen und prüfe die Vorschau, bevor du den Abgleich startest.

Neue Bring!-Artikel und dort geänderte Texte bleiben in Bring!. Verknüpfte Tandoor-Artikel lassen sich unter [bestimmten Voraussetzungen](docs/USER_GUIDE.de.md#optionales-entfernen) auch aus Bring! entfernen. Die Bridge ist eine Beta-Version und verwendet eine inoffizielle Bring!-API, die sich ändern kann.

## Schnellstart

**Voraussetzungen:** Tandoor unter einer eigenen HTTPS-Adresse ohne Unterpfad, Docker Compose v2 oder Portainer (Docker Standalone).

### 1. Dateien herunterladen

Wähle die passende Compose-Datei:

- [Traefik](compose-traefik.yaml)
- [nginx oder Caddy](docker-compose.yml)

Lade zusätzlich [`.env.example`](.env.example) herunter. Speichere die Compose-Datei als `docker-compose.yml` und die Vorlage als `.env` im selben Verzeichnis.

### 2. Konfiguration anpassen

Erzeuge eine UUIDv4:

```bash
cat /proc/sys/kernel/random/uuid
```

Alternativ in PowerShell: `[guid]::NewGuid().ToString()`.

Setze in der `.env`:

```dotenv
IMAGE_TAG=latest
TANDOOR_URL=https://tandoor.example.invalid
TANDOOR_INSTANCE_ID=<deine-uuid>
```

Ersetze Adresse und UUID durch deine Werte. Die Adresse darf keinen Pfad oder abschließenden Schrägstrich enthalten. Bewahre die UUID für Updates und Sicherungen auf. [Feste Version wählen](docs/INSTALL.de.md#image-und-kompatibilität)

### 3. Reverse Proxy konfigurieren

Die Bridge muss unter `/bring-sync/` auf derselben HTTPS-Adresse wie Tandoor erreichbar sein. Der Proxy entfernt dabei das Pfadpräfix.

- [Traefik](docs/REVERSE_PROXY.de.md#traefik): Setze `TANDOOR_HOST` und `TRAEFIK_NETWORK` und übernimm die HTTPS-Einstellungen deines Proxys.
- [nginx](docs/REVERSE_PROXY.de.md#nginx-auf-dem-docker-host) oder [Caddy](docs/REVERSE_PROXY.de.md#caddy-auf-dem-docker-host) auf dem Host: Leite Anfragen an `127.0.0.1:8080` weiter (bzw. deinen `BRIDGE_PORT`).
- [nginx oder Caddy in Docker](docs/REVERSE_PROXY.de.md#nginx-oder-caddy-in-docker): Verwende ein gemeinsames Docker-Netzwerk.

### 4. Container starten

**Docker Compose**

```bash
docker compose pull && docker compose up -d
```

**Portainer**

Öffne **Stacks → Add stack → Upload**, lade die Compose-Datei hoch, importiere die bearbeitete `.env` über **Load variables from .env file** und starte den Stack.

### 5. Verbindung einrichten

Melde dich bei Tandoor an und öffne die Bridge unter deiner Tandoor-Adresse, zum Beispiel:

`https://tandoor.example.invalid/bring-sync/`

Folge dem Einrichtungsassistenten. Verwende zunächst Testlisten.

[Installationsanleitung](docs/INSTALL.de.md) · [Benutzerhandbuch](docs/USER_GUIDE.de.md) · [Sicherung und Rollback](docs/MAINTENANCE.de.md#sicherung-und-rollback)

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
