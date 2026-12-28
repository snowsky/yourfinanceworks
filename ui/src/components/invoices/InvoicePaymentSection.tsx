import { useState } from "react";
import { Link } from "react-router-dom";
import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { FormField, FormItem, FormLabel, FormControl, FormDescription, FormMessage } from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { FormValues } from "@/hooks/useInvoiceForm";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { Wallet, CheckCircle2, AlertCircle } from "lucide-react";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";
import { Badge } from "@/components/ui/badge";
import { isSendBlockedByApproval } from "@/lib/invoiceSendPolicy";
import { contradictsPayments, paidAfterStatus, PAYMENT_LOCKED, restoresStatus, statusAfterPaid } from "@/lib/invoicePayment";
import { formatCurrencyAmount, roundMoney } from "@/lib/money";
import type { InvoiceSettings } from "@/lib/api/settings";

interface InvoicePaymentSectionProps {
  form: UseFormReturn<FormValues>;
  canEditPayment: boolean;
  /** The form's total after discounts, rules included. */
  total: number;
  /** Status stored on the server, not the one currently picked in the form. */
  savedStatus?: string;
  /** Payments already recorded on the server. */
  savedPaid?: number;
  /** For finding this invoice's payments. */
  invoiceNumber?: string;
  /** Omit when the Approvals feature is off: the server ignores the rule then. */
  approvalSettings?: Pick<InvoiceSettings, "require_approval_before_send" | "approval_threshold_amount">;
}

// Statuses a user may set directly from this form. Workflow-managed statuses
// (pending_approval, approved, rejected, sent) are excluded because they're
// set by dedicated flows (approval submission, send-invoice) elsewhere.
const MANUALLY_SETTABLE_STATUSES = ["draft", "pending", "partially_paid", "paid", "overdue", "cancelled"];

// The server refuses these until a required approval is granted.
const NEEDS_APPROVAL_STATUSES = new Set<string>(["pending", "partially_paid", "paid", "overdue"]);

export function InvoicePaymentSection({
  form,
  canEditPayment,
  total,
  savedStatus = "draft",
  savedPaid = 0,
  invoiceNumber,
  approvalSettings
}: InvoicePaymentSectionProps) {
  const { t } = useTranslation();
  // An untouched 0 shows as the placeholder, so typing doesn't produce "045".
  const [typing, setTyping] = useState(false);

  const totalAmount = roundMoney(total);
  const paidAmount = form.watch("paidAmount") || 0;
  const status = form.watch("status");
  const outstanding = roundMoney(totalAmount - paidAmount);
  const change = roundMoney(paidAmount - savedPaid);
  const saved = { status: savedStatus, paid: savedPaid };
  const restoring = restoresStatus({ status, paid: paidAmount }, saved);
  const money = (amount: number) => formatCurrencyAmount(amount, form.watch("currency") || "USD");
  const needsApproval = isSendBlockedByApproval({ status: savedStatus, amount: totalAmount }, approvalSettings);

  // A status set elsewhere (sent, approved...) still has to show as the current one.
  const statuses = MANUALLY_SETTABLE_STATUSES.includes(savedStatus)
    ? MANUALLY_SETTABLE_STATUSES
    : [savedStatus, ...MANUALLY_SETTABLE_STATUSES];

  const isUnavailable = (option: string) =>
    option !== savedStatus && option !== status && (
      (needsApproval && NEEDS_APPROVAL_STATUSES.has(option)) || contradictsPayments(option, Math.min(paidAmount, savedPaid), totalAmount)
    );

  // An emptied field is "", not undefined, which react-hook-form would swap for the saved amount.
  const setPaid = (value: number | "") => {
    form.setValue("paidAmount", value as number, { shouldDirty: true, shouldValidate: true });
  };

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader
        icon={Wallet}
        title={t('invoices.payment_status')}
        description={t('invoices.payment_section_description')}
      >
        {!canEditPayment && <Badge variant="outline">{t('invoices.read_only')}</Badge>}
      </InvoiceSectionHeader>

      <div className="space-y-6">
        <div className="grid grid-cols-1 items-start gap-6 md:grid-cols-2">
          <FormField
            control={form.control}
            name="status"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{t('invoices.status_label')}</FormLabel>
                <Select
                  onValueChange={(value) => {
                    field.onChange(value);
                    setPaid(paidAfterStatus(value, paidAmount, saved, totalAmount));
                  }}
                  value={restoring ? "" : field.value}
                  disabled={!canEditPayment}
                >
                  <FormControl>
                    <SelectTrigger className="h-11 md:h-10">
                      <SelectValue placeholder={restoring ? t('invoices.status_before_payment') : t('invoices.select_status')} />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent>
                    {statuses.map((option) => (
                      <SelectItem key={option} value={option} disabled={isUnavailable(option)}>
                        {t(`invoices.status.${option}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {savedPaid > 0 && canEditPayment && (
                  <FormDescription>{t('invoices.status_has_payments')}</FormDescription>
                )}
                {needsApproval && (
                  <p className="flex items-start gap-2 text-sm text-warning">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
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
              <FormItem>
                <FormLabel>{t('invoices.paid_amount')}</FormLabel>
                <div className="relative">
                  <FormControl>
                    <Input
                      {...field}
                      type="number"
                      step="0.01"
                      min="0"
                      placeholder="0.00"
                      disabled={!canEditPayment || needsApproval || PAYMENT_LOCKED.includes(status)}
                      value={field.value || typing ? field.value ?? "" : ""}
                      // A focused number input steps its value on mouse wheel.
                      onWheel={(e) => e.currentTarget.blur()}
                      onChange={(e) => {
                        const value = e.target.value === "" ? "" : Number(e.target.value);
                        setTyping(true);
                        setPaid(value);
                        form.setValue(
                          "status",
                          statusAfterPaid(value || 0, status, saved, totalAmount) as FormValues["status"],
                          { shouldDirty: true },
                        );
                      }}
                      onBlur={() => {
                        setTyping(false);
                        field.onBlur();
                      }}
                      className="h-11 pr-14 tabular-nums md:h-10"
                    />
                  </FormControl>
                  <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-sm text-muted-foreground">
                    {form.watch("currency") || "USD"}
                  </span>
                </div>
                {/* Announced, because picking a status can change the amount too. */}
                <FormDescription role="status">
                  {change > 0
                    ? t('invoices.payment_will_be_recorded', { amount: money(change) })
                    : change < 0
                      ? t('invoices.payment_will_be_removed', { amount: money(-change) })
                      : t('invoices.paid_amount_hint')}
                </FormDescription>
                <FormMessage />
                {savedPaid > 0 && (
                  <Link
                    to={`/payments${invoiceNumber ? `?search=${encodeURIComponent(invoiceNumber)}` : ""}`}
                    className="inline-block text-sm text-primary underline underline-offset-4"
                  >
                    {t('invoices.view_recorded_payments')}
                  </Link>
                )}
              </FormItem>
            )}
          />
        </div>

        <dl className="grid gap-3 rounded-xl border border-border/50 bg-muted/30 p-4 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <dt className="text-sm text-muted-foreground">{t('invoices.total_amount')}</dt>
            <dd className="text-lg font-semibold tabular-nums">{money(totalAmount)}</dd>
          </div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <dt className="text-sm text-muted-foreground">
              {outstanding < 0 ? t('invoices.overpaid_by') : t('invoices.outstanding')}
            </dt>
            <dd className={`flex items-center gap-2 text-lg font-semibold tabular-nums ${outstanding === 0 ? 'text-success' : 'text-warning'}`}>
              {outstanding === 0 ? <CheckCircle2 className="h-4 w-4" /> : <AlertCircle className="h-4 w-4" />}
              {money(Math.abs(outstanding))}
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
