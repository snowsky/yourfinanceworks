import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Input } from "@/components/ui/input";
import { FormField, FormItem, FormLabel, FormControl, FormMessage } from "@/components/ui/form";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/checkbox";
import { DiscountRule } from "@/lib/api";
import { FormValues } from "@/hooks/useInvoiceForm";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { Tag, Percent, Info } from "lucide-react";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";
import { Badge } from "@/components/ui/badge";

interface InvoiceDiscountSectionProps {
  form: UseFormReturn<FormValues>;
  isInvoicePaid: boolean;
  availableDiscountRules: DiscountRule[];
  appliedDiscountRule: {
    id: number;
    name: string;
    min_amount: number;
    discount_type: 'percentage' | 'fixed';
    discount_value: number;
  } | null;
  calculateSubtotal: () => number;
  calculateDiscount: () => number;
  calculateTotal: () => number;
  applyDiscountRule: (rule: DiscountRule) => void;
}

export function InvoiceDiscountSection({
  form,
  isInvoicePaid,
  availableDiscountRules,
  appliedDiscountRule,
  calculateSubtotal,
  calculateDiscount,
  calculateTotal,
  applyDiscountRule,
}: InvoiceDiscountSectionProps) {
  const { t } = useTranslation();
  const currencyCode = (form.watch("currency") || "USD").trim().toUpperCase();
  const money = (amount: number) => {
    try {
      return new Intl.NumberFormat(undefined, { style: "currency", currency: currencyCode }).format(amount);
    } catch {
      return `${currencyCode} ${amount.toFixed(2)}`;
    }
  };
  const currencySymbol = (() => {
    try {
      return new Intl.NumberFormat(undefined, { style: "currency", currency: currencyCode })
        .formatToParts(0).find((part) => part.type === "currency")?.value ?? currencyCode;
    } catch {
      return currencyCode;
    }
  })();
  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader
        icon={Tag}
        title={t('invoices.discount_and_summary')}
        description={t('invoices.discount_section_description')}
      />

      <div className="space-y-8">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
          <FormField
            control={form.control}
            name="discountType"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{t('invoices.discount_type')}</FormLabel>
                <Select
                  onValueChange={(value) => {
                    field.onChange(value);
                    if (value === "rule") {
                      if (availableDiscountRules.length > 0) {
                        const currentCurrency = form.watch("currency") || "USD";
                        const subtotal = calculateSubtotal();

                        const availableRule = availableDiscountRules
                          .filter(rule =>
                            rule.is_active &&
                            (rule.currency || '').trim().toUpperCase() === currentCurrency.trim().toUpperCase() &&
                            subtotal >= rule.min_amount
                          )
                          .sort((a, b) => b.priority - a.priority || b.min_amount - a.min_amount)[0];

                        if (availableRule) {
                          applyDiscountRule(availableRule);
                          form.setValue("discountValue", availableRule.discount_value);
                        } else {
                          form.setValue("discountValue", 0);
                        }
                      } else {
                        form.setValue("discountValue", 0);
                      }
                    }
                  }}
                  value={field.value}
                  disabled={isInvoicePaid}
                >
                  <FormControl>
                    <SelectTrigger>
                      <SelectValue placeholder={t('invoices.select_discount_type')} />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent>
                    <SelectItem value="percentage">{t('invoices.percentage')}</SelectItem>
                    <SelectItem value="fixed">{t('invoices.fixed_amount')}</SelectItem>
                    <SelectItem value="rule">{t('invoices.discount_rule')}</SelectItem>
                  </SelectContent>
                </Select>
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="discountValue"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{t('invoices.discount_value')}</FormLabel>
                  {form.watch("discountType") === "rule" ? (
                    <Select
                      value={appliedDiscountRule?.id?.toString() || ""}
                      onValueChange={(value) => {
                        const selectedRule = availableDiscountRules.find(
                          rule => rule.id.toString() === value
                        );
                        if (
                          selectedRule &&
                          (selectedRule.currency || '').trim().toUpperCase() === (form.watch("currency") || '').trim().toUpperCase()
                        ) {
                          field.onChange(selectedRule.discount_value);
                          applyDiscountRule(selectedRule);
                        } else {
                          field.onChange(0);
                        }
                      }}
                      disabled={isInvoicePaid}
                    >
                      <FormControl>
                        <SelectTrigger>
                          <SelectValue placeholder={t('invoices.select_a_discount_rule')} />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {availableDiscountRules
                          .sort((a, b) => b.priority - a.priority || b.min_amount - a.min_amount)
                          .map((rule) => {
                            const dropdownCurrency = form.watch("currency");
                            return (
                              <SelectItem
                                key={rule.id}
                                value={rule.id.toString()}
                                disabled={(rule.currency || '').trim().toUpperCase() !== (dropdownCurrency || '').trim().toUpperCase()}
                              >
                                {rule.name} - {rule.discount_value}{rule.discount_type === 'percentage' ? '%' : currencySymbol} ({t('invoices.min', { amount: rule.min_amount })})
                              </SelectItem>
                            );
                          })}
                      </SelectContent>
                    </Select>
                  ) : (
                    <div className="relative">
                      <FormControl><Input
                        type="number"
                        min="0"
                        step="0.01"
                        placeholder="0.00"
                        {...field}
                        onChange={(e) => {
                          const value = parseFloat(e.target.value) || 0;
                          const discountType = form.watch("discountType");

                          if (discountType === "percentage" && value > 100) {
                            field.onChange(100);
                          } else {
                            field.onChange(value);
                          }
                        }}
                        disabled={isInvoicePaid}
                        className="pr-14 tabular-nums"
                      /></FormControl>
                      <div className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none">
                        {form.watch("discountType") === "percentage" ? <Percent className="h-4 w-4" /> : <span className="text-sm">{currencySymbol}</span>}
                      </div>
                    </div>
                  )}
                <FormMessage />
              </FormItem>
            )}
          />
        </div>

        {/* Discount Rule Indicator */}
        {form.watch("discountType") === "rule" && appliedDiscountRule && (
          <div className={`p-6 rounded-xl border-2 transition-all duration-300 ${calculateSubtotal() >= appliedDiscountRule.min_amount
            ? "bg-success/10 border-success/30"
            : "bg-warning/10 border-warning/30"
            }`}>
            <div className="flex items-start gap-4">
              <div className={`p-2 rounded-xl ${calculateSubtotal() >= appliedDiscountRule.min_amount
                ? "bg-success/10 text-success"
                : "bg-warning/10 text-warning"
                }`}>
                <Info className="h-5 w-5" />
              </div>
              <div className="flex-1">
                <div className="flex items-center justify-between mb-2">
                  <h4 className={`font-bold ${calculateSubtotal() >= appliedDiscountRule.min_amount ? "text-success" : "text-warning"}`}>
                    {calculateSubtotal() >= appliedDiscountRule.min_amount ? t('invoices.applied_discount_rule') : t('invoices.discount_rule_not_applied')}
                  </h4>
                  <Badge variant={calculateSubtotal() >= appliedDiscountRule.min_amount ? "success" : "warning"} className="rounded-lg px-2 py-0.5">
                    {calculateSubtotal() >= appliedDiscountRule.min_amount ? t('invoices.discount_applied_badge') : t('invoices.discount_pending_badge')}
                  </Badge>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mt-4">
                  <div className="space-y-1">
                    <p className="text-xs text-muted-foreground">{t('invoices.rule')}</p>
                    <p className="text-sm font-semibold">{appliedDiscountRule.name}</p>
                  </div>
                  <div className="space-y-1">
                    <p className="text-xs text-muted-foreground">{t('invoices.minimum')}</p>
                    <p className="text-sm font-semibold">{money(appliedDiscountRule.min_amount)}</p>
                  </div>
                  <div className="space-y-1">
                    <p className="text-xs text-muted-foreground">{t('invoices.discount')}</p>
                    <p className="text-sm font-bold text-destructive">
                      {appliedDiscountRule.discount_value}{appliedDiscountRule.discount_type === 'percentage' ? '%' : currencySymbol}
                    </p>
                  </div>
                  <div className="space-y-1 text-right">
                    <p className="text-xs text-muted-foreground">{t('invoices.amount')}</p>
                    <p className="text-sm font-bold text-destructive">-{money(calculateDiscount())}</p>
                  </div>
                </div>

                <div className="mt-4 pt-4 border-t border-border/30 text-xs text-muted-foreground">
                  {calculateSubtotal() >= appliedDiscountRule.min_amount
                    ? t('invoices.rule_applied_desc')
                    : t('invoices.rule_pending_desc', { amount: appliedDiscountRule.min_amount.toFixed(2) })}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Summary Card */}
        <div className="bg-muted/30 rounded-xl p-4 sm:p-6 border border-border/50">
          <div className="space-y-4">
            <div className="flex justify-between items-center text-muted-foreground">
              <span className="text-sm font-medium">{t('invoices.subtotal')}</span>
              <span className="text-lg font-semibold text-foreground">{money(calculateSubtotal())}</span>
            </div>

            {(form.watch("discountValue") > 0 || appliedDiscountRule) && (
              <div className="flex justify-between items-center text-destructive">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium">{t('invoices.discount')}</span>
                  {form.watch("discountType") !== "rule" && (
                    <Badge variant="outline" className="border-destructive/30 text-destructive bg-destructive/10">
                      {form.watch("discountValue")}{form.watch("discountType") === "percentage" ? "%" : currencySymbol}
                    </Badge>
                  )}
                </div>
                <span className="text-lg font-bold">-{money(calculateDiscount())}</span>
              </div>
            )}

            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-t border-border/50 pt-4">
              <span className="text-base font-semibold">{t('invoices.total_amount')}</span>
              <span className="text-3xl font-bold tracking-tight text-foreground tabular-nums">
                {money(calculateTotal())}
              </span>
            </div>
            {(Number(form.watch("taxAmount")) > 0 || Number(form.watch("taxRate")) > 0) && (
              <p role="status" className="flex items-start gap-2 text-sm text-muted-foreground">
                <Info className="mt-0.5 h-4 w-4 shrink-0" />
                {t('invoices.tax_not_in_total')}
              </p>
            )}
          </div>
        </div>

        <FormField
          control={form.control}
          name="showDiscountInPdf"
          render={({ field }) => (
            <FormItem className="flex flex-row items-center space-x-3 space-y-0 rounded-xl border border-border/50 p-4">
              <FormControl>
                <Checkbox
                  checked={field.value}
                  onCheckedChange={field.onChange}
                                  />
              </FormControl>
              <div className="space-y-0.5 leading-none flex-1">
                <FormLabel className="cursor-pointer">
                  {t('invoices.show_discount_in_pdf')}
                </FormLabel>
                <p className="text-xs text-muted-foreground">
                  {t('invoices.pdf_discount_description')}
                </p>
              </div>
            </FormItem>
          )}
        />
      </div>
    </ProfessionalCard>
  );
}
