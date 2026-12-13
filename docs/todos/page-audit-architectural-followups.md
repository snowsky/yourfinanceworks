# Page Audit Architectural Follow-ups

Follow-up items deferred from the `fix/impeccable-page-audit` review (commit `40272753`).

## 1. Per-holding currency aggregation in investment analytics

- **Location:** `api/plugins/investments/services/analytics_service.py` (`get_aggregated_analytics`, `calculate_portfolio_performance`)
- **Current behavior:** `by_currency` buckets each portfolio's totals under `portfolio.currency`. However, `InvestmentHolding` has its own `currency` column, so a single portfolio holding securities in multiple currencies still sums mixed-currency holding values into the portfolio's base currency.
- **Follow-up:** Aggregate holding market value, cost basis, and unrealized/realized gains by `holding.currency` (or convert via recorded FX rates if a base-currency rollup is desired) and expose per-currency breakdowns consistently in portfolio-level and aggregated analytics.

## 2. Declarative route metadata for document titles

- **Location:** `ui/src/components/ui/favicon.tsx`
- **Current behavior:** Document titles are derived from a `pageLabels` map plus a hand-maintained top-level section regex (`dashboard|invoices|clients|...`). Adding a new top-level route requires remembering to update that regex or `pageLabels`, otherwise the tab falls back to `Page not found`.
- **Follow-up:** Co-locate route title keys with the route definitions (or derive them from the shared navigation/route config) so new routes automatically get localized document titles without maintaining a duplicate allowlist.

## 3. Historical payment currency audit & deprecated scalar totals

- **Locations:**
  - `api/core/services/client_balances.py`
  - `api/core/schemas/client.py` (`paid_amount`, `outstanding_balance`)
  - `api/commercial/subscriptions/schemas/subscription.py` (`monthly_cost`, `annual_cost`)
- **Current behavior:**
  - `client_balances` only subtracts a payment from an invoice's outstanding balance when `Payment.currency == Invoice.currency`. Prior to `40272753`, `api/commercial/tools_api/payments.py` defaulted payment currency to `"USD"`, so older payments recorded against non-USD invoices may have a mismatched currency in production data.
  - Legacy scalar fields (`paid_amount`, `outstanding_balance`, `monthly_cost`, `annual_cost`) remain in API responses for backward compatibility and still sum across currencies.
- **Follow-up:**
  1. Run a read-only audit query on tenant databases for `payments` where `payment.currency != invoice.currency` to identify any historical records that need backfilling.
  2. Once all API consumers (UI, CLI, MCP, external integrations) migrate to `*_by_currency`, remove the deprecated cross-currency scalar fields.
