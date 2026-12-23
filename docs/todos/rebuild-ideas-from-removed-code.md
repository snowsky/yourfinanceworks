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

### Automatic cleanup of expired report files
- **Removed:** `report_cleanup_service.py` (domain 6 cleanup PR). It was never
  started and used a database session that isn't tied to any organization.
- **Today:** generated files are only removed when an admin calls
  `POST /reports/cleanup/expired` by hand, so report storage keeps growing.
- **Rebuild:** a periodic job (the reminder background service already loops
  over organizations) that calls `ReportHistoryService.cleanup_expired_reports()`
  inside each organization's own context.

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

### Encryption integrity check
- **Removed:** #559 (`api/core/utils/encryption_validation.py`). Its approach
  (decrypt every encrypted value and report failures) was sound, but its
  hard-coded table list had drifted from the models.
- **Rebuild:** a small ops command that finds encrypted columns by inspecting
  the SQLAlchemy models for `EncryptedColumn`/`EncryptedJSON`, decrypts each
  value per organization, and reports counts only, never values. Run it after
  upgrades, restores and key changes. The domain 5 review used a one-off
  version of this check on the dev host.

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
  paging and filters by activity type. The removed component
  (`git show ae0ada5f^:ui/src/components/clients/ClientTimeline.tsx`) was
  never shown, but it used the design system and the real endpoint, so it's a
  reasonable starting point. Check its API calls against the current response
  shape before reusing it.

---

## Workflows

### Email the client / Slack message as workflow actions
- **Removed:** the `send_client_email` and `send_slack_notification` workflow
  actions. They read the settings keys `email_provider_config` and
  `slack_webhook_config`, which nothing in the app ever wrote, so they logged a
  warning and reported success without sending anything. The Slack one also
  posted to whatever URL was stored, with redirects followed.
- **Rebuild (email):** send through the same email service as invoice emails
  (the organization's saved email settings), only for events created after the
  workflow existed, and with a per-workflow cap so turning one on can't mail
  every old overdue invoice at once. Dunning already covers overdue reminders,
  so start with "new client" or "invoice sent" emails.
- **Rebuild (Slack):** a validated incoming-webhook URL saved from the
  workflow screen (public https address only, using
  `core/utils/outbound_url.py`), no redirects, short timeout.

## Batch jobs and OCR

### Webhook when a batch job completes
- **Removed:** the batch completion worker, its monitor service, a manual test
  script and two docs. No compose file ever started the worker, so nothing
  polled for finished jobs and no completion webhook was ever sent, even though
  jobs and API clients can store a webhook URL.
- **Kept:** `core/services/webhook_notification_service.py` (validated public
  addresses only, pinned connection, no redirects), which is what a rebuild
  should send through.
- **Rebuild:** send the webhook from where a job is marked completed (the batch
  processor) instead of a separate polling process, one attempt per job
  recorded on the job row so a restart can't repeat it, retry with backoff only
  for temporary failures.

### OCR progress shown to the user
- **Removed:** the in-memory OCR notification manager. It only wrote log lines
  and nothing read them back; its three call sites did nothing visible.
  `notify_invoice_ocr_complete` (a real notification) stays.
- **Rebuild:** a progress/status field on the OCR task that the page already
  polls ("extracting text", "falling back to OCR"), rather than notifications.

## Notifications

### Approval digest, in-app channel, reminders and escalations
- **Left unfinished (not removed):** the approval notification preferences screen
  (`ui/src/components/notifications/ApprovalNotificationPreferences.tsx`) and its two
  endpoints. The screen is not mounted anywhere, and the server now refuses the values it
  can't honour (daily digest, in-app-only) so nobody can silence their approvals.
- **Why it isn't mounted:** nothing sends the daily digest (it only runs from the manual
  `/notifications/send-digest` endpoint), nothing delivers an in-app approval notification,
  and `ApprovalNotificationScheduler` (pending-approval reminders and overdue escalations)
  is never called, so the reminder/escalation switches do nothing.
- **Rebuild:** (1) a scheduled digest job, one per tenant under the per-tenant lock in
  `core/utils/advisory_lock.py`, marking what it has sent; (2) an in-app channel that writes
  to the same table the bell reads (`reminder_notifications`); (3) call the approval
  scheduler from the background loop; (4) then relax `SUPPORTED_APPROVAL_FREQUENCIES` in
  `core/routers/notifications.py`, fix the screen's `response.data` reads (the API client
  returns the body directly) and its missing translation keys, and mount it.

### Switches for events nothing sends
- **Hidden, not removed:** the settings screen only shows switches for events the backend
  sends (`ui/src/lib/notification-events.ts`). About 45 of the 63 switches (user, inventory,
  statement, reminder-created/sent, updated/deleted events, daily/weekly summaries) have no
  sender. Add the event to that list when something starts emitting it.
- **Missing the other way:** `reminder_due` and `reminder_upcoming` are sent but have no
  switch on the settings screen.

## Integrations (Slack bot, tax service)

### Slack slash-command bot
- **Removed:** `commercial/integrations/slack` (the `/slack/commands` endpoint and its command
  parser), its scripts and docs. It checked only a static legacy token, and only when one was
  configured; it was wired to organization 1; and most commands called a helper that was never
  written.
- **To rebuild:** verify Slack's signed requests (signing secret + timestamp), map the Slack
  workspace to an organization through stored per-organization settings, run each command as a
  real user with that user's role, and reuse the existing client/invoice/expense services
  instead of calling tools through the MCP layer. The `slack_integration` feature flag is still
  in the licence vocabulary.

### Tax service push
- **Removed:** `commercial/integrations/tax` (router, service), the `tax-integration` UI
  components, the `useTaxIntegration` hook, the unmounted `InvoicesWithTaxIntegration` page, the
  `taxIntegration` translations, and the `TAX_SERVICE_*` settings. The router was never mounted
  and the service was never initialised, so sending could not succeed.
- **To rebuild:** build the client per request from the organization's saved settings (not one
  global service), keep the API key encrypted and masked on read, check the base URL with
  `core/utils/outbound_url.py`, require an admin to change settings, use a deterministic
  external id (`invoice_app_invoice_<id>`) so a resend doesn't duplicate, store the sent state,
  send amounts as decimal strings, and retry only on timeouts and 5xx responses.

## Removed with domains 10-12

- Team and organization gamification controls, preference hierarchy, habit coaching,
  and a gamification cache/background processor (never mounted or imported).
- Celebration popups, toasts and a dashboard widget for points (never mounted).
- A retention job for investment statement files (never scheduled).

### Gamification dashboard widget (wanted)
- **Removed:** #616. It was never shown on any page, so points and settings were unaffected.
- **Old code:** `git show 0fb0c663^:ui/src/components/gamification/GamificationWidget.tsx`.
  It shows a collapsible card with points and streaks, reads `useGamification`, and renders
  `GamificationNotifications.tsx` from the same commit.
- **Rebuild:** restore both files, check them against the current `useGamification` hook and
  API responses, mount the widget in `ProfessionalDashboard.tsx` (not `Index.tsx`, whose
  inline render is dead code), add its translation strings, test it, and check it in a browser.
  Hide it when gamification is off.
