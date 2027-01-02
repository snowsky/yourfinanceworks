import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { inventoryApi } from "@/lib/api";

const MAX_INVOICES = 20;
const REFERENCE_PATHS: Record<string, string> = { invoice: "/invoices/view/", expense: "/expenses/view/" };

interface PanelProps<T> {
  title: string;
  query: UseQueryResult<T[]>;
  empty: string;
  note?: string;
  children: (rows: T[]) => ReactNode;
}

function Panel<T>({ title, query, empty, note, children }: PanelProps<T>) {
  const { t } = useTranslation();
  const { data, isError, isFetching, refetch } = query;
  return (
    <ProfessionalCard className="min-w-0 space-y-4 p-4 sm:p-6">
      <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
      {data ? (
        data.length ? (
          <>
            <ul className="divide-y divide-border">{children(data)}</ul>
            {note && <p className="text-sm text-muted-foreground">{note}</p>}
          </>
        ) : <p className="text-sm text-muted-foreground">{empty}</p>
      ) : isError ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm">{t("inventory.history.load_failed")}</p>
          <ProfessionalButton variant="outline" onClick={() => refetch()} loading={isFetching}>{t("common.retry")}</ProfessionalButton>
        </div>
      ) : (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{t("common.loading")}
        </p>
      )}
    </ProfessionalCard>
  );
}

/** What moved this item's stock, and the invoices it appears on. */
export function InventoryItemActivity({ itemId, unit }: { itemId: number; unit: string }) {
  const { t, i18n } = useTranslation();
  const movements = useQuery({
    queryKey: ["inventory-item-movements", itemId],
    queryFn: () => inventoryApi.getStockMovements(itemId),
    staleTime: 0,
  });
  const invoices = useQuery({
    queryKey: ["inventory-item-invoices", itemId],
    queryFn: async () => (await inventoryApi.getInvoicesLinkedToInventoryItem(itemId))
      .sort((a, b) => b.created_at.localeCompare(a.created_at)),
    staleTime: 0,
  });

  const quantity = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 6 });
  const change = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 6, signDisplay: "exceptZero" });
  const dates = new Intl.DateTimeFormat(i18n.language, { dateStyle: "medium" });
  const invoiceCount = invoices.data?.length ?? 0;

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <Panel
        title={t("inventory.stock_movements")} query={movements} empty={t("inventory.history.no_movements")}
        note={movements.data?.length === 50 ? t("inventory.history.latest", { count: 50 }) : undefined}
      >
        {(rows) => rows.map((row) => {
          const path = row.reference_id ? REFERENCE_PATHS[row.reference_type ?? ""] : undefined;
          return (
            <li key={row.id} className="flex items-start justify-between gap-4 py-3">
              <div className="min-w-0">
                <p className="text-sm font-medium">{t(`inventory.history.types.${row.movement_type}`, { defaultValue: row.movement_type })}</p>
                <p className="text-sm text-muted-foreground">
                  {dates.format(new Date(row.movement_date))}
                  {path && (
                    <>
                      {" · "}
                      <Link to={`${path}${row.reference_id}`} className="text-primary underline underline-offset-4">
                        {t(`inventory.history.view_${row.reference_type}`)}
                      </Link>
                    </>
                  )}
                </p>
              </div>
              <span className="shrink-0 text-sm font-medium tabular-nums">{change.format(row.quantity)} {unit}</span>
            </li>
          );
        })}
      </Panel>

      <Panel
        title={t("inventory.linked_invoices")} query={invoices} empty={t("inventory.history.no_invoices")}
        note={invoiceCount > MAX_INVOICES ? t("inventory.history.latest", { count: MAX_INVOICES }) : undefined}
      >
        {(rows) => rows.slice(0, MAX_INVOICES).map((row) => (
          <li key={row.id} className="flex items-start justify-between gap-4 py-3">
            <div className="min-w-0">
              <Link to={`/invoices/view/${row.id}`} className="block truncate text-sm font-medium text-primary underline-offset-4 hover:underline">
                {row.number}
              </Link>
              <p className="text-sm text-muted-foreground">
                {dates.format(new Date(row.created_at))} · {t(`invoices.status.${row.status}`, { defaultValue: row.status })}
              </p>
            </div>
            <span className="shrink-0 text-sm font-medium tabular-nums">
              {quantity.format(row.invoice_items.reduce((sum, line) => sum + line.quantity, 0))} {unit}
            </span>
          </li>
        ))}
      </Panel>
    </div>
  );
}
