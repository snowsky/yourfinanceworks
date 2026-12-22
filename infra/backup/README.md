# Nightly off-server backup

Every night the `backup` service copies, encrypted, to a place off the server:
every database, the app's files (attachments, reports, logos, installed
plugins) and the secrets needed to read them (`.env`, `api/.env`, encryption and
licence keys). It keeps 7 daily, 4 weekly and 6 monthly copies.

**Not copied:** sidecar plugins with their own database, and files held in the
app's cloud storage bucket (turn on versioning there). Search and queue data are
rebuilt.

## Set up

1. Create a bucket used only for backups. Turn on **versioning**. Give its
   credentials `s3:ListBucket`, `s3:GetBucketLocation`, `s3:GetObject`,
   `s3:PutObject` and `s3:DeleteObject`, but **not** `s3:DeleteObjectVersion`,
   and add a lifecycle rule that expires old versions after 30 days. A broken-into
   server then cannot erase your history; you have 30 days to notice.
2. Create a check with a monitoring service that alerts when it is **not** pinged
   for a day (the URL it gives you is `BACKUP_PING_URL`).
3. Add to the `.env` in the project root (not `api/.env`, which the app reads):

   ```bash
   BACKUP_REPOSITORY=s3:s3.<region>.amazonaws.com/<backup-bucket>
   BACKUP_PASSWORD='<long random password>'
   BACKUP_AWS_ACCESS_KEY_ID=<key for the backup bucket only>
   BACKUP_AWS_SECRET_ACCESS_KEY=<its secret>
   BACKUP_PING_URL=<monitoring URL>
   BACKUP_TIME=02:00   # optional, UTC
   ```

4. **Store the password and bucket keys somewhere off this server.** Without the
   password the backups cannot be opened.
5. `docker compose up -d --build backup`

## Check it

```bash
docker compose logs backup
docker compose exec backup python3 /opt/yfw/yfw_backup.py run      # back up now
docker compose exec backup python3 /opt/yfw/yfw_backup.py verify   # load the latest dumps into scratch databases
```

The container is `unhealthy` when the last good backup is older than 36 hours,
or while backup is paused after a restore.

To run `restic` by hand: `docker compose exec backup restic snapshots`.

**Also not copied:** a Google Cloud credentials file (`GCP_CREDENTIALS_PATH`)
and exports written outside the project (`EXPORT_LOCAL_ROOT`).

## Restore onto a new server

1. Clone the repository. To use the same app version, read `commit` from the
   backup's manifest after step 2:
   `docker compose run --rm --build --entrypoint restic restore dump latest /state/staging/manifest.json`,
   then check that commit out (with the quay images, use the matching image tag).
2. Put the `BACKUP_*` lines in the project-root `.env`, and create an empty
   `api/.env`.
3. If the stack is running, stop it, **including backup**: `docker compose stop`.
4. `docker compose run --rm --build restore`. It starts only the database, and
   refuses to overwrite existing organization databases unless given
   `--overwrite`. That replaces the databases with the backup's and **removes
   organization databases created since**. Installed plugins are replaced by those in the backup; other
   files added since the backup are left in place. If it fails part way, fix the cause and run it again with
   `--overwrite`.
5. `docker compose up -d`
6. `docker compose exec api python scripts/reindex_search_data.py`

A restored server has the original's backup settings, so **backup stays paused
on it**. Only when it has replaced the original:
`docker compose exec backup python3 /opt/yfw/yfw_backup.py resume`.
For a practice restore, never resume, and use a separate machine or a separate
Compose project so the live containers are untouched.

`--snapshot <id>` restores an older copy.

## If someone deleted or damaged the backups

With versioning on, the old object versions are still in the bucket for 30
days. From a clean machine, with credentials allowed to manage versions, remove
the delete markers (or restore the bucket to a point before the attack), then
run `restic check`. Change the server's bucket keys first.
