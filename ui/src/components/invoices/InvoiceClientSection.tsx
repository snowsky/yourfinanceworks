import { UseFormReturn } from "react-hook-form";
import { Plus, Users } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Input } from "@/components/ui/input";
import { CurrencySelector } from "@/components/ui/currency-selector";
import { SmartClientSelector } from "./SmartClientSelector";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";
import { HelpTooltip } from "@/components/onboarding/HelpTooltip";
import { FormField, FormItem, FormLabel, FormControl, FormMessage, FormDescription } from "@/components/ui/form";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { FormValues } from "@/hooks/useInvoiceForm";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { Client } from "@/lib/api";

interface InvoiceClientSectionProps {
  form: UseFormReturn<FormValues>;
  clients: Client[];
  isEdit: boolean;
  isInvoicePaid: boolean;
  onNewClient: () => void;
}

// The year keeps its leading zeros: while someone types 2026 the input reports 0002, 0020, 0202.
const toInputValue = (date?: Date) =>
  date
    ? [String(date.getFullYear()).padStart(4, "0"), date.getMonth() + 1, date.getDate()]
        .map((part) => String(part).padStart(2, "0"))
        .join("-")
    : "";

const fromInputValue = (value: string) => {
  if (!value) return undefined;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(2000, 0, 1);
  date.setFullYear(year, month - 1, day);
  return date;
};

export function InvoiceClientSection({ form, clients, isEdit, isInvoicePaid, onNewClient }: InvoiceClientSectionProps) {
  const { t } = useTranslation();

  const dateField = (name: "date" | "dueDate", label: string) => (
    <FormField
      control={form.control}
      name={name}
      render={({ field }) => (
        <FormItem>
          <FormLabel>{label}</FormLabel>
          <FormControl>
            <Input
              {...field}
              type="date"
              value={toInputValue(field.value)}
              onChange={(e) => field.onChange(fromInputValue(e.target.value))}
              disabled={isInvoicePaid}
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
        icon={Users}
        title={t('invoices.client_and_dates')}
        description={t('invoices.client_and_dates_description')}
      />

      <div className="grid grid-cols-1 gap-6">
        <FormField
          control={form.control}
          name="client"
          render={({ field }) => (
            <FormItem data-tour="client-selector">
              <div className="flex items-center gap-2">
                <FormLabel>{t('invoices.client')}</FormLabel>
                <HelpTooltip content={t('invoices.client_help_content')} title={t('invoices.client_help_title')} />
              </div>
              {/* Same columns as the fields below, so the picker lines up with them. */}
              <div className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 xl:grid-cols-3">
                <div className="min-w-0">
                  <FormControl>
                    <SmartClientSelector
                      ref={field.ref}
                      clients={clients}
                      value={field.value}
                      onValueChange={(value) => field.onChange(value)}
                      placeholder={t('invoices.select_a_client')}
                      disabled={isInvoicePaid}
                    />
                  </FormControl>
                </div>
                {!isInvoicePaid && (
                  <ProfessionalButton
                    type="button"
                    variant="outline"
                    size="lg"
                    className="sm:justify-self-start"
                    onClick={onNewClient}
                    leftIcon={<Plus className="h-4 w-4" />}
                  >
                    {t('invoices.new_client')}
                  </ProfessionalButton>
                )}
              </div>
              <FormMessage />
            </FormItem>
          )}
        />

        <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 xl:grid-cols-3">
          {dateField("date", t('invoices.invoice_date'))}
          {dateField("dueDate", t('invoices.due_date'))}

          <FormField
            control={form.control}
            name="invoiceNumber"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{t('invoices.invoice_number')}</FormLabel>
                <FormControl>
                  {/* The number is fixed once the invoice exists; the update endpoint ignores it. */}
                  <Input {...field} disabled={isEdit} />
                </FormControl>
                {!isEdit && <FormDescription>{t('invoices.invoice_number_auto_generate')}</FormDescription>}
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="currency"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{t('invoices.currency')}</FormLabel>
                <FormControl>
                  <CurrencySelector
                    value={field.value || ""}
                    onValueChange={field.onChange}
                    placeholder={t('invoices.select_currency')}
                    disabled={isInvoicePaid}
                  />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="payer"
            render={({ field }) => (
              <FormItem>
                <FormLabel>{t('invoices.payer')}</FormLabel>
                <Select value={field.value || "Client"} onValueChange={field.onChange} disabled={isInvoicePaid}>
                  <FormControl>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                  </FormControl>
                  <SelectContent>
                    <SelectItem value="You">{t('invoices.payer_you')}</SelectItem>
                    <SelectItem value="Client">{t('invoices.payer_client')}</SelectItem>
                  </SelectContent>
                </Select>
                <FormMessage />
              </FormItem>
            )}
          />
        </div>
      </div>
    </ProfessionalCard>
  );
}
