#!/usr/bin/env bash
# List expenses whose stored total matches neither the amount nor amount + tax, in every tenant database.
# Read-only: each session refuses writes. Run on the machine that hosts the database container:
#
#   api/scripts/find_mismatched_expense_totals.sh [postgres-container]
#
# Until the expense form was fixed, changing an amount kept the old tax and total. Check each row against
# its receipt: a tip or a discount also makes the total differ, and those rows are right.
# To repair one, open the expense, choose "Recalculate" under the amount, and save.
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
  if [ "$(run -d "$db" -Atc "SELECT to_regclass('public.expenses') IS NOT NULL" </dev/null)" != t ]; then
    echo "(no expenses table)"
    continue
  fi
  run -d "$db" <<'SQL'
SELECT id, expense_date::date AS date, currency AS cur,
       round(amount::numeric, 2) AS amount, tax_rate, round(tax_amount::numeric, 2) AS tax,
       round(total_amount::numeric, 2) AS stored_total,
       round((amount + coalesce(tax_amount, 0))::numeric, 2) AS amount_plus_tax,
       status || CASE WHEN is_deleted THEN ' (recycle bin)' ELSE '' END AS status
  FROM expenses
 WHERE amount IS NOT NULL AND total_amount IS NOT NULL
   AND abs(total_amount - amount) > 0.01
   AND abs(total_amount - amount - coalesce(tax_amount, 0)) > 0.01
 ORDER BY expense_date DESC, id DESC;
SQL
done
