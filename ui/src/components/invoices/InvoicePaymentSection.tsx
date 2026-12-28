import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { FormField, FormItem, FormLabel, FormControl, FormMessage } from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { FormValues } from "@/hooks/useInvoiceForm";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { Wallet, CheckCircle2, AlertCircle } from "lucide-react";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";
import { Badge } from "@/components/ui/badge";
import { isSendBlockedByApproval } from "@/lib/invoiceSendPolicy";
import type { InvoiceSettings } from "@/lib/api/settings";

interface InvoicePaymentSectionProps {
  form: UseFormReturn<FormValues>;
  canEditPayment: boolean;
  /** Status stored on the server, not the one currently picked in the form. */
  savedStatus?: string;
  /** Omit when the Approvals feature is off: the server ignores the rule then. */
  approvalSettings?: Pick<InvoiceSettings, "require_approval_before_send" | "approval_threshold_amount">;
}

// Statuses a user may set directly from this form. Workflow-managed statuses
// (pending_approval, approved, rejected, sent) are excluded because they're
// set by dedicated flows (approval submission, send-invoice) elsewhere.
const MANUALLY_SETTABLE_STATUSES = ["draft", "pending", "partially_paid", "paid", "overdue", "cancelled"] as const;

// The server refuses these until a required approval is granted.
const NEEDS_APPROVAL_STATUSES = new Set<string>(["pending", "partially_paid", "paid", "overdue"]);

export function InvoicePaymentSection({
  form,
  canEditPayment,
  savedStatus,
  approvalSettings
}: InvoicePaymentSectionProps) {
  const { t } = useTranslation();

  // Calculate total amount after discount (same logic as in useInvoiceForm)
  const calculateTotalAmount = () => {
    const items = form.watch("items") || [];
    const discountType = form.watch("discountType");
    const discountValue = form.watch("discountValue") || 0;

    // Calculate subtotal
    const subtotal = items.reduce((sum: number, item: any) => {
      const quantity = Number(item.quantity) || 0;
      const price = Number(item.price) || 0;
      return sum + quantity * price;
    }, 0);

    // Calculate discount
    let discount = 0;
    if (discountType === "percentage") {
      discount = (subtotal * discountValue) / 100;
    } else if (discountType === "fixed") {
      discount = Math.min(discountValue, subtotal);
    }

    // Return total after discount
    return Math.max(0, subtotal - discount);
  };

  const totalAmount = calculateTotalAmount();
  const paidAmount = form.watch("paidAmount") || 0;
  const outstandingAmount = totalAmount - paidAmount;
  const needsApproval = isSendBlockedByApproval(
    { status: savedStatus ?? "", amount: totalAmount },
    approvalSettings,
  );

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader
        icon={Wallet}
        title={t('invoices.payment_status')}
        description={t('invoices.payment_section_description')}
      >
        {!canEditPayment && <Badge variant="outline">{t('invoices.read_only')}</Badge>}
      </InvoiceSectionHeader>

      <div className="space-y-8">
        <FormField
          control={form.control}
          name="status"
          render={({ field }) => (
            <FormItem>
              <FormLabel>{t('invoices.status_label')}</FormLabel>
              <Select
                onValueChange={(value) => {
                  field.onChange(value);
                  if (value === "paid") {
                    form.setValue("paidAmount", totalAmount, { shouldDirty: true });
                  } else if (value === "pending" || value === "draft" || value === "overdue") {
                    form.setValue("paidAmount", 0, { shouldDirty: true });
                  }
                }}
                value={field.value}
                disabled={!canEditPayment}
              >
                <FormControl>
                  <SelectTrigger>
                    <SelectValue placeholder={t('invoices.select_status')} />
                  </SelectTrigger>
                </FormControl>
                <SelectContent>
                  {MANUALLY_SETTABLE_STATUSES.map((status) => (
                    <SelectItem
                      key={status}
                      value={status}
                      disabled={needsApproval && status !== savedStatus && NEEDS_APPROVAL_STATUSES.has(status)}
                    >
                      {t(`invoices.status.${status}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {needsApproval && (
                <p className="flex items-center gap-2 text-sm text-warning">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  {t('invoices.status_needs_approval')}
                </p>
              )}
              <FormMessage />
            </FormItem>
          )}
        />

        <FormField
          control={form.control}
          name="paidAmount"
          render={({ field }) => (
            <FormItem className="md:max-w-sm">
              <FormLabel>{t('invoices.paid_amount')}</FormLabel>
              <div className="relative">
                <FormControl>
                  <Input
                    type="number"
                    step="0.01"
                    min="0"
                    max={totalAmount}
                    placeholder="0.00"
                    disabled={!canEditPayment}
                    {...field}
                    // A focused number input steps its value on mouse wheel.
                    onWheel={(e) => e.currentTarget.blur()}
                    onChange={(e) => field.onChange(parseFloat(e.target.value) || 0)}
                    className="pr-14 tabular-nums"
                  />
                </FormControl>
                <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-sm text-muted-foreground">
                  {form.watch("currency") || "USD"}
                </span>
              </div>
              <FormMessage />
            </FormItem>
          )}
        />

        <dl className="grid gap-3 rounded-xl border border-border/50 bg-muted/30 p-4 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <dt className="text-sm text-muted-foreground">{t('invoices.total_amount')}</dt>
            <dd className="text-lg font-semibold tabular-nums">
              <CurrencyDisplay amount={totalAmount} currency={form.watch("currency")} />
            </dd>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <dt className="text-sm text-muted-foreground">{t('invoices.outstanding')}</dt>
            <dd className={`flex items-center gap-2 text-lg font-semibold tabular-nums ${outstandingAmount > 0 ? 'text-warning' : 'text-success'}`}>
              {outstandingAmount > 0 ? <AlertCircle className="h-4 w-4" /> : <CheckCircle2 className="h-4 w-4" />}
              <CurrencyDisplay amount={outstandingAmount} currency={form.watch("currency")} />
            </dd>
          </div>
        </dl>

        {canEditPayment && savedStatus === "approved" && (
          <div className="flex items-start gap-4 rounded-xl border border-primary/30 bg-primary/10 p-4">
            <CheckCircle2 className="h-5 w-5 text-primary shrink-0" />
            <p className="text-sm text-foreground">
              {t('invoices.payment_update_note')}
            </p>
          </div>
        )}
      </div>
    </ProfessionalCard>
  );
}
