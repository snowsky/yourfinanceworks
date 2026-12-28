import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { StickyNote } from "lucide-react";
import { FormField, FormItem, FormLabel, FormControl, FormMessage } from "@/components/ui/form";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { Textarea } from "@/components/ui/textarea";
import { FormValues } from "@/hooks/useInvoiceForm";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";

export function InvoiceNotesSection({ form }: { form: UseFormReturn<FormValues> }) {
  const { t } = useTranslation();

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader icon={StickyNote} title={t('invoices.notes')} />
      <FormField
        control={form.control}
        name="notes"
        render={({ field }) => (
          <FormItem>
            <FormLabel>{t('invoices.notes_label')}</FormLabel>
            <FormControl>
              <Textarea placeholder={t('invoices.notes_placeholder')} className="min-h-[100px] resize-y" {...field} />
            </FormControl>
            <FormMessage />
          </FormItem>
        )}
      />
    </ProfessionalCard>
  );
}
