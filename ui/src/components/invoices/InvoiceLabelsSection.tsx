import React from "react";
import { UseFormReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { X, Bookmark } from "lucide-react";
import { FormValues } from "@/hooks/useInvoiceForm";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";

interface InvoiceLabelsSectionProps {
  form: UseFormReturn<FormValues>;
}

export function InvoiceLabelsSection({ form }: InvoiceLabelsSectionProps) {
  const { t } = useTranslation();
  const [newLabel, setNewLabel] = React.useState("");
  const labels = form.watch("labels") || [];

  const addLabel = () => {
    const trimmed = newLabel.trim();
    if (trimmed && !labels.includes(trimmed) && labels.length < 10) {
      const updatedLabels = [...labels, trimmed];
      form.setValue("labels", updatedLabels, { shouldDirty: true });
      setNewLabel("");
    }
  };

  const removeLabel = (labelToRemove: string) => {
    const updatedLabels = labels.filter((label: string) => label !== labelToRemove);
    form.setValue("labels", updatedLabels, { shouldDirty: true });
  };

  const handleKeyPress = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      e.preventDefault();
      addLabel();
    }
  };

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader icon={Bookmark} title={t('invoices.labels')} description={t('invoices.labels_description')} />

      <div className="space-y-6">
        <div className="flex flex-wrap gap-2 min-h-[40px] p-4 rounded-2xl bg-muted/30 border border-dashed border-border/50">
          {labels.length > 0 ? (
            labels.map((label: string, index: number) => (
              <Badge
                key={index}
                className="flex items-center gap-2 pl-3 pr-1 py-1.5 rounded-full bg-background border-border/50 text-foreground hover:border-destructive/30 hover:bg-destructive/5 transition-all group"
              >
                <span className="text-sm font-medium">{label}</span>
                <button
                  type="button"
                  aria-label={t('invoices.remove_label_named', { label })}
                  onClick={() => removeLabel(label)}
                  className="relative p-1.5 rounded-full before:absolute before:-inset-1.5 before:content-[''] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring hover:bg-destructive/10 text-muted-foreground hover:text-destructive transition-colors"
                >
                  <X className="h-3 w-3" />
                </button>
              </Badge>
            ))
          ) : (
            <div className="w-full text-center py-2 text-sm text-muted-foreground italic">
              {t('invoices.no_labels_yet')}
            </div>
          )}
        </div>

        {labels.length < 10 && (
          <div className="flex gap-3">
            <Input
              aria-label={t('invoices.add_label_placeholder')}
              placeholder={t('invoices.add_label_placeholder')}
              value={newLabel}
              onChange={(e) => setNewLabel(e.target.value)}
              onKeyDown={handleKeyPress}
              maxLength={50}
            />
            <ProfessionalButton
              type="button"
              onClick={addLabel}
              disabled={!newLabel.trim() || labels.length >= 10}
              variant="outline"
              size="lg"
              className="px-6"
            >
              {t('common.add')}
            </ProfessionalButton>
          </div>
        )}
      </div>
    </ProfessionalCard>
  );
}
