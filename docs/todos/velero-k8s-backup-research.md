# Research: Velero for backups on Kubernetes (later)

**Status:** not started. Compose installations use the nightly `backup` service
(`infra/backup/`); this is for a possible Kubernetes deployment.

## Starting view (from general knowledge, not yet verified or tested)

| Need | Velero on its own |
|---|---|
| Rebuild a lost cluster: manifests, Secrets, files on volumes | Yes |
| Postgres | Only with care |
| Undo a bad change for one organization | No, restores whole volumes or namespaces |
| A database hosted outside the cluster | No |
| Proof that the database loads | No, needs our own restore tests |

Likely shape: Velero for objects, Secrets and files; nightly per-database
`pg_dump` as a CronJob for Postgres and single-organization restores.

## To find out
- How to get a consistent Postgres copy: atomic CSI volume snapshot, a
  pre-backup hook running `pg_dump`, or an operator such as CloudNativePG (which
  also gives point-in-time recovery).
- What Velero encrypts. The encryption master key would sit in the same bucket as
  the data; check bucket encryption, access limits and the default volume-backup
  repository password.
- Whether bucket versioning without delete-version rights works with Velero's
  expiry.
- How failures and missed runs are alerted.
- Reuse of `infra/backup/yfw_backup.py`: its source paths assume the Compose
  layout (`/source/project/...`) and would need to map to volume mounts.
- Whether a restore drill into a scratch namespace can be automated.

Reference: https://velero.io/docs/
