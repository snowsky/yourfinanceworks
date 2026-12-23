import React from "react";
import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { FormField, FormItem, FormLabel, FormControl, FormMessage } from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { FormValues } from "@/hooks/useInvoiceForm";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { Wallet, CheckCircle2, AlertCircle, Coins } from "lucide-react";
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
    <ProfessionalCard variant="elevated" className="overflow-hidden border-0">
      <div className="pb-6 border-b border-border/50 mb-8">
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <div className="p-3 bg-primary/10 rounded-xl">
              <Wallet className="h-6 w-6 text-primary" />
            </div>
            <div>
              <h2 className="text-2xl font-bold text-foreground tracking-tight">{t('invoices.payment_status')}</h2>
              <p className="text-sm text-muted-foreground">
                {t('invoices.payment_section_description')}
              </p>
            </div>
          </div>
          {!canEditPayment && (
            <Badge variant="secondary" className="px-3 py-1 rounded-full bg-muted text-muted-foreground border-transparent">
              {t('invoices.read_only')}
            </Badge>
          )}
        </div>
      </div>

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
                    form.setValue("paidAmount", totalAmount);
                  } else if (value === "pending" || value === "draft" || value === "overdue") {
                    form.setValue("paidAmount", 0);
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

        <div className="grid grid-cols-1 md:grid-cols-3 gap-8">
          <div className="p-6 rounded-3xl bg-muted/30 border border-border/50">
            <p className="text-[10px] font-bold text-muted-foreground uppercase tracking-widest leading-none mb-2">{t('invoices.total_amount')}</p>
            <div className="text-2xl font-black tracking-tight flex items-center gap-2">
              <Coins className="h-5 w-5 text-muted-foreground/50" />
              <CurrencyDisplay amount={totalAmount} currency={form.watch("currency")} />
            </div>
          </div>

          <FormField
            control={form.control}
            name="paidAmount"
            render={({ field }) => (
              <FormItem className="relative p-6 rounded-3xl bg-background border-2 border-primary/20 shadow-sm transition-all focus-within:border-primary/50">
                <FormLabel className="text-[10px] font-bold text-primary uppercase tracking-widest leading-none mb-2 block">{t('invoices.paid_amount')}</FormLabel>
                <FormControl>
                  <div className="relative">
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
                      onChange={(e) => {
                        const value = parseFloat(e.target.value) || 0;
                        field.onChange(value);
                      }}
                      className="h-10 text-xl font-bold bg-transparent border-0 p-0 focus-visible:ring-0 shadow-none appearance-none"
                    />
                    <div className="absolute right-0 top-1/2 -translate-y-1/2">
                      <Badge variant="outline" className="text-[10px] font-bold border-primary/20 text-primary uppercase py-0 px-2">
                        {form.watch("currency") || "USD"}
                      </Badge>
                    </div>
                  </div>
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <div className={`p-6 rounded-3xl border-2 transition-all ${outstandingAmount > 0
            ? 'bg-warning/10 border-warning/30'
            : 'bg-success/10 border-success/30'}`}>
            <p className={`text-[10px] font-bold uppercase tracking-widest leading-none mb-2 ${outstandingAmount > 0 ? 'text-warning' : 'text-success'}`}>
              {t('invoices.outstanding')}
            </p>
            <div className={`text-2xl font-black tracking-tight flex items-center gap-2 ${outstandingAmount > 0 ? 'text-warning' : 'text-success'}`}>
              {outstandingAmount > 0 ? <AlertCircle className="h-5 w-5" /> : <CheckCircle2 className="h-5 w-5" />}
              <CurrencyDisplay amount={outstandingAmount} currency={form.watch("currency")} />
            </div>
          </div>
        </div>

        {canEditPayment && savedStatus === "approved" && (
          <div className="flex items-start gap-4 p-5 rounded-2xl bg-primary/10 border border-primary/30 italic">
            <CheckCircle2 className="h-5 w-5 text-primary shrink-0" />
            <p className="text-sm text-primary/70">
              {t('invoices.payment_update_note')}
            </p>
          </div>
        )}
      </div>
    </ProfessionalCard>
  );
}
