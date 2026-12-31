#!/usr/bin/env bash
# List positions saved in USD inside a portfolio with another base currency, in every tenant database.
# Read-only: each session refuses writes. Run on the machine that hosts the database container:
#
#   api/scripts/find_mislabelled_holding_currency.sh [postgres-container]
#
# Until the Add Position form was fixed, every position added by hand was saved as USD. Check each row:
# a US security in a euro portfolio, or one from an imported statement, may really be in USD.
# To repair one, open the position, choose "Edit Position", and correct the currency.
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
  if [ "$(run -d "$db" -Atc "SELECT to_regclass('public.investment_holdings') IS NOT NULL" </dev/null)" != t ]; then
    echo "(no investment tables)"
    continue
  fi
  run -d "$db" <<'SQL'
SELECT p.id AS portfolio, p.currency AS portfolio_currency, h.id AS holding, h.security_symbol AS symbol,
       h.currency, h.quantity, h.cost_basis, h.imported_price IS NOT NULL AS imported,
       h.is_closed AS closed, h.created_at::date AS added
  FROM investment_holdings h
  JOIN investment_portfolios p ON p.id = h.portfolio_id
 WHERE h.currency = 'USD' AND p.currency <> 'USD'
 ORDER BY p.id, h.id;
SQL
done
