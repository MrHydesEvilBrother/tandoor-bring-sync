# Maintenance

**English** · [Deutsch](MAINTENANCE.de.md)

## Update

1. Check the [release notes](https://github.com/MrHydesEvilBrother/tandoor-bring-sync/releases), choose an [available image tag](INSTALL.md#image-and-compatibility) and record the old image, Compose project or Portainer stack, configuration and actual `/data` mount.
2. Stop the bridge and take a full backup. Keep the same project or stack name, volume, `TANDOOR_URL` and `TANDOOR_INSTANCE_ID`.
3. Set `IMAGE_TAG` in `.env` or the stack environment. Run `docker compose pull && docker compose up -d` with the usual project and file options. In Portainer, update the existing stack and select **Re-pull image and redeploy**. Pull explicitly even when the tag stays `latest`.
4. Verify the mounted volume, displayed version, container health, existing connections and recent activity. The backend `/health` checks the web service. `/health/worker` checks worker progress. With the default proxy path, add `/bring-sync` to those URLs. Connection activity shows upstream sync failures even when both endpoints are healthy.

## Backup and rollback

Stop the service with `docker compose stop` or in Portainer and prevent redeployment while copying data. Back up the entire `/data` volume, including `vault.key`, the SQLite database and any sidecar files. Preserve owners and permissions. Keep the exact configuration, including proxy settings, the installation UUID, and an exact image digest or local image export. Keep the corresponding Tandoor backup. Protect off-host copies because the key can decrypt the credentials.

### Back up a named Docker volume

On the Docker host, identify the stopped bridge container. Replace the placeholder and check that its status is `exited` and that the displayed volume is the expected one. For a bind mount, back up the entire mounted directory with ownership and permissions intact.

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

Use the archive only if the commands succeed and the contents include the key and database. Test a restore into a separate volume. To keep the exact image locally, use a unique local tag for the recorded image and save it.

```sh
image_id=$(docker inspect --format '{{.Image}}' "$bridge_container") &&
  docker image tag "$image_id" tandoor-bring-sync:rollback-backup &&
  docker image save -o bridge-rollback-image.tar tandoor-bring-sync:rollback-backup
```

### Restore or roll back

1. Keep the bridge stopped. Choose an unused volume name and a verified archive from the matching installation. Extract into the new volume. If extraction fails, start again with another empty volume.

   ```sh
   restore_volume=tandoor-bring-restore
   backup=./replace-with-verified-backup.tar
   if [ -r "$backup" ] && ! docker volume inspect "$restore_volume" >/dev/null 2>&1; then
     docker volume create "$restore_volume" &&
       docker run --rm -i --network none \
         --mount "type=volume,src=$restore_volume,dst=/data" \
         busybox:1.37 tar -C /data -xpf - < "$backup"
   else
     printf '%s\n' 'Check the backup path and choose an unused volume name.' >&2
   fi
   ```

2. Check the restored contents and permissions. Match the backup with its original configuration and compatible image. For rollback, use the pre-update backup and its exact image. Set the image to its registry digest, or use `docker image load -i bridge-rollback-image.tar` and set `image: tandoor-bring-sync:rollback-backup`. When ready to start the loaded image, use `docker compose up -d --pull never` or redeploy in Portainer without re-pulling.
3. In the existing Compose project or stack, point the top-level volume definition at the restored volume. Keep the previous volume offline until the restore is verified.

   ```yaml
   volumes:
     bridge_data:
       external: true
       name: tandoor-bring-restore
   ```

4. Before startup, check both services for changes made since the backup and resolve discrepancies you can verify. Restoring local data cannot undo remote changes and may restore older credentials or pending operations. After startup, verify the mount, health and connection activity. Keep a single running instance and avoid `docker compose down -v`, which can delete the data volume.

## Domain changes and Tandoor replacement

- **Same installation:** Keep its exact origin, UUID and volume. When restoring Tandoor and the bridge together, use verified matching backups.
- **New domain:** Keep the original HTTPS name as a working alias for Tandoor and the bridge, with a valid certificate and login cookies on that origin. Sign in there to use the bridge. If you cannot keep that origin, retire the volume offline and set up a new volume and UUID. Review existing Bring! lists to avoid duplicates.
- **Different or reinitialized Tandoor database, even at the same address:** Stop the bridge before switching. Use a new UUID and a new empty volume. Keep the old pair offline. Treat unverified or mismatched backups as a different installation.
