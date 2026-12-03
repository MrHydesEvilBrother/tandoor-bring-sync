# Tandoor ↔ Bring! Sync installieren

[English](INSTALL.md) · **Deutsch**

Neuinstallationen mit dem aktuellen Code verwenden Speicherformat 6. Die private Beta.7 verwendet Format 5. Für ein bestehendes Volume mit Format 5 ist eine [Offline-Übernahme](#bestehendes-volume-der-speicherversion-5-übernehmen) erforderlich. Beim Wechsel von einem Speicherformat vor der privaten Beta.7 ist eine [Neuinstallation mit leerem Volume](MAINTENANCE.de.md#neuinstallation-für-020-beta7) erforderlich.

## Voraussetzungen

- Eine laufende Tandoor-Installation mit Reverse Proxy und einer eigenen HTTPS-Adresse ohne Pfad.
- Docker mit Compose v2 oder Portainer (Docker Standalone).
- Verfügbarer GHCR-Image-Tag. Öffentliche Images lassen sich anonym abrufen. Ein GitHub-Quellcode-Release enthält nicht automatisch ein Image. [Verfügbare Tags](GHCR.de.md#tags-and-availability)

## Zwei Dateien vorbereiten

Wähle **eine** Compose-Datei und lade [`.env.example`](../.env.example) als `.env` herunter.

| Umgebung | Compose-Datei |
| --- | --- |
| Traefik mit Docker-Provider | [`compose-traefik.yaml`](../compose-traefik.yaml) |
| Andere Reverse Proxys | [`docker-compose.yml`](../docker-compose.yml) |

Du kannst beide Dateien mit Compose oder Portainer verwenden. Die allgemeine
Datei bindet den Backend-Port an die Loopback-Adresse des Hosts. Läuft nginx
oder Caddy selbst in Docker, verwende ein
[gemeinsames Netzwerk](REVERSE_PROXY.de.md#nginx-oder-caddy-in-docker).
Tandoor und die Bridge teilen sich dieselbe HTTPS-Adresse. Der Reverse Proxy
entfernt das Präfix `/bring-sync` genau einmal.
[Proxy-Konfiguration](REVERSE_PROXY.de.md)

Bearbeite vor dem Start die `.env`:

| Variable | Wert |
| --- | --- |
| `TANDOOR_URL` | Öffentliche Tandoor-HTTPS-Adresse, z. B. `https://tandoor.example.invalid` (ohne Pfad oder abschließenden Schrägstrich). |
| `TANDOOR_INSTANCE_ID` | Zufällige UUIDv4, die einmalig der geprüften Tandoor-Installation zugeordnet wird. |
| `IMAGE_TAG` | Pflichtangabe. Die Vorlage verwendet `latest`. Nutze einen festen Tag wie `v0.2.0-beta.2` für kontrollierte Updates und Rollbacks. |
| `PUBLIC_PATH` | Standard: `/bring-sync`. |
| `TANDOOR_SESSION_COOKIE` | Standard: `sessionid`; muss zu Tandoor passen. |
| `BRIDGE_PORT` | Nur allgemeine Compose-Datei; Standard: `8080` an der Loopback-Adresse des Hosts. |
| `TANDOOR_HOST` | Nur Traefik; Tandoor-Hostname ohne Schema und Port. |
| `TRAEFIK_NETWORK` | Nur Traefik; vorhandenes gemeinsames Docker-Netzwerk. |
| `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERT_RESOLVER` | Nur Traefik; passend zur bestehenden HTTPS-Konfiguration. |
| `TRAEFIK_ROUTER_PRIORITY` | Nur Traefik; anpassen, wenn die allgemeine Tandoor-Route Vorrang hat. |

Passe bei einem abweichenden Pfad auch die Proxy-Route und das zu entfernende Präfix an. Siehe [Proxy-Konfiguration](REVERSE_PROXY.de.md).

### Host-Port prüfen

Wenn du `docker-compose.yml` mit einem Reverse Proxy direkt auf dem Docker-Host
verwendest, prüfe dort vor dem Start, ob der Port frei ist. Unter Linux geht
das beispielsweise so:

```sh
sudo ss -ltn 'sport = :8080'
docker ps --filter publish=8080
```

Zeigt einer der Befehle einen Listener oder eine Portfreigabe an, wähle einen
anderen Port und prüfe ihn auf dieselbe Weise. Setze zum Beispiel
`BRIDGE_PORT=8088` in `.env` oder in den Portainer-Stack-Variablen und trage im
Reverse Proxy `127.0.0.1:8088` als Ziel ein. Lass die Bindung an die Loopback-Adresse
bestehen. Im Container hört die Bridge weiterhin auf Port 8080. Traefik und
Proxys im gemeinsamen Docker-Netzwerk nutzen diesen internen Port direkt.

### Vorhandenes Traefik-Netzwerk ermitteln

Führe den Befehl auf dem Docker-Host aus. Ersetze `TRAEFIK_CONTAINER`
durch den Namen oder die ID des Traefik-Containers.

```sh
docker inspect --type container --format '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' TRAEFIK_CONTAINER
```

Wähle aus der Ausgabe das gemeinsame Netzwerk für den Docker-Provider.
`proxy_net` ist die interne Netzwerkkennung in der Compose-Datei.
Setze `TRAEFIK_NETWORK` auf den tatsächlichen Namen des bestehenden externen
Docker-Netzwerks. Compose verwendet diesen Namen für die Netzwerkzuordnung,
und das Traefik-Label verweist auf dasselbe Netzwerk.

## Bindung an die Tandoor-Installation

Verwende ein Bridge-Volume für genau eine Tandoor-Installation. Erzeuge dafür
einmalig eine zufällige UUIDv4, zum Beispiel auf einem Administrationsrechner:

- Linux: `cat /proc/sys/kernel/random/uuid`
- Windows PowerShell: `[guid]::NewGuid().ToString()`
- Python (optional): `python -c "import uuid; print(uuid.uuid4())"`

Python muss für die Installation auf dem Host nicht installiert sein. Das
Container-Image enthält Python für Befehle im Container. Setze
`TANDOOR_INSTANCE_ID` in `.env` und sichere die UUID zusammen mit der
Konfiguration und den passenden Backups. Die Administration vergibt die UUID
als Kennung der Bereitstellung.

Bei einem leeren Volume speichert die Bridge die exakte `TANDOOR_URL` und
UUID verschlüsselt. Bei einem bestehenden Volume mit Speicherversion 5
verweigert sie den Start bis zur ausdrücklichen Übernahme durch die
Administration. Fehlt die Bindung, ist sie beschädigt oder stimmt sie nicht
überein, greifen Webanwendung und Worker nicht auf die Verbindungen zu.
Numerische Tandoor-Benutzer-IDs führen zu keiner automatischen Neuzuordnung.

### Bestehendes Volume der Speicherversion 5 übernehmen

1. Stoppe die Bridge und pausiere automatische Neustarts oder Bereitstellungen
   während der Wartung. Sichere das vollständige gestoppte Bridge-Volume
   einschließlich Originalschlüssel und SQLite-Nebendateien. Bewahre das
   passende Tandoor-Backup und die Bereitstellungskonfiguration auf.
   [Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback)
2. Prüfe anhand der bisherigen Bereitstellung und der Backup-Dokumentation,
   dass das Volume zur ursprünglichen Tandoor-Datenbank unter exakt dieser
   Adresse gehört. Eine übereinstimmende Domain, Benutzer-ID oder ein
   TLS-Zertifikat reicht dafür nicht aus. Bei unklarer Herkunft oder
   unpassenden Backups bleibt die Bridge gestoppt. Verwende dann ein nachweislich
   zusammengehörendes Backup-Paar oder ein neues leeres Volume.
3. Setze die ursprüngliche `TANDOOR_URL` und die UUID in `.env`. Verwende das
   neue Image, das bisherige Compose-Projekt und das bisherige Volume:

   ```sh
   docker compose stop tandoor_bring
   docker compose run --rm --no-deps tandoor_bring python -m selfservice --adopt-tandoor-instance
   docker compose up -d
   ```

   Stoppe bei Portainer den Bridge-Dienst und führe denselben Befehl in einem
   einmaligen Container aus. Verwende das neue Image, dasselbe Volume unter
   `/data`, dieselben Umgebungsvariablen und UID 10001. Starte die Bridge erst
   nach erfolgreicher Übernahme. Der Befehl greift nicht auf das Netzwerk zu.
   Er speichert die Bindung atomar und erhält verschlüsselte Datensätze,
   Zuordnungen, UUIDs und ausstehende Schreibvorgänge. Mit derselben
   Kombination kann er sicher erneut ausgeführt werden.

### Domainwechsel, Wiederherstellung und Ersatz

- **Neustart oder Upgrade der ursprünglichen Datenbank.** Behalte Bindung und
  Bridge-Volume. Zur Wiederherstellung gehören die passenden Backups von Tandoor
  und Bridge, der ursprüngliche Bridge-Schlüssel und exakt dieselbe
  Konfiguration. Ein lokales Restore macht externe Schreibvorgänge nicht rückgängig.
- **Domainwechsel.** Behalte die ursprüngliche HTTPS-Adresse für die Bridge
  als zusätzliche Adresse bei. Leite dort Tandoor und `/bring-sync/` an die
  geprüfte ursprüngliche Installation weiter. Zertifikat und Session-Cookie
  müssen für diese gemeinsame Adresse gültig sein. Nutzer melden sich für
  die Bridge dort an. Kannst du die alte Adresse nicht beibehalten, lasse das
  alte Volume offline. Ein direktes Umschreiben der URL wird nicht unterstützt,
  da Besitzreservierungen und ältere Artikel-UUIDs von ihr abhängen. Prüfe
  vorhandene Bring!-Listen vor dem Verbinden eines neuen Volumes auf
  mögliche Duplikate.
- **Neue oder neu initialisierte Tandoor-Datenbank, auch unter derselben
  Domain.** Stoppe die Bridge vor der Umstellung. Verwende eine neue UUID und
  ein neues leeres Bridge-Volume. Das alte Paar bleibt offline. Behandle
  Backups mit unklarer Herkunft oder unterschiedlichen Ständen bis zur
  Klärung wie eine andere Installation.
- **Rollback.** Die vorherige Anwendungsversion lehnt ein übernommenes
  Volume ab. Stelle gemeinsam das vor der Übernahme erstellte Volume-Backup,
  die ursprüngliche Konfiguration und das kompatible Image wieder her. Prüfe
  externe Listen und ausstehende Vorgänge, falls seit dem Backup synchronisiert
  wurde, bevor du den Worker wieder startest.

Tandoor 2.7.2 stellt über die unterstützte API keine dokumentierte, stabile
Datenbankkennung bereit. Die Bridge kann einen Austausch unter derselben
Domain nicht zuverlässig erkennen, wenn UUID und Konfiguration beibehalten
werden. Stoppe die Bridge vor einem solchen Wechsel und verwende das Verfahren
für eine neue Installation.

## Zugriff auf private Images

Bei einem verfügbaren öffentlichen Image entfällt dieser Schritt.

Für private Images benötigst du ein GitHub-Konto mit Paket-Leserechten und ein klassisches Personal Access Token mit `read:packages`.

- Compose: Führe `docker login ghcr.io --username DEIN_GITHUB_NAME` aus und gib das Token bei der Passwortabfrage ein.
- Portainer: [Füge eine Custom Registry hinzu](https://docs.portainer.io/admin/registries/add/custom) für `ghcr.io`, aktiviere die Authentifizierung und verwende deinen GitHub-Namen und das Token. Gib die Registry für die Zielumgebung frei und wähle sie für den Stack aus, falls Portainer danach fragt.

Registry-Zugangsdaten gehören nicht in die `.env` oder Compose-Datei. [GHCR-Anmeldung](https://docs.github.com/de/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-to-the-container-registry)

## Docker Compose

Lege beide Dateien in einen Ordner. Wenn du `compose-traefik.yaml` verwendest, speichere sie als `docker-compose.yml`. Führe dort aus:

```sh
docker compose config --quiet &&
  docker compose pull &&
  docker compose up -d &&
  docker compose ps
```

## Portainer

1. Öffne in der Docker-Standalone-Umgebung **Stacks → Add stack → Upload**.
2. Wähle einen Stack-Namen, den du bei Updates beibehältst, und lade die ausgewählte Compose-Datei hoch.
3. Wähle unter **Environment variables** die Option **Load variables from .env file**, lade deine bearbeitete `.env` hoch und starte den Stack.

[Portainer-Anleitung für Stacks (Englisch)](https://docs.portainer.io/user/docker/stacks/add)

## Ersteinrichtung und Updates

Sobald die Proxy-Route eingerichtet und der Container gesund ist, melde dich bei Tandoor an und öffne `/bring-sync/` auf derselben HTTPS-Adresse. Folge der [Benutzeranleitung](USER_GUIDE.de.md) und beginne mit Testlisten. Gib Tandoor-API-Tokens und Bring!-Zugangsdaten nur im angemeldeten Einrichtungsassistenten ein.

Behalte bei Updates den Compose-Projekt- bzw. Portainer-Stack-Namen und das Volume `bridge_data` bei. Stoppe vor dem Update die Bridge und sichere das gesamte Volume. Mit einem
festen Tag legst du die Version fest und kannst Updates und Rollbacks gezielt
planen. `latest` folgt dem neuesten freigegebenen öffentlichen Release,
einschließlich Betas. Lade das gewählte Image und stelle den Container erneut
bereit, damit das Update tatsächlich läuft.

[Updates und Rollback](MAINTENANCE.de.md) · [Fehlersuche](TROUBLESHOOTING.de.md) · [Optionale Quellcode-Builds](DEVELOPMENT.de.md#optional-source-builds)
