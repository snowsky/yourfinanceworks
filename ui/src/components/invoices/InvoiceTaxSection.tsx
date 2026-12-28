import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Plus, Trash2, ReceiptText } from "lucide-react";

import { FormControl, FormField, FormItem, FormLabel, FormMessage } from "@/components/ui/form";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { FormValues } from "@/hooks/useInvoiceForm";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";

export function InvoiceTaxSection({ form }: { form: UseFormReturn<FormValues> }) {
  const { t } = useTranslation();
  const customFields = form.watch("customFields") || [];

  const setCustomFields = (next: FormValues["customFields"]) => {
    form.clearErrors("customFields");
    form.setValue("customFields", next, { shouldDirty: true });
  };

  const taxField = (name: "taxAmount" | "taxRate", label: string) => (
    <FormField
      control={form.control}
      name={name}
      render={({ field }) => (
        <FormItem>
          <FormLabel>{label}</FormLabel>
          <FormControl>
            <Input
              {...field}
              type="number"
              min="0"
              step="any"
              placeholder="0.00"
              className="tabular-nums"
              value={field.value ?? ""}
              onChange={(e) => field.onChange(e.target.value === "" ? undefined : Number(e.target.value))}
            />
          </FormControl>
          <FormMessage />
        </FormItem>
      )}
    />
  );

  const customInput = (index: number, name: "key" | "value", label: string) => (
    <FormField
      control={form.control}
      name={`customFields.${index}.${name}`}
      render={({ field }) => (
        <FormItem className="min-w-0 flex-1">
          <FormControl>
            <Input
              {...field}
              aria-label={t("invoices.line_field", { field: label, line: index + 1 })}
              placeholder={label}
              value={field.value || ""}
            />
          </FormControl>
          <FormMessage />
        </FormItem>
      )}
    />
  );

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader
        icon={ReceiptText}
        title={t("invoices.tax_and_custom_fields")}
        description={t("invoices.tax_and_custom_fields_desc")}
      />

      <div className="space-y-8">
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          {taxField("taxAmount", t("invoices.tax_amount"))}
          {taxField("taxRate", t("invoices.tax_rate_percent"))}
        </div>

        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-base font-semibold text-foreground">{t("invoices.custom_fields")}</h3>
            <Button
              type="button"
              variant="outline"
              onClick={() => setCustomFields([...form.getValues("customFields"), { key: "", value: "" }])}
            >
              <Plus className="h-4 w-4" />
              {t("invoices.add_custom_field")}
            </Button>
          </div>

          {customFields.length === 0 && (
            <p className="text-sm text-muted-foreground">{t("invoices.no_custom_fields")}</p>
          )}

          {customFields.map((_, index) => (
            <div key={index} className="flex flex-wrap items-start gap-3">
              <div className="flex min-w-0 flex-1 flex-col gap-3 md:flex-row">
                {customInput(index, "key", t("invoices.custom_field_name"))}
                {customInput(index, "value", t("invoices.custom_field_value"))}
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => setCustomFields(form.getValues("customFields").filter((_, i) => i !== index))}
                aria-label={t("invoices.remove_custom_field")}
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            </div>
          ))}
        </div>
      </div>
    </ProfessionalCard>
  );
}
