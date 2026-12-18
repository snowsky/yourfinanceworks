# Rebuild ideas from removed code

The December 2026 component review removed a lot of code that never ran,
was never shown in the app, or only pretended to work. Some of it pointed at
features worth having. They are listed here so they can be **rebuilt properly**
on top of the parts that work today. Don't restore the old code: it was
removed because it didn't work, and each entry says why.

Old versions stay in git history and can be used for reference, for example
`git show <commit>^:<path>`.

---

## Reporting

### Scheduled reports
Run a saved report template on a schedule and email the result.

- **Removed:** domain 6 cleanup PR (scheduler, `scheduled_report_service`,
  `/reports/scheduled` endpoints, the ScheduledReports screens). The
  `scheduled_reports` table and model are still there.
- **Why it was removed:** the scheduler was never started, and the design had
  no notion of which organization a job belonged to.
- **Rebuild requirements:**
  - A job runs inside its own organization's context and database.
  - Only one API replica runs a job: a Redis lock or a `SELECT … FOR UPDATE
    SKIP LOCKED` claim on the job row.
  - Reuse `ReportService.generate_report` and write a `report_history` row, so
    results show under Reports → History.
  - Only members of the organization can receive the email, and the sender
    can't add arbitrary addresses.
  - Respect the "own expenses only" restriction and the reports permission of
    the user who owns the schedule.
  - Add a UI for create, pause and delete schedules, and show the next run time.

### Share a generated report
Send someone a link to a generated report file.

- **Removed:** `ReportSharing` screen (domain 6 cleanup PR). The share link
  was a random string the client made up; the server never stored it.
- **Rebuild:** reuse the existing record share links (`share_tokens`: expiry,
  password, one-time links, rate limit), adding a `report` record type that
  serves the history file.

### Re-run a report with the same filters
- **Removed:** `ReportRegeneration` screen. It showed a random report number
  instead of a new report.
- **Rebuild:** small. Add a "Run again" action on a History row that sends the
  stored `parameters` to `POST /reports/generate`, then downloads the result
  with `downloadReportWhenReady`.

---

## Encryption and keys

### Encryption key rotation
- **Removed:** #559 (`key_rotation_service.py`). It reported success without
  re-encrypting anything; rotation now refuses outright.
- **Rebuild requirements:**
  - Versioned keys per organization: ciphertext records its key version, and
    old versions stay readable until data is re-encrypted.
  - A resumable background re-encryption job, with progress and a final
    verification pass that decrypts every value.
  - A tested rollback path, and a backup taken before the job starts.

### External key storage (AWS KMS, Azure Key Vault, HashiCorp Vault)
- **Removed:** #559 (unused key-vault provider methods). The service refuses to
  start with these providers configured, because organization keys were never
  stored in them.
- **Rebuild:** store each organization's data key wrapped by the vault's key,
  cache unwrapped keys briefly in memory, and add a migration from local keys.

### Encrypted backups and restore
- **Removed:** #559 (`encrypted_backup_service.py`, backup/recovery runbooks
  describing scripts that didn't exist).
- **Rebuild:** a real backup job covering organization databases, the master
  database and the master key, stored separately. Add a restore script and a
  restore drill that is actually run. `docs/technical-notes/encryption_operations.md`
  describes what has to be backed up together.

### GDPR erasure ("right to be forgotten")
- **Removed:** #559 (compliance service). Its erasure handler deleted nothing.
- **Rebuild:** a per-person export and erase (or anonymize) across invoices,
  expenses, clients, audit logs and attachments. Keep what the law requires
  (for example financial records) and record what was kept and why.

### Searchable encrypted fields
Encrypted columns can't be searched or filtered today (vendor search, email
filters, duplicate checks). Needs a blind-index design: a keyed hash column per
searchable field. This is already tracked as an epic; listed here for
completeness.

---

## Approvals

### Approval reminders and escalation
- **Removed:** #549 (`scripts/run_approval_notifications.py`). Its import
  always failed, so it never ran.
- **Rebuild requirements:**
  - Run from the existing reminder background service, not a separate script.
  - Remind approvers about approvals pending longer than N days (N set per
    organization), then escalate to the approver's delegate or an admin.
  - Send each reminder only once per period, with a watermark column.

---

## Files and storage

### Moving attachments between storage providers
- **Removed:** #554 (`attachment_migration_service.py`, the `/cloud-storage`
  admin endpoints). Never reachable from the app.
- **Rebuild:** a resumable admin job that copies an organization's files from
  local disk to S3, Azure or GCS (or between providers), verifies checksums,
  then switches the organization's storage setting.

### Storage cost and disaster-recovery reporting
- **Removed:** #554 (`storage_cost_optimizer.py`, provider disaster-recovery
  modules). They returned made-up numbers.
- **Rebuild (low priority):** show real usage per organization from the
  provider's own metrics, and document the provider's replication and backup
  settings instead of reimplementing them.

---

## Clients

### Client activity timeline
- **Removed:** #538 (timeline UI component). The `GET /clients/{id}/timeline`
  endpoint is still there.
- **Rebuild:** a timeline tab on the client page using that endpoint, with
  paging and filters by activity type.
