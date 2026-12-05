# Wartung

[English](MAINTENANCE.md) · **Deutsch**

## Aktualisieren

1. Lies die [Versionshinweise](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases), wähle einen [verfügbaren Image-Tag](INSTALL.de.md#image-und-kompatibilität) und notiere das bisherige Image, das Compose-Projekt oder den Portainer-Stack, die Konfiguration und den tatsächlich unter `/data` eingehängten Speicher.
2. Stoppe die Bridge und erstelle eine vollständige Sicherung. Behalte Projekt- oder Stack-Namen, Volume, `TANDOOR_URL` und `TANDOOR_INSTANCE_ID` bei.
3. Setze `IMAGE_TAG` in der `.env` oder in den Stack-Variablen. Führe `docker compose pull && docker compose up -d` mit den üblichen Projekt- und Dateioptionen aus. Aktualisiere in Portainer denselben Stack mit **Re-pull image and redeploy**. Lade das Image auch dann neu, wenn der Tag `latest` bleibt.
4. Prüfe das eingebundene Volume, die angezeigte Version, den Containerstatus, die vorhandenen Verbindungen und die letzten Aktivitäten. Im Backend prüft `/health` den Webdienst und `/health/worker` den Fortschritt des Abgleichs. Mit dem Standardpfad des Proxys stellst du den URLs `/bring-sync` voran. Fehler bei Tandoor oder Bring! kannst du in den Abgleichaktivitäten sehen, selbst wenn beide Prüfungen erfolgreich sind.

## Sicherung und Rollback

Stoppe die Bridge mit `docker compose stop` oder in Portainer und verhindere einen Neustart während der Sicherung. Sichere das gesamte Volume unter `/data`, einschließlich `vault.key`, SQLite-Datenbank und zugehöriger Begleitdateien. Erhalte Eigentümer und Dateirechte. Sichere die exakte Konfiguration einschließlich Proxy-Einstellungen und Installations-UUID sowie den Image-Digest oder einen Image-Export. Bewahre die passende Tandoor-Sicherung auf. Schütze Kopien außerhalb des Hosts, denn der Schlüssel kann die Zugangsdaten entschlüsseln.

### Benanntes Docker-Volume sichern

Ermittle auf dem Docker-Host den Namen des gestoppten Bridge-Containers. Ersetze den Platzhalter und prüfe, ob der Status `exited` lautet und das angezeigte Volume das richtige ist. Bei einem Bind Mount sicherst du das gesamte eingebundene Verzeichnis einschließlich Eigentümern und Dateirechten.

```sh
bridge_container=replace-with-container-name
docker inspect --format '{{.State.Status}}' "$bridge_container"
bridge_volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$bridge_container")
docker volume inspect "$bridge_volume"
```

```sh
umask 077
backup=$(mktemp ./bridge-data.XXXXXXXX.tar) &&
  docker run --rm --network none \
    --mount "type=volume,src=$bridge_volume,dst=/data,readonly" \
    busybox:1.37 tar -C /data -cpf - . > "$backup" &&
  tar -tvf "$backup"
```

Verwende das Archiv nur, wenn die Befehle erfolgreich waren und es Schlüssel und Datenbank enthält. Teste die Wiederherstellung in einem separaten Volume. Um das genaue Image lokal zu behalten, gib ihm einen eindeutigen lokalen Tag und exportiere es.

```sh
image_id=$(docker inspect --format '{{.Image}}' "$bridge_container") &&
  docker image tag "$image_id" tandoor-bring-sync:rollback-backup &&
  docker image save -o bridge-rollback-image.tar tandoor-bring-sync:rollback-backup
```

### Wiederherstellen oder zurückrollen

1. Lass die Bridge gestoppt. Wähle einen unbenutzten Volume-Namen und das geprüfte Archiv der passenden Installation. Entpacke es in das neue Volume. Falls das fehlschlägt, beginne mit einem anderen leeren Volume.

   ```sh
   restore_volume=tandoor-bring-restore
   backup=./replace-with-verified-backup.tar
   if [ -r "$backup" ] && ! docker volume inspect "$restore_volume" >/dev/null 2>&1; then
     docker volume create "$restore_volume" &&
       docker run --rm -i --network none \
         --mount "type=volume,src=$restore_volume,dst=/data" \
         busybox:1.37 tar -C /data -xpf - < "$backup"
   else
     printf '%s\n' 'Prüfe den Archivpfad und wähle einen unbenutzten Volume-Namen.' >&2
   fi
   ```

2. Prüfe die wiederhergestellten Dateien und Rechte. Verwende zur Sicherung passende Einstellungen und ein kompatibles Image. Beim Rollback brauchst du die Sicherung vor dem Update und das damalige Image. Stelle das Image auf den Registry-Digest um oder lade es mit `docker image load -i bridge-rollback-image.tar` und verwende `image: tandoor-bring-sync:rollback-backup`. Verwende beim späteren Start des geladenen Images `docker compose up -d --pull never` oder in Portainer ohne erneutes Herunterladen.
3. Verweise im bestehenden Compose-Projekt oder Stack mit dem Volume-Eintrag auf oberster Ebene auf das wiederhergestellte Volume. Halte das bisherige Volume offline vor, bis die Wiederherstellung geprüft ist.

   ```yaml
   volumes:
     bridge_data:
       external: true
       name: tandoor-bring-restore
   ```

4. Prüfe vor dem Start in beiden Diensten, was sich seit der Sicherung geändert hat, und kläre nachvollziehbare Abweichungen. Eine lokale Wiederherstellung macht Änderungen in Tandoor und Bring! nicht rückgängig. Sie kann frühere Zugangsdaten oder noch offene Vorgänge wiederherstellen. Prüfe nach dem Start Volume, Zustand und Abgleichaktivitäten. Betreibe nur eine Instanz und vermeide `docker compose down -v`, da der Befehl das Daten-Volume löschen kann.

## Domainwechsel und Austausch von Tandoor

- **Dieselbe Installation:** Behalte die exakte HTTPS-Adresse, UUID und das Volume bei. Verwende bei einer gemeinsamen Wiederherstellung von Tandoor und Bridge geprüfte, zusammengehörige Sicherungen.
- **Neue Domain:** Behalte die ursprüngliche HTTPS-Adresse als erreichbaren Alias für Tandoor und Bridge bei. Sie braucht ein gültiges Zertifikat und funktionierende Sitzungscookies. Melde dich dort an, um die Bridge zu verwenden. Kannst du die Adresse nicht beibehalten, lege das bisherige Volume still und verwende ein neues Volume mit neuer UUID. Prüfe vorhandene Bring!-Listen auf mögliche Duplikate.
- **Andere oder neu initialisierte Tandoor-Datenbank, auch unter derselben Adresse:** Stoppe die Bridge vor dem Wechsel. Nutze eine neue UUID und ein leeres Volume. Halte das bisherige Paar offline. Behandle Sicherungen mit unklarer Herkunft oder unpassende Sicherungen wie eine andere Installation.
