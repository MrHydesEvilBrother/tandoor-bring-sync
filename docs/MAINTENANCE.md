# Updates, backups and rollback

**English** · [Deutsch](MAINTENANCE.de.md)

<a name="english"></a>

<a name="clean-installation-for-020-beta7"></a>

## Storage formats and upgrades

When moving from an older storage format (before the private beta.7), keep the old image, configuration and stopped
data volume for rollback. Mount a **new, empty volume** at `/data` for the current image and
set up the connections again. Startup rejects earlier storage without importing
it. Both shopping services keep their existing items. Use clean or disposable
Bring! lists when reconnecting test items, since the new installation has no
mappings to items created by the old bridge. Run only one bridge against a given
set of lists.

For compatible updates within the same storage format, retain the existing volume after backup. Check the notes for the selected release.

Before upgrading an existing version 5 volume to version 6, follow the
[offline instance adoption procedure](INSTALL.md#adopt-an-existing-version-5-volume).
Keep the exact origin and installation UUID with the matching bridge and Tandoor backups.

## Choose an image and update deliberately

Use a fixed tag available in GHCR for predictable upgrades. Use the operator's exact tag for a private test. A GitHub source release can
exist before its image is published. If available, `beta` tracks published
prereleases and `latest` tracks published stable releases. Rolling tags move
without updating an existing container. [GHCR tags and availability](GHCR.md#tags-and-availability)

1. Record the current tag and image digest or save the old local image. Keep the
   Compose/stack settings and actual mounted volume name. Stop the bridge and
   take the backup below.
2. For an upgrade from format 5 to 6, use the [offline adoption steps](INSTALL.md#adopt-an-existing-version-5-volume) for the image change and startup. For a compatible update, change `IMAGE_TAG` in `.env` or in the existing Portainer stack variables.
   To refresh a rolling tag, explicitly pull it again. With Compose, use the
   same project and files and run `docker compose pull && docker compose up -d`.
   In Portainer, update the same stack and enable **Re-pull image and redeploy**.
3. Verify the mounted volume, health, displayed version and existing connections.

## Web liveness and worker progress

The built-in Docker and Compose probe uses `GET /health`. It returns HTTP
200 with `ok` when the web service responds. Keep automatic restart policies
tied to process liveness.

For monitoring synchronization, use `GET /health/worker` on the backend or
`/bring-sync/health/worker` through the default proxy route. These responses
are anonymous, uncached and contain a fixed word. They include zero connection
details.

| HTTP | Body | Meaning |
| --- | --- | --- |
| 200 | `ok` | The scheduler has completed a pass and is making progress or sleeping between passes. |
| 503 | `starting` | The worker is in its first pass. |
| 503 | `stalled` | The active worker has made no scheduler progress for 60 seconds, or an idle worker has missed its next pass by more than 15 seconds. |
| 503 | `unavailable` | The worker hit a local storage or instance-binding error. |
| 503 | `stopped` | The worker task has exited. |

An ordinary Tandoor or Bring! error can coexist with healthy scheduler progress.
Check connection activity for synchronization failures. A blocked process or
event loop can prevent both probes from answering. Treat worker health as a
monitoring signal. Restarting on ordinary upstream errors delays recovery.

The worker is serial. A visit has up to 45 seconds including lock waits and up
to 240 upstream requests. Each pass has up to 24 visits or 180 seconds, followed
by a 60-second pause. Scheduling resumes after the last connection given a slot.
An interrupted visit can spend an additional 250 ms on the local failure
transaction. These are cooperative limits. Synchronous disk or process stalls
can delay the deadline handler. Large catalogs and outages can increase the
interval between visits.

HTTP reads request identity encoding and reject compressed responses before
decompression. The maximum response body is 2 MiB, with 64 KiB for Tandoor
identity and 256 KiB for Tandoor detail and successful write responses.
Collections are checked before use, with up to 999 Tandoor entries, 2,000
lists per service and 5,000 active plus recent Bring! items per list. A size or
quantity error aborts the affected read as a whole.

## Backup and rollback

While the bridge is stopped (`docker compose stop` or stop the service in
Portainer), back up the **entire** volume mounted at `/data`. This includes the
original `vault.key`, encrypted SQLite data and any WAL/SHM files. Preserve
ownership and file modes. Store the backup securely off-host and verify it can
be restored. The key can decrypt the stored credentials. The container runs as
UID/GID `10001:10001`; a bind mount needs a private directory with matching
ownership. [Storage format and rollback limits](CONNECTION_STORAGE.md#backup-update-and-rollback)

For rollback, stop the new container. Restore the complete matching pre-upgrade
volume together with its old image and configuration. Old images may reject
newer storage, and a local restore cannot undo remote shopping-list changes.
Check both lists before restarting the older instance.

Renewal replaces the active credential values. The first startup after upgrade
also removes obsolete credentials from historical superseded rows in one
transaction. Older complete backups can still decrypt their former credentials
with the original key. A backup taken after the change can also contain old
ciphertext in SQLite pages or sidecars. Protect both kinds of backups. Stop the
service and inspect the recovered connection and operation history before
resuming a restored volume. A rollback can reintroduce earlier credentials or
an earlier view of pending writes. Revoke obsolete Tandoor tokens and change
obsolete Bring! passwords in their respective services when they must stop working.

### Create a backup with Docker

1. Record the stack settings and image. On the Docker host, run `docker ps`
   or copy the container name from Portainer. Stop the bridge. The commands
   below read the actual volume name from the **stopped** container. Replace
   `replace-with-container-name`.

   ```sh
   bridge_container=replace-with-container-name
   docker inspect --format '{{.State.Status}}' "$bridge_container"
   bridge_volume=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$bridge_container")
   docker volume inspect "$bridge_volume"
   ```

2. Continue only if the status is `exited` and the displayed volume belongs to
   your installation. These commands apply to Docker named volumes. For a
   bind mount, back up the entire host directory with a tool that preserves
   owners and permissions.

   ```sh
   umask 077
   backup=$(mktemp ./bridge-data.XXXXXXXX.tar)
   docker run --rm --network none \
     --mount "type=volume,src=$bridge_volume,dst=/data,readonly" \
     busybox:1.37 tar -C /data -cpf - . > "$backup" &&
     tar -tvf "$backup" &&
     printf '%s\n' "$backup"
   ```

3. Check for successful completion and inspect the archive for the key,
   database and any sidecar files. Test restoring into a separate volume and
   keep a protected off-host copy. A failed run can leave an incomplete file.

### Keep an exact copy of the old image

A digest identifies the exact image manifest even if a tag moves. Keep that
digest if the registry will retain it, or export the running image before
the update. Run this in the same shell as the backup commands. Choose a
unique local tag if you manage multiple installations.

```sh
bridge_image_id=$(docker inspect --format '{{.Image}}' "$bridge_container")
docker image tag "$bridge_image_id" tandoor-bring-sync:rollback-backup &&
  docker image save -o bridge-rollback-image.tar tandoor-bring-sync:rollback-backup
```

### Restore a backup into a separate volume

1. Keep the bridge stopped. Choose a **new**, unused volume name. Set `backup`
   to the path of the matching verified archive. Run this on the Docker host.

   ```sh
   restore_volume=tandoor-bring-restore
   backup=./replace-with-verified-backup.tar
   if [ -r "$backup" ] && ! docker volume inspect "$restore_volume" >/dev/null 2>&1; then
     docker volume create "$restore_volume" &&
       docker run --rm --interactive --network none \
         --mount "type=volume,src=$restore_volume,dst=/data" \
         busybox:1.37 tar -C /data -xpf - < "$backup"
   else
     printf '%s\n' 'Check the backup path and use a new volume name.' >&2
   fi
   ```

2. Check the restored files and permissions. If the command fails, retry
   with a new empty volume. Keep the previous data volume available.
3. Prepare the matching configuration and image. Change the top-level volume
   definition in the **existing** Compose project or Portainer stack as shown,
   using the actual restore volume name. Check the image, configured volume
   and state of both lists before starting the bridge. For a registry digest,
   set the service's `image:` to the repository name with `@sha256:…` and pull
   that digest. For an exported image, use
   `docker image load -i bridge-rollback-image.tar` and set the service's
   `image:` to `tandoor-bring-sync:rollback-backup` in the local Compose file
   or stack. Start with `docker compose up -d --pull never` or deploy in
   Portainer without re-pulling. Then verify the mounted volume, container
   health and existing connections.

   ```yaml
   volumes:
     bridge_data:
       external: true
       name: tandoor-bring-restore
   ```

## Move an existing installation to the prebuilt image

Keep the actual Compose project or Portainer stack name, `tandoor_bring` service,
`bridge_data` volume and any external volume or network bindings. The default
volume name is `<project-or-stack>_bridge_data`. Check the actual mount first.
When moving directories, use `--project-name EXISTING_PROJECT` with the recorded
name to keep Compose on the existing volume.

If your current installation uses the older `compose.yaml` filename, it can keep
using it locally. When adopting `docker-compose.yml`, replace the old file in the
same directory and update any `-f` or `COMPOSE_FILE` settings or Portainer file path.
Keep only your chosen Compose file in a fresh install directory.

After stopping and backing up, select a published, approved tag. Use
`docker-compose.yml` for the generic install or `compose-traefik.yaml` for
Traefik. Local development can use `compose-build.yaml`.

For an older Git-based Portainer stack that used the former base and build or
image overlay:

1. Record the existing stack configuration, reviewed Git revision, image,
   network and actual mounted volume. Preserve the old image and full backup.
   If the new image is not available yet, stay on the old reviewed revision.
2. Update the existing stack's Compose path to `compose-traefik.yaml` and
   remove the former overlay from **Additional paths**. Keep the stack and
   service names, existing volume binding and Traefik settings. Keep the
   original key and data. If using a private image, configure Portainer's
   registry access as described in [installation](INSTALL.md#private-image-access).
3. Set `IMAGE_TAG` to the approved tag, deploy the same stack and verify
   the mounted volume, health, version, connections and archives. Do not
   run the old and new instances together. If needed, restore the matching
   old configuration, image and complete backup as described above.

Run one bridge instance per volume and avoid duplicate synchronizers. Do not
use `docker compose down -v`.
[Source-build methods](DEVELOPMENT.md#optional-source-builds)

<a name="deutsch"></a>

[Deutsche Fassung](MAINTENANCE.de.md)

<a name="image-auswählen-und-bewusst-aktualisieren"></a>

[Image auswählen und bewusst aktualisieren](MAINTENANCE.de.md#image-auswählen-und-bewusst-aktualisieren)

<a name="sicherung-und-rollback"></a>

[Sicherung und Rollback](MAINTENANCE.de.md#sicherung-und-rollback)

<a name="bestehende-installation-auf-das-vorgebaute-image-umstellen"></a>

[Bestehende Installation umstellen](MAINTENANCE.de.md#bestehende-installation-auf-das-vorgebaute-image-umstellen)
