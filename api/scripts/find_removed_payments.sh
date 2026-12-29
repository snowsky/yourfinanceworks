#!/usr/bin/env bash
# List invoices whose recorded payments were reduced from the invoice form, in every tenant database.
# Read-only: each session refuses writes. Run on the machine that hosts the database container:
#
#   api/scripts/find_removed_payments.sh [postgres-container]
#
# Neither verdict proves anything: compare every row with your bank or payment records.
#   "status change" = payments dropped to 0 in the same save that set the status to overdue, pending
#                     or draft, which the form did by itself before PR #667.
#   "check"         = any other reduction. It may be deliberate, or a save from a page that was opened
#                     before the payment was recorded, which removed the payment without asking.
set -euo pipefail

container="${1:-invoice_app_postgres_master}"

run() {
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$container" \
    psql -X -U "${POSTGRES_USER:-postgres}" -v ON_ERROR_STOP=1 "$@"
}

databases=$(run -d postgres -Atc "SELECT datname FROM pg_database WHERE datname LIKE 'tenant\_%' ORDER BY datname" </dev/null)
[ -n "$databases" ] || { echo "No tenant databases found." >&2; exit 1; }

for db in $databases; do
  echo "== $db"
  if [ "$(run -d "$db" -Atc "SELECT to_regclass('public.invoice_history') IS NOT NULL" </dev/null)" != t ]; then
    echo "(no invoice history table)"
    continue
  fi
  run -d "$db" <<'SQL'
WITH removed AS (
  SELECT h.*,
         (h.previous_values->>'paid_amount')::numeric AS paid_before,
         (h.current_values->>'paid_amount')::numeric  AS paid_after,
         -- the status change written by the same save
         (SELECT substring(u.details FROM 'Status changed from \w+ to \w+')
            FROM invoice_history u
           WHERE u.invoice_id = h.invoice_id AND u.user_id = h.user_id AND u.action = 'update'
             AND u.id > h.id AND u.created_at < h.created_at + interval '10 seconds'
           ORDER BY u.id LIMIT 1) AS status_change
    FROM invoice_history h
   WHERE h.action = 'payment_decreased'
), judged AS (
  SELECT r.*, coalesce(r.paid_after = 0 AND r.status_change ~ ' to (overdue|pending|draft)$', false) AS likely
    FROM removed r
)
SELECT CASE WHEN j.likely THEN 'status change' ELSE 'check' END AS verdict,
       to_char(j.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS removed_at_utc,
       i.id, i.number, i.currency AS cur,
       round(j.paid_before, 2) AS paid_before,
       round(j.paid_after, 2)  AS paid_after,
       round(coalesce((SELECT sum(p.amount) FROM payments p WHERE p.invoice_id = i.id), 0), 2) AS paid_now,
       round(i.amount, 2)      AS total,
       i.status || CASE WHEN i.is_deleted THEN ' (recycle bin)' ELSE '' END AS status_now,
       j.status_change,
       substring(j.details FROM 'Adjusted: (.*)$') AS payments_removed
  FROM judged j JOIN invoices i ON i.id = j.invoice_id
 ORDER BY j.likely DESC, j.created_at DESC;
SQL
done
