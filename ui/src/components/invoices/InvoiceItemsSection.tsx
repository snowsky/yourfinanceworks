import { UseFormReturn } from "react-hook-form";
import { CheckCircle2, Package, Plus, ShoppingCart, Trash } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Input } from "@/components/ui/input";
import { FormField, FormItem, FormControl, FormMessage } from "@/components/ui/form";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { HelpTooltip } from "@/components/onboarding/HelpTooltip";
import { InventoryItemSelector, SelectedInventoryItem } from "@/components/inventory/InventoryItemSelector";
import { inventoryApi } from "@/lib/api";
import { formatCurrencyAmount } from "@/lib/money";
import { FormValues } from "@/hooks/useInvoiceForm";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";

interface InvoiceItemsSectionProps {
  form: UseFormReturn<FormValues>;
  isInvoicePaid: boolean;
  submitting: boolean;
}

type Item = FormValues["items"][number];

const blankItem: Item = { description: "", quantity: 1, price: 0 };

const fromInventory = (item: SelectedInventoryItem) => ({
  description: item.description,
  price: item.price,
  unit_of_measure: item.unit_of_measure,
  inventory_item_id: item.inventory_item_id,
});

const parseNumber = (value: string) => {
  const number = parseFloat(value);
  return Number.isNaN(number) ? '' : number;
};

export function InvoiceItemsSection({ form, isInvoicePaid, submitting }: InvoiceItemsSectionProps) {
  const { t } = useTranslation();
  const items = form.watch("items");
  const currency = form.watch("currency") || "USD";
  const stockedItems = items.filter((item) => item.inventory_item_id);

  const setItems = (next: Item[]) => form.setValue("items", next, { shouldDirty: true });

  const addItem = () => {
    const current = form.getValues("items");
    setItems([...current, { ...blankItem }]);
    // The new row has to be on the page before it can take focus.
    setTimeout(() => form.setFocus(`items.${current.length}.description`));
  };

  const addFromInventory = (picked: SelectedInventoryItem) => {
    const current = form.getValues("items");
    const blank = current.findIndex((item) => !item.description?.trim() && !Number(item.price));
    setItems(blank === -1
      ? [...current, { ...blankItem, ...fromInventory(picked) }]
      : current.map((item, i) => (i === blank ? { ...item, ...fromInventory(picked) } : item)));
  };

  const removeItem = (index: number) => {
    if (items.length <= 1) return;
    form.clearErrors("items");
    setItems(items.filter((_, i) => i !== index));
    if (form.formState.isSubmitted) requestAnimationFrame(() => form.trigger("items"));
  };

  const checkStock = async () => {
    try {
      const { validation_results: results } = await inventoryApi.validateInvoiceStock(stockedItems) as any;
      const short = results.filter((r: any) => !r.sufficient);
      const low = results.filter((r: any) => r.sufficient && r.current_stock <= (r.minimum_stock || 0) * 1.2);

      if (short.length > 0) {
        toast.error(t('invoices.stock_insufficient'), {
          description: short.map((r: any) => t('invoices.stock_insufficient_line', {
            name: r.item_name, requested: r.requested_quantity, available: r.current_stock,
          })).join('; '),
          duration: 8000,
        });
      } else if (low.length > 0) {
        toast.warning(t('invoices.stock_low'), {
          description: low.map((r: any) => t('invoices.stock_low_line', {
            name: r.item_name, available: r.current_stock,
          })).join('; '),
          duration: 6000,
        });
      } else {
        toast.success(t('invoices.stock_ok'));
      }
    } catch (error) {
      console.error("Stock check failed:", error);
      toast.error(t('invoices.stock_check_failed'));
    }
  };

  const lineLabel = (field: string, index: number) => t('invoices.line_field', { field, line: index + 1 });

  const numberField = (index: number, name: "quantity" | "price", label: string, min: string) => (
    <FormField
      control={form.control}
      name={`items.${index}.${name}`}
      render={({ field }) => (
        <FormItem>
          <FormControl>
            <Input
              {...field}
              type="number"
              min={min}
              step="any"
              aria-label={lineLabel(label, index)}
              value={field.value ?? ''}
              onChange={(e) => field.onChange(parseNumber(e.target.value))}
              // A focused number input steps its value on mouse wheel.
              onWheel={(e) => e.currentTarget.blur()}
              disabled={isInvoicePaid}
              className="text-right tabular-nums"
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
        icon={ShoppingCart}
        title={t('invoices.items')}
        description={t('invoices.items_section_description')}
        help={<HelpTooltip title={t('invoices.items_help_title')} content={t('invoices.items_help_content')} />}
      >
        {!isInvoicePaid && (
          <div className="flex flex-wrap gap-2">
            {stockedItems.length > 0 && (
              <ProfessionalButton
                type="button"
                variant="outline"
                size="lg"
                className="px-4"
                onClick={checkStock}
                disabled={submitting}
                leftIcon={<CheckCircle2 className="h-4 w-4" />}
              >
                {t('invoices.check_stock')}
              </ProfessionalButton>
            )}
            <InventoryItemSelector
              onItemSelect={addFromInventory}
              trigger={
                <ProfessionalButton
                  type="button"
                  variant="outline"
                  size="lg"
                  className="px-4"
                  disabled={submitting}
                  leftIcon={<Package className="h-4 w-4" />}
                >
                  {t('invoices.add_from_inventory')}
                </ProfessionalButton>
              }
            />
            <ProfessionalButton
              type="button"
              size="lg"
              className="px-4"
              onClick={addItem}
              leftIcon={<Plus className="h-4 w-4" />}
            >
              {t('invoices.add_item')}
            </ProfessionalButton>
          </div>
        )}
      </InvoiceSectionHeader>

      <div className="space-y-3" data-tour="invoice-items">
        {/* The inputs carry their own names; these headings are for the eye. */}
        <div aria-hidden="true" className="hidden grid-cols-12 gap-4 px-4 text-sm font-medium text-muted-foreground lg:grid">
          <div className="col-span-4 xl:col-span-5">{t('invoices.item_description')}</div>
          <div className="col-span-2 text-right">{t('invoices.quantity')}</div>
          <div className="col-span-3 text-right xl:col-span-2">{t('invoices.price')}</div>
          <div className="col-span-2 text-right">{t('invoices.line_total')}</div>
        </div>

        {items.map((item, index) => (
          <div
            key={item.id ? `existing-${item.id}` : `new-${index}`}
            className="grid grid-cols-12 items-start gap-x-3 gap-y-4 rounded-xl border border-border/50 p-4 lg:gap-4"
          >
            <div className="col-span-12 lg:col-span-4 xl:col-span-5">
              <FormField
                control={form.control}
                name={`items.${index}.description`}
                render={({ field }) => (
                  <FormItem>
                    <div className="relative">
                      <FormControl>
                        <Input
                          {...field}
                          aria-label={lineLabel(t('invoices.item_description'), index)}
                          placeholder={t('invoices.item_description')}
                          value={field.value || ''}
                          disabled={isInvoicePaid}
                          className="pr-11"
                        />
                      </FormControl>
                      {!isInvoicePaid && (
                        <div className="absolute right-1 top-1/2 -translate-y-1/2">
                          <InventoryItemSelector
                            compact
                            selectedItemId={item.inventory_item_id ?? undefined}
                            onItemSelect={(picked) => setItems(
                              form.getValues("items").map((row, i) => (i === index ? { ...row, ...fromInventory(picked) } : row)),
                            )}
                          />
                        </div>
                      )}
                    </div>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <div className="col-span-4 lg:col-span-2">
              <div aria-hidden="true" className="mb-1 text-right text-xs text-muted-foreground lg:hidden">{t('invoices.quantity')}</div>
              {numberField(index, "quantity", t('invoices.quantity'), "0.01")}
            </div>

            <div className="col-span-5 lg:col-span-3 xl:col-span-2">
              <div aria-hidden="true" className="mb-1 text-right text-xs text-muted-foreground lg:hidden">{t('invoices.price')}</div>
              {numberField(index, "price", t('invoices.price'), "0")}
            </div>

            {/* On a narrow screen this is the last row of the line, under the fields. */}
            <p
              data-testid={`line-total-${index}`}
              className="order-last col-span-12 flex min-w-0 items-center justify-between gap-2 text-sm lg:order-none lg:col-span-2 lg:h-10 lg:justify-end"
            >
              <span className="text-muted-foreground lg:sr-only">{t('invoices.line_total')}</span>
              <span className="font-medium tabular-nums">
                {formatCurrencyAmount((Number(item.quantity) || 0) * (Number(item.price) || 0), currency)}
              </span>
            </p>

            <div className="col-span-3 flex justify-end pt-5 lg:col-span-1 lg:justify-center lg:pt-0">
              <ProfessionalButton
                type="button"
                variant="ghost"
                size="icon-lg"
                aria-label={t('invoices.remove_line', { line: index + 1 })}
                onClick={() => removeItem(index)}
                disabled={items.length === 1 || isInvoicePaid}
                className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash className="h-4 w-4" />
              </ProfessionalButton>
            </div>
          </div>
        ))}
      </div>
    </ProfessionalCard>
  );
}
