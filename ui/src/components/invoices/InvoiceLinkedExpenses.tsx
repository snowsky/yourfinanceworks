import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { AlertCircle, DollarSign, Link2, Loader2, Package, Plus, Unlink } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Expense, Invoice, expenseApi } from "@/lib/api";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";

const asList = (expenses: unknown) => (Array.isArray(expenses) ? (expenses as Expense[]) : []);

/** Loads on its own, so the invoice form does not wait for it. */
export function InvoiceLinkedExpenses({ invoice }: { invoice: Invoice }) {
  const { t } = useTranslation();
  const [linked, setLinked] = useState<Expense[]>([]);
  const [available, setAvailable] = useState<Expense[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "failed">("loading");
  const [picked, setPicked] = useState("");
  const [busy, setBusy] = useState(false);

  const fetchBoth = useCallback(async () => {
    const [mine, free] = await Promise.all([
      expenseApi.getExpensesFiltered({ invoiceId: invoice.id }),
      expenseApi.getExpensesFiltered({ unlinkedOnly: true }),
    ]);
    setLinked(asList(mine));
    setAvailable(asList(free));
  }, [invoice.id]);

  const load = useCallback(async () => {
    setStatus("loading");
    try {
      await fetchBoth();
      setStatus("ready");
    } catch (error) {
      console.error("Failed to load linked expenses:", error);
      setStatus("failed");
    }
  }, [fetchBoth]);

  useEffect(() => { load(); }, [load]);

  const change = async (expenseId: number, link: boolean) => {
    setBusy(true);
    try {
      // null clears the link on the server
      const updated = await expenseApi.updateExpense(expenseId, { invoice_id: link ? invoice.id : null } as any);
      const without = (list: Expense[]) => list.filter((e) => e.id !== updated.id);
      setLinked((list) => (link ? [updated, ...without(list)] : without(list)));
      setAvailable((list) => (link ? without(list) : [updated, ...without(list)]));
      if (link) setPicked("");
      toast.success(t(link ? "invoices.expense_linked_success" : "invoices.expense_unlinked_success"));
      // The change is saved and shown already; a failed refresh takes nothing away.
      await fetchBoth().catch((error) => console.warn("Failed to refresh linked expenses:", error));
    } catch (error: any) {
      toast.error(error?.message || t(link ? "invoices.failed_to_link_expense" : "invoices.failed_to_unlink_expense"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader
        icon={Package}
        title={t("invoices.linked_expenses_header")}
        description={t("invoices.connect_expenses_to_invoice")}
      />

      {status === "loading" ? (
        <p role="status" className="flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t("common.loading")}
        </p>
      ) : status === "failed" ? (
        <Alert variant="destructive">
          <AlertCircle className="h-4 w-4" />
          <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
            {t("invoices.linked_expenses_failed")}
            <ProfessionalButton type="button" variant="outline" size="lg" className="px-4 text-foreground" onClick={load}>
              {t("common.retry")}
            </ProfessionalButton>
          </AlertDescription>
        </Alert>
      ) : (
        <div className="space-y-6">
          <div className="space-y-2">
            <div className="flex flex-col gap-4 lg:flex-row">
              <div className="min-w-0 flex-1 space-y-2">
                <label htmlFor="link-expense" className="text-sm font-medium">
                  {t("invoices.link_existing_expense")}
                </label>
                <Select value={picked} onValueChange={setPicked}>
                  <SelectTrigger id="link-expense" aria-describedby="link-expense-note">
                    <SelectValue placeholder={t("invoices.choose_unlinked_expense")} />
                  </SelectTrigger>
                  <SelectContent className="rounded-xl">
                    {available.length === 0 ? (
                      <div className="p-4 text-center text-sm text-muted-foreground">
                        {t("invoices.no_unlinked_expenses")}
                      </div>
                    ) : (
                      available.map((e) => (
                        <SelectItem key={e.id} value={String(e.id)} className="rounded-lg">
                          <div className="flex w-full items-center justify-between py-1">
                            <span className="font-medium">#{e.id} · {e.category}</span>
                            <Badge variant="outline" className="ml-4 bg-muted/50 font-mono">
                              <CurrencyDisplay amount={e.amount || 0} currency={e.currency || "USD"} />
                            </Badge>
                          </div>
                        </SelectItem>
                      ))
                    )}
                  </SelectContent>
                </Select>
              </div>
              <div className="flex flex-col gap-3 sm:flex-row lg:self-end">
                <ProfessionalButton
                  type="button"
                  size="lg"
                  className="px-6"
                  disabled={!picked || busy}
                  onClick={() => change(Number(picked), true)}
                  leftIcon={<Link2 className="h-4 w-4" />}
                >
                  {t("invoices.link_expense")}
                </ProfessionalButton>
                <ProfessionalButton asChild variant="outline" size="lg" className="px-6">
                  <Link to={`/expenses/new?amount=${invoice.amount || 0}&currency=${invoice.currency || "USD"}&invoiceId=${invoice.id}`}>
                    <Plus className="h-4 w-4" />
                    {t("invoices.create_expense")}
                  </Link>
                </ProfessionalButton>
              </div>
            </div>
            <p id="link-expense-note" className="text-sm text-muted-foreground">{t("invoices.expense_links_immediate")}</p>
          </div>

          {linked.length === 0 ? (
            <div className="rounded-xl border-2 border-dashed border-border/50 px-6 py-10 text-center">
              <h3 className="mb-2 text-lg font-semibold text-foreground">{t("invoices.no_expenses_linked_yet")}</h3>
              <p className="mx-auto max-w-prose text-muted-foreground">
                {t("invoices.link_existing_expenses_description")}
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {linked.map((e) => (
                // The amount drops below the description when both do not fit.
                <div key={e.id} className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-border/50 bg-background p-4">
                  <div className="hidden rounded-xl bg-primary/10 p-3 sm:block">
                    <DollarSign className="h-5 w-5 text-primary" />
                  </div>
                  <div className="min-w-0 flex-1 basis-32">
                    <div className="mb-1 flex flex-wrap items-center gap-2">
                      <span className="font-bold tracking-tight text-foreground">#{e.id}</span>
                      <Badge variant="outline" className="text-xs">{e.category}</Badge>
                    </div>
                    <p className="truncate text-sm font-medium text-muted-foreground">
                      {e.vendor || t("invoices.no_vendor")}
                    </p>
                  </div>
                  <div className="ml-auto flex items-center gap-2">
                    <p className="text-lg font-bold tabular-nums text-foreground">
                      <CurrencyDisplay amount={e.amount || 0} currency={e.currency || "USD"} />
                    </p>
                    <ProfessionalButton
                      type="button"
                      variant="ghost"
                      size="icon-lg"
                      aria-label={t("invoices.unlink_expense_named", { id: e.id })}
                      title={t("invoices.unlink_expense_named", { id: e.id })}
                      disabled={busy}
                      onClick={() => change(e.id, false)}
                      className="text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                      <Unlink className="h-4 w-4" />
                    </ProfessionalButton>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </ProfessionalCard>
  );
}
