# Nightly off-server backup and full-server restore

Step 1 of 3 in rebuilding restore. Later steps, each with its own design:
2. roll one organization back to an earlier point; 3. move an organization to
another installation (replaces Settings export/import).

## Intent

If the server is lost, the operator can rebuild it on a new machine and lose at
most one day of work.

**Status:** built (#620). It replaced a `backup` Compose service that pointed at
a script missing from the repository. Still to do: the first run against a real
bucket and a practice restore from it.

## Goals
- A nightly, encrypted copy of everything needed to rebuild, stored off the server.
- A restore procedure that has actually been run.
- The operator finds out when a backup fails or stops running.
- Per-database dumps, so step 2 can restore a single organization.
- Works for any installation that uses the Compose files.

## Non-goals
- Point-in-time or minute-level recovery (nightly is enough for now).
- Restoring from the Settings page, or per-organization restore.
- Sidecar plugins with their own database servers. The run report and setup
  guide name any that are present, so nobody assumes they are covered.
- Copying the app's cloud attachment bucket. The setup guide says to turn on
  versioning there.
- Backing up search indexes, Kafka, Redis or downloaded AI models. Restore
  must rebuild search indexes (`api/scripts/reindex_search_data.py` covers every
  active organization).

## Anti-goals
- Reporting success when something was skipped or a dump failed.
- A backup whose only decryption secret lives on the lost server.
- A restore that can silently overwrite a working installation.

## Approaches
- **A. Compose `backup` service (chosen).** Part of the product and deployed
  with it. Needs its own scheduler, alerting and settings.
- **B. Host script run by cron.** Quickest, but lives outside the product; a
  rebuilt server has no backups until someone sets it up again.
- Rejected: machine snapshots (not available on bare metal, no per-organization
  restore); continuous WAL archiving (more than nightly needs).

## Design

### What is backed up
- Every non-template database, each dumped separately (`pg_dump` custom format),
  plus global roles. The list is read from the server, never hard-coded.
- Files the app writes, following its effective settings: `api/attachments`,
  `api/data` (email attachments, `STORAGE_PATH`), `api/reports`
  (`REPORT_STORAGE_ROOT`), `api/api/batch_files`, both `api/static/logos` and
  `api/core/static/logos`, and the dynamic plugin volumes.
- Secrets: the encryption master key (`MASTER_KEY_PATH`, unless `MASTER_KEY`
  is set), `api/.env`, the project-root `.env`, and the licence keys in
  `api/core/keys/*.pem`. The run fails if it cannot find the encryption key.
- A manifest: time, app commit/version, Postgres version, database list, and
  size of each item.

### How
- The `backup` service becomes long-running, runs once a night, and can also be
  run by hand. It mounts sources read-only.
- [restic](https://restic.net) provides encryption, retention and S3-compatible
  upload. Retention: 7 daily, 4 weekly, 6 monthly.
- Databases are dumped before files are copied, so a row never refers to a file
  that was uploaded before the dump but not yet copied.
- Off by default. It turns on when the repository address and password are set;
  if it is on but misconfigured, it fails loudly.

### Storage and secrets
- A bucket used only for backups, separate from the app's attachment bucket and
  with its own credentials. Turn on bucket versioning and give the credentials
  no right to delete old versions, so a compromised server cannot erase history.
  A bucket rule removes old versions after 30 days: that is the time available
  to notice an attack.
- The operator keeps the restic password and bucket credentials somewhere off
  the server. Setup instructions say this plainly. Nothing else is needed to
  restore.

### Knowing it works
- Any failed step makes the whole run fail.
- Each run records its result; the container is unhealthy if the last success
  is older than 36 hours.
- A ping URL, required when backup is on, called on success so an outside
  monitor notices silence (a dead server cannot send its own alert).
- A `verify` command restores the latest database dumps into temporary
  databases, compares the database list with the manifest, drops them, and
  reports. Weekly `restic check` of the repository.

### Restore
- A documented procedure plus a script for a fresh machine: check out the
  recorded version, fetch the snapshot, restore secrets and files, load the
  databases, start the app, rebuild search.
- Refuses to run if the target already has organization databases, unless an
  explicit overwrite flag is given.

## Done means
- A nightly run has succeeded on a real installation.
- A full restore onto an empty stack has been performed: login works, an
  encrypted field reads correctly and an attachment opens.
- A forced failure shows as unhealthy.

## Left to the builder
Scheduler mechanism, image base, script language, setting names, and how tests
exercise backup and restore. Update both Compose files and the migration guide
that documents the broken command.
