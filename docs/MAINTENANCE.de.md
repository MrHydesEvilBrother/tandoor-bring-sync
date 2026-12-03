# Updates, Sicherung und Rollback

[English](MAINTENANCE.md) · **Deutsch**

<a name="neuinstallation-für-020-beta7"></a>

## Speicherformate und Updates

Bewahre beim Wechsel von einem älteren Speicherformat (vor der privaten Beta.7) das alte Image, die Konfiguration
und das gestoppte Daten-Volume für einen Rollback auf. Hänge für das aktuelle Image ein
**neues, leeres Volume** unter `/data` ein und richte die Verbindungen erneut
ein. Der Start mit einem früheren Speicherformat wird abgelehnt. Die vorhandenen
Artikel bleiben in beiden Einkaufsdiensten. Verwende beim erneuten Verbinden
der Testartikel leere oder entbehrliche Bring!-Listen, da die neue Installation
keine Zuordnungen zu Artikeln der alten Bridge kennt. Betreibe pro Listenauswahl
nur eine Bridge.

Bei kompatiblen Updates innerhalb desselben Speicherformats behältst du das bestehende Volume nach der Sicherung bei. Prüfe die Hinweise des jeweiligen Releases.

Für den Wechsel von Speicherversion 5 auf 6 befolge zuerst die
[Offline-Übernahme](INSTALL.de.md#bestehendes-volume-der-speicherversion-5-übernehmen).
Sichere Adresse und Installations-UUID mit den passenden Bridge- und Tandoor-Backups.

## Image auswählen und bewusst aktualisieren

Verwende für planbare Updates einen veröffentlichten, festen Tag. Für einen
privaten Test bekommst du den genauen Tag vom Betreiber. Ein GitHub-Quellcode-Release
kann vor dem zugehörigen Image erscheinen. Falls verfügbar,
folgt `beta` veröffentlichten Vorabversionen und `latest` stabilen Versionen.
Ein beweglicher Tag aktualisiert laufende Container erst nach deinem Eingriff.
[Image-Tags und Verfügbarkeit](GHCR.de.md#tags-and-availability)

1. Notiere Tag und Digest des aktuellen Images oder sichere das alte lokale
   Image. Bewahre die Compose- oder Stack-Einstellungen auf und notiere das
   tatsächlich eingehängte Volume. Stoppe die Bridge und erstelle die unten
   beschriebene Sicherung.
2. Verwende beim Wechsel von Format 5 auf 6 die [Offline-Übernahme](INSTALL.de.md#bestehendes-volume-der-speicherversion-5-übernehmen) für Image-Wechsel und Start. Ändere bei einem kompatiblen Update `IMAGE_TAG` in `.env` oder in den Variablen des bestehenden Portainer-
   Stacks. Rufe auch einen beweglichen Tag ausdrücklich neu ab. Führe bei Compose
   mit demselben Projekt und denselben Dateien `docker compose pull && docker compose up -d`
   aus. Aktualisiere in Portainer denselben Stack und aktiviere
   **Re-pull image and redeploy**.
3. Prüfe das eingehängte Volume, den Containerzustand, die angezeigte Version
   und die vorhandenen Verbindungen.

## Web-Erreichbarkeit und Worker-Fortschritt

Die integrierte Docker- und Compose-Prüfung nutzt `GET /health`. Die Antwort
ist HTTP 200 mit `ok`, wenn der Webdienst antwortet. Automatische Neustarts
orientieren sich weiterhin an der Erreichbarkeit des Prozesses.

Überwache den Abgleich mit `GET /health/worker` am Backend oder
`/bring-sync/health/worker` über die Proxy-Standardroute. Beide Antworten sind
anonym, werden nicht zwischengespeichert und liefern jeweils ein festes Wort.
Sie enthalten keine Verbindungsdaten.

| HTTP | Antwort | Bedeutung |
| --- | --- | --- |
| 200 | `ok` | Der Worker hat einen Durchlauf abgeschlossen und arbeitet oder wartet auf den nächsten Durchlauf. |
| 503 | `starting` | Der Worker ist im ersten Durchlauf. |
| 503 | `stalled` | Ein aktiver Worker hat seit 60 Sekunden keinen Fortschritt gemeldet oder der nächste Durchlauf ist mehr als 15 Sekunden überfällig. |
| 503 | `unavailable` | Ein Fehler beim lokalen Speicher oder bei der Instanzbindung blockiert die Verarbeitung. |
| 503 | `stopped` | Der Worker wurde beendet. |

Ein gewöhnlicher Tandoor- oder Bring!-Fehler kann auftreten, obwohl der Worker
weiterarbeitet. Prüfe bei fehlendem Abgleich die Verbindungsaktivität. Ein
blockierter Prozess oder eine blockierte Ereignisschleife kann beide Prüfungen
am Antworten hindern. Verwende den Worker-Status zur Überwachung. Neustarts bei
vorübergehenden Fehlern der Dienste verzögern die Wiederherstellung.

Der Worker verarbeitet Verbindungen nacheinander. Pro Verbindung stehen bis
zu 45 Sekunden einschließlich Wartezeit auf Sperren und bis zu 240 Upstream-
Anfragen zur Verfügung. Pro Runde gibt es bis zu 24 Verbindungen oder 180
Sekunden, danach folgen 60 Sekunden Pause. Die nächste Runde beginnt hinter der
zuletzt berücksichtigten Verbindung. Nach einer Unterbrechung stehen für die
lokale Fehlertransaktion bis zu 250 ms zusätzlich zur Verfügung. Blockierende
Dateisystem- oder Prozessoperationen können die Zeitprüfung verzögern. Große
Kataloge und Dienststörungen können die Zeit bis zum nächsten Abgleich verlängern.

HTTP-Leseanfragen fordern unkomprimierte Daten an. Komprimierte Antworten werden
vor der Dekompression abgewiesen. Der Antwortkörper ist auf 2 MiB begrenzt,
bei Tandoor-Kontoprüfungen auf 64 KiB und bei Tandoor-Detailabfragen und
erfolgreichen Schreibantworten auf 256 KiB. Es gelten bis zu 999 Tandoor-Einträge,
2.000 Listen je Dienst und insgesamt 5.000 aktive und kürzlich erledigte
Bring!-Artikel je Liste. Bei Überschreitung wird die betroffene Antwort
vollständig verworfen.

## Sicherung und Rollback

Stoppe die Bridge (`docker compose stop` oder den Dienst in Portainer) und
sichere das **gesamte** unter `/data` eingehängte Volume. Dazu gehören der
ursprüngliche Schlüssel `vault.key`, die verschlüsselten SQLite-Daten und
vorhandene WAL/SHM-Dateien. Erhalte Besitzer und Dateirechte. Bewahre die Sicherung
geschützt außerhalb des Hosts auf und prüfe die Wiederherstellung. Der Schlüssel
kann die gespeicherten Zugangsdaten entschlüsseln. Der Container verwendet UID/GID
`10001:10001`. Ein Bind-Mount braucht ein privates Verzeichnis mit passendem
Besitzer. [Technische Speicherreferenz und Rollback-Grenzen](CONNECTION_STORAGE.de.md#backup-update-and-rollback)

Stoppe beim Rollback den neuen Container. Stelle das vollständige passende
Volume von vor dem Upgrade zusammen mit dem damaligen Image und der Konfiguration
wieder her. Ältere Images können neuere Datenformate ablehnen. Die lokale
Wiederherstellung macht Änderungen an den Einkaufslisten nicht rückgängig.
Prüfe beide Listen, bevor du die ältere Instanz startest.

Die Erneuerung ersetzt die aktiven Zugangsdaten. Beim ersten Start nach dem
Upgrade werden veraltete Zugangsdaten historischer, ersetzter Verbindungen in
einer Transaktion entfernt. Ältere vollständige Sicherungen lassen sich mit dem
Originalschlüssel entschlüsseln und können frühere Zugangsdaten enthalten. Auch
eine Sicherung nach der Änderung kann alte verschlüsselte SQLite-Seiten und
Begleitdateien enthalten. Schütze beide Arten von Sicherungen. Prüfe bei
gestopptem Dienst die wiederhergestellten Verbindungen und Schreibvorgänge,
bevor du das Volume wieder nutzt. Ein Rollback kann alte Zugangsdaten und einen
früheren Stand offener Schreibvorgänge zurückbringen. Widerrufe alte
Tandoor-Tokens und ändere alte Bring!-Passwörter beim jeweiligen Dienst, wenn
diese Zugänge unwirksam werden müssen.

### Sicherung mit Docker erstellen

1. Notiere die Stack-Einstellungen und das Image. Führe auf dem Docker-Host
   `docker ps` aus oder kopiere in Portainer den Containernamen. Stoppe die
   Bridge. Die folgenden Befehle lesen den tatsächlichen Volumenamen aus dem
   **gestoppten** Container. Ersetze `replace-with-container-name`.

   ```sh
   bridge_container=replace-with-container-name
   docker inspect --format '{{.State.Status}}' "$bridge_container"
   bridge_volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$bridge_container")
   docker volume inspect "$bridge_volume"
   ```

2. Fahre nur fort, wenn der Zustand `exited` ist und das angezeigte Volume
   deiner Installation entspricht. Die Befehle gelten für Docker-Volumes.
   Sichere bei einem Bind-Mount das gesamte Host-Verzeichnis mit einem
   Werkzeug, das Besitzer und Rechte erhält.

   ```sh
   umask 077
   backup=$(mktemp ./bridge-data.XXXXXXXX.tar)
   docker run --rm --network none \
     --mount "type=volume,src=$bridge_volume,dst=/data,readonly" \
     busybox:1.37 tar -C /data -cpf - . > "$backup" &&
     tar -tvf "$backup" &&
     printf '%s\n' "$backup"
   ```

3. Prüfe den erfolgreichen Abschluss, das Archiv mit Schlüssel, Datenbank
   und allen vorhandenen Begleitdateien sowie einen Test der Wiederherstellung
   in ein separates Volume. Verwahre das Archiv geschützt außerhalb des Hosts.
   Ein fehlgeschlagener Lauf kann eine unvollständige Datei hinterlassen.

### Exakte Kopie des alten Images aufbewahren

Ein Digest identifiziert das genaue Image-Manifest auch bei beweglichen
Tags. Bewahre den Digest auf, wenn das Image in der Registry verfügbar
bleibt, oder exportiere das bisherige Image vor dem Update. Nutze dieselbe
Shell wie bei der Sicherung. Wähle bei mehreren Installationen einen
eindeutigen lokalen Tag.

```sh
bridge_image_id=$(docker inspect --format '{{.Image}}' "$bridge_container")
docker image tag "$bridge_image_id" tandoor-bring-sync:rollback-backup &&
  docker image save -o bridge-rollback-image.tar tandoor-bring-sync:rollback-backup
```

### Sicherung in ein separates Volume einspielen

1. Lass die Bridge gestoppt. Wähle einen **neuen**, noch freien Volumenamen.
   Setze `backup` auf den Pfad der passenden, geprüften Sicherung. Führe den
   Befehl in einer Shell auf dem Docker-Host aus.

   ```sh
   restore_volume=tandoor-bring-restore
   backup=./replace-with-verified-backup.tar
   if [ -r "$backup" ] && ! docker volume inspect "$restore_volume" >/dev/null 2>&1; then
     docker volume create "$restore_volume" &&
       docker run --rm --interactive --network none \
         --mount "type=volume,src=$restore_volume,dst=/data" \
         busybox:1.37 tar -C /data -xpf - < "$backup"
   else
     printf '%s\n' 'Prüfe den Sicherungspfad und wähle einen neuen Volumenamen.' >&2
   fi
   ```

2. Prüfe die wiederhergestellten Dateien und ihre Rechte. Bei einem
   fehlgeschlagenen Versuch nutze für den nächsten Versuch ein neues
   leeres Volume. Das bisherige Datenvolume bleibt erhalten.
3. Stelle die damalige Konfiguration und das passende Image bereit. Ändere
   im **bestehenden** Compose-Projekt oder Portainer-Stack die oberste
   Volume-Definition wie unten. Setze den tatsächlichen Wiederherstellungsnamen
   ein. Prüfe das Image, die konfigurierte Volume-Zuordnung und beide Listen vor
   dem Start. Bei einem Registry-Digest setze das Dienstfeld `image:` auf
   den Image-Namen mit `@sha256:…` und rufe diesen Digest ab. Zum Laden
   einer exportierten Kopie nutze
   `docker image load -i bridge-rollback-image.tar`. Setze für diese Kopie
   in der lokalen Compose-Datei oder im Stack das Dienstfeld `image:` auf
   `tandoor-bring-sync:rollback-backup`. Starte mit
   `docker compose up -d --pull never` oder ohne erneuten Image-Abruf in
   Portainer. Prüfe anschließend das tatsächlich eingehängte Volume, den
   Containerzustand und die vorhandenen Verbindungen.

   ```yaml
   volumes:
     bridge_data:
       external: true
       name: tandoor-bring-restore
   ```

## Bestehende Installation auf das vorgebaute Image umstellen

Behalte den Compose-Projekt- oder Stack-Namen, den Dienst `tandoor_bring`, das
Volume `bridge_data` und bestehende externe Volume- oder Netzwerkzuordnungen.
Standardmäßig heißt das Volume `<projekt-oder-stack>_bridge_data`. Prüfe zuerst
das tatsächlich eingehängte Volume. Nutze beim Ordnerwechsel
`--project-name BESTEHENDES_PROJEKT` mit dem notierten Namen.

Eine bestehende Installation kann den bisherigen Dateinamen `compose.yaml`
lokal weiterverwenden. Wenn du auf `docker-compose.yml` umstellst, ersetze die alte
Datei im selben Ordner und passe `-f`, `COMPOSE_FILE` oder den Dateipfad in
Portainer an, falls du sie verwendest. Lege für Neuinstallationen nur die
gewählte Compose-Datei mit der `.env` in den neuen Ordner.

Wähle nach dem Stopp und der Sicherung einen veröffentlichten, freigegebenen
Tag. Nutze `docker-compose.yml` für die allgemeine Installation oder
`compose-traefik.yaml` für Traefik. Für lokale Entwicklung gibt es
`compose-build.yaml`.

Für ältere Git-basierte Portainer-Stacks mit der bisherigen Basis- und Build-
oder Image-Ergänzung:

1. Notiere Stack-Konfiguration, geprüften Git-Stand, Image, Netzwerk und
   tatsächlich eingehängtes Volume. Bewahre das alte Image und die vollständige
   Sicherung auf. Ist das neue Image noch nicht verfügbar, bleibe beim alten
   geprüften Git-Stand.
2. Ändere den Compose-Pfad des bestehenden Stacks auf `compose-traefik.yaml`
   und entferne die alte Ergänzung unter **Additional paths**. Behalte Stack-
   und Dienstnamen, die Volume-Zuordnung und Traefik-Einstellungen bei.
   Erhalte Originalschlüssel und Daten. Konfiguriere bei privaten Images
   den Registry-Zugriff in Portainer wie in der
   [Installation](INSTALL.de.md#zugriff-auf-private-images) beschrieben.
3. Setze `IMAGE_TAG` auf den freigegebenen Tag, starte denselben Stack und
   prüfe Volume, Health, Version, Verbindungen und Archive. Starte alte und
   neue Instanz nicht parallel. Stelle bei Bedarf die passende alte
   Konfiguration, das Image und das vollständige Backup wie oben beschrieben
   wieder her.

Betreibe nur eine Instanz pro Volume und vermeide doppelte Synchronisierer.
Verwende kein `docker compose down -v`.
[Quellcode-Builds](DEVELOPMENT.de.md#optional-source-builds)
