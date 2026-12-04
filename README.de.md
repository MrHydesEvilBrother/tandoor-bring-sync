# Tandoor ↔ Bring! Sync

[English](README.md) · **Deutsch**

Diese selbst gehostete Bridge überträgt Einkaufslistenartikel von Tandoor
Recipes nach Bring!. Bei verknüpften Artikeln gleicht sie in beiden Apps ab,
welche Artikel du abgehakt hast. Melde dich wie gewohnt bei Tandoor an und
wähle die Listen aus, die du verbinden möchtest.

## Funktionen

- Überträgt offene Artikel aus Tandoor mit Namen, Mengen und Einheiten nach Bring!.
- Gleicht das Setzen und Entfernen von Haken bei verknüpften Artikeln in beide Richtungen ab.
- Unterstützt unabhängige Verbindungen mit verschlüsselten Zugangsdaten und einer Vorschau vor der Aktivierung.
- Lässt unverknüpfte Bring!-Artikel unverändert und hält betroffene Zuordnungen bei Konflikten zur Prüfung an.
- Kann den Abgleich pausierter oder archivierter Artikel nach geeigneten Änderungen in Tandoor oder nach manueller Prüfung fortsetzen.

Neue Bring!-Einträge und Freitextänderungen werden nicht an Tandoor übertragen.
Das automatische Entfernen von Artikeln ist standardmäßig aus. Wenn du es
für Tandoor → Bring! einschaltest, gelten zusätzliche Prüfungen und Grenzen.
Betreibe pro Datenvolume eine Instanz.
[Benutzeranleitung](docs/USER_GUIDE.de.md)

## Schnellstart

1. Tandoor muss bereits unter einer eigenen HTTPS-Adresse ohne Pfad laufen.
   Lade für Traefik mit Docker-Provider [`compose-traefik.yaml`](compose-traefik.yaml)
   herunter. Für nginx oder Caddy nimm [`docker-compose.yml`](docker-compose.yml).
   Speichere [`.env.example`](.env.example) im selben Ordner als `.env`.
2. Setze `TANDOOR_URL` auf die öffentliche HTTPS-Adresse von Tandoor (ohne Pfad
   und abschließenden Schrägstrich). Erzeuge einmalig eine UUIDv4 unter Linux mit
   `cat /proc/sys/kernel/random/uuid` oder in PowerShell mit
   `[guid]::NewGuid().ToString()`. Trage sie als `TANDOOR_INSTANCE_ID` ein und
   bewahre sie zusammen mit der Konfiguration
   und den zugehörigen Sicherungen auf. Mit `IMAGE_TAG=latest` lädst du das
   neueste öffentliche Image aus GHCR. Das kann auch eine Beta sein.
3. Leite `/bring-sync/` auf derselben HTTPS-Adresse an die Bridge weiter und
   entferne das Präfix `/bring-sync` genau einmal. Leite die Header `Cookie` und
   `Origin` unverändert weiter. Setze `TANDOOR_SESSION_COOKIE`, falls Tandoor
   einen anderen Namen als `sessionid` verwendet. Das Cookie muss für
   `/bring-sync/` gelten. Halte den Backend-Port von außen unzugänglich und
   behalte `Referrer-Policy: same-origin` bei. [Proxy-Anforderungen](docs/REVERSE_PROXY.de.md)
   - **Traefik:** Setze `TANDOOR_HOST` auf den Hostnamen und `TRAEFIK_NETWORK`
     auf das vorhandene gemeinsame Docker-Netzwerk. Passe `TRAEFIK_ENTRYPOINT`
     und `TRAEFIK_CERT_RESOLVER` an deine HTTPS-Konfiguration an. [Traefik-Konfiguration](docs/REVERSE_PROXY.de.md#traefik)
   - **nginx oder Caddy:** Verwende auf dem Docker-Host `127.0.0.1:8080` oder den
     mit `BRIDGE_PORT` festgelegten Loopback-Port. Läuft der Proxy selbst in
     Docker, nutze ein gemeinsames, zugriffsbeschränktes Docker-Netzwerk.
     [nginx](docs/REVERSE_PROXY.de.md#nginx-auf-dem-docker-host) · [Caddy](docs/REVERSE_PROXY.de.md#caddy-auf-dem-docker-host) · [Proxy in Docker](docs/REVERSE_PROXY.de.md#nginx-oder-caddy-in-docker)
4. **Compose:** Speichere die gewählte Datei als `docker-compose.yml` und führe
   in diesem Ordner `docker compose pull && docker compose up -d` aus.
   **Portainer:** Öffne in der Docker-Standalone-Umgebung **Stacks → Add stack → Upload**.
   Lade die Compose-Datei hoch, importiere deine bearbeitete `.env` über
   **Load variables from .env file** und starte den Stack.
5. Melde dich bei Tandoor an und öffne `/bring-sync/` auf derselben Website.
   Gib Tandoor-API-Tokens und Bring!-Zugangsdaten nur im angemeldeten
   Einrichtungsassistenten ein.

[Ausführliche Installation](docs/INSTALL.de.md) · [Feste Version installieren](docs/INSTALL.de.md#zwei-dateien-vorbereiten) · [Sicherung und Rollback](docs/MAINTENANCE.de.md#sicherung-und-rollback)

Die passenden Container-Quellen und Lizenzinformationen findest du unter [Releases](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases).

## Screenshots

Die Screenshots zeigen die Bridge mit synthetischen Testdaten.

### Dark Mode

<img src="docs/screenshots/connection-status-de.png" alt="Verbindungsübersicht im Dark Mode mit Quelllisten, Zielliste und erfolgreichem Abgleich" width="720">

<details>
<summary>Einrichtungsassistent mit Hilfe zur Bring!-Anmeldung</summary>

<img src="docs/screenshots/setup-wizard-de.png" alt="Bring!-Einrichtung mit aufklappbaren Anleitungen für Google, Apple und Facebook oberhalb der Eingabefelder" width="720">

</details>

### Light Mode

<img src="docs/screenshots/connection-status-de-light.png" alt="Verbindungsübersicht im Light Mode mit erfolgreichem Abgleich" width="720">

## Dokumentation

- [Bridge verwenden](docs/USER_GUIDE.de.md)
- [Aktualisieren, sichern und wiederherstellen](docs/MAINTENANCE.de.md)
- [Reverse Proxy einrichten](docs/REVERSE_PROXY.de.md) und [Fehler beheben](docs/TROUBLESHOOTING.de.md)
- [Sicherheit](SECURITY.de.md), [Kompatibilität](docs/COMPATIBILITY.de.md) und [Drittanbieterhinweise](THIRD_PARTY_NOTICES.de.md)
- [Vollständige Übersicht der englischen und deutschen Dokumentation](docs/INDEX.de.md)

## Projektstatus

Das Projekt befindet sich in der Beta. Die verfügbaren Image-Tags stehen in
der [GHCR-Anleitung](docs/GHCR.de.md#tags-and-availability).
[Kompatibilität und Testgrenzen](docs/COMPATIBILITY.de.md)

Diese inoffizielle Integration ist unabhängig von Tandoor Recipes und Bring! Labs AG.
Sie verwendet eine inoffizielle Bring!-API, die sich ändern kann. [Änderungsprotokoll (Englisch)](CHANGELOG.md)

## Danke

Vielen Dank an alle, die [Tandoor Recipes](https://github.com/TandoorRecipes/recipes)
und [bring-api](https://github.com/miaucl/bring-api) entwickeln und dazu beitragen.
Ohne eure Arbeit wäre diese Integration nicht möglich.
[Ausführliche Drittanbieterhinweise](THIRD_PARTY_NOTICES.de.md)
