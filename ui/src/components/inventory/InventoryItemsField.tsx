import { useEffect, useState } from 'react';
import { AlertTriangle, Loader2, Package, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { getErrorMessage, inventoryApi, InventoryItem } from '@/lib/api';
import type { ExpenseInventoryItem } from '@/lib/api/expenses';
import { inventoryItemsTotal } from '@/lib/expenseForm';
import { formatCurrencyAmount } from '@/lib/money';
import { cn } from '@/lib/utils';

const PAGE_SIZE = 100;

interface NumberFieldProps {
  id: string;
  label: string;
  value: number;
  onChange: (value: number) => void;
  error?: string;
  className?: string;
}

/** Keeps the text as typed ("0.", empty), so a decimal can be entered digit by digit. */
function NumberField({ id, label, value, onChange, error, className }: NumberFieldProps) {
  const [text, setText] = useState(String(value));

  useEffect(() => {
    setText(current => (Number(current) === value ? current : String(value)));
  }, [value]);

  return (
    <div className={className}>
      <label htmlFor={id} className="text-sm font-medium">{label}</label>
      <Input
        id={id}
        type="number"
        min="0"
        step="any"
        value={text}
        aria-invalid={!!error}
        aria-describedby={error ? `${id}-error` : undefined}
        className={cn('mt-1', error && 'border-destructive')}
        onChange={e => {
          setText(e.target.value);
          onChange(Number(e.target.value) || 0);
        }}
      />
      {error && <p id={`${id}-error`} className="mt-1 text-xs text-destructive">{error}</p>}
    </div>
  );
}

interface InventoryItemsFieldProps {
  mode: 'purchase' | 'consumption';
  items: ExpenseInventoryItem[];
  onChange: (items: ExpenseInventoryItem[]) => void;
  currency: string;
  /** Purchases: warns when the items don't add up to this. */
  expenseAmount?: number;
  /** Id of the button that opens the picker. */
  id?: string;
  error?: string;
}

export function InventoryItemsSummary({ items, currency }: { items: ExpenseInventoryItem[]; currency: string }) {
  const { t } = useTranslation();
  return (
    <div className="rounded-lg border bg-card text-sm">
      <ul className="divide-y">
        {items.map(item => (
          <li key={item.item_id} className="flex items-baseline justify-between gap-4 px-4 py-2">
            <span className="min-w-0 break-words">{item.item_name || `#${item.item_id}`} × {item.quantity}</span>
            <span className="tabular-nums">{formatCurrencyAmount(item.quantity * (item.unit_cost || 0), currency)}</span>
          </li>
        ))}
      </ul>
      <p className="flex justify-between gap-4 border-t px-4 py-2 font-medium">
        <span>{t('inventory.total')}</span>
        <span className="tabular-nums">{formatCurrencyAmount(inventoryItemsTotal(items), currency)}</span>
      </p>
    </div>
  );
}

/** Picks the inventory items an expense buys or uses up. */
export function InventoryItemsField({ mode, items, onChange, currency, expenseAmount = 0, id, error }: InventoryItemsFieldProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [available, setAvailable] = useState<InventoryItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [hasMore, setHasMore] = useState(false);
  const consuming = mode === 'consumption';

  const changeOpen = (next: boolean) => {
    setOpen(next);
    setSearch('');
  };

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    const timer = setTimeout(async () => {
      try {
        const page = await inventoryApi.getItems({
          limit: PAGE_SIZE,
          is_active: true,
          ...(consuming && { track_stock: true }),
          ...(search.trim() && { query: search.trim() }),
        });
        if (!active) return;
        setAvailable(page.items);
        setHasMore(page.has_more);
      } catch (e) {
        if (active) toast.error(getErrorMessage(e, t));
      } finally {
        if (active) setLoading(false);
      }
    }, search ? 250 : 0);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [open, search, consuming, t]);

  const choices = available.filter(item =>
    item.is_active && (!consuming || (item.track_stock && item.current_stock > 0)));
  const total = inventoryItemsTotal(items);

  const add = (item: InventoryItem) => onChange(
    items.some(i => i.item_id === item.id)
      ? items.map(i => (i.item_id === item.id ? { ...i, quantity: i.quantity + 1 } : i))
      : [...items, {
          item_id: item.id,
          quantity: 1,
          unit_cost: item.cost_price || item.unit_price,
          item_name: item.name,
          sku: item.sku,
        }],
  );
  const update = (itemId: number, patch: Partial<ExpenseInventoryItem>) =>
    onChange(items.map(i => (i.item_id === itemId ? { ...i, ...patch } : i)));

  return (
    <div className="space-y-3">
      <Dialog open={open} onOpenChange={changeOpen}>
        <DialogTrigger asChild>
          <Button
            id={id}
            type="button"
            variant="outline"
            className={cn('w-full justify-start gap-2', error && 'border-destructive')}
            aria-describedby={error && id ? `${id}-error` : undefined}
          >
            <Package className="h-4 w-4" aria-hidden="true" />
            {t('inventory.choose_items')}
            {items.length > 0 && <Badge variant="secondary">{items.length}</Badge>}
          </Button>
        </DialogTrigger>

        <DialogContent className="flex max-h-[85dvh] max-w-3xl flex-col gap-0 p-0">
          <DialogHeader className="border-b p-4 pr-12 text-left sm:p-6 sm:pr-14">
            <DialogTitle>
              {t(consuming ? 'inventory.select_items_consumption' : 'inventory.select_items_purchase')}
            </DialogTitle>
            <DialogDescription>{t('inventory.choose_items_hint')}</DialogDescription>
          </DialogHeader>

          <div className="min-h-0 flex-1 space-y-6 overflow-y-auto p-4 sm:p-6">
            <div>
              <Input
                type="search"
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder={t('inventory.search_placeholder')}
                aria-label={t('inventory.search_placeholder')}
              />
              {hasMore && !loading && (
                <p className="mt-2 text-sm text-muted-foreground">{t('inventory.more_items', { count: PAGE_SIZE })}</p>
              )}
            </div>
            {loading ? (
              <p role="status" className="flex items-center justify-center gap-2 py-8 text-muted-foreground">
                <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
                {t('inventory.loading')}
              </p>
            ) : choices.length > 0 ? (
              <ul className="grid grid-cols-1 gap-3 md:grid-cols-2">
                {choices.map(item => {
                  const chosen = items.find(i => i.item_id === item.id);
                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => add(item)}
                        className={cn(
                          'flex h-full w-full items-start justify-between gap-3 rounded-lg border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                          chosen ? 'border-primary bg-primary/5' : 'hover:bg-muted/50',
                        )}
                      >
                        <span className="min-w-0 text-sm">
                          <span className="block break-words text-base font-medium">{item.name}</span>
                          {item.sku && <span className="block text-muted-foreground">{t('inventory.sku')}: {item.sku}</span>}
                          <span className="block text-muted-foreground">
                            {t('inventory.current_stock')}: {item.track_stock ? `${item.current_stock} ${item.unit_of_measure}` : t('inventory.not_tracked')}
                          </span>
                          <span className="block">
                            {t('inventory.cost')}: {formatCurrencyAmount(item.cost_price || item.unit_price, currency)}
                          </span>
                        </span>
                        {chosen && <Badge className="shrink-0">{t('inventory.quantity_selected', { quantity: chosen.quantity })}</Badge>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <div className="py-8 text-center">
                {search.trim() ? (
                  <p>{t('inventory.no_search_results')}</p>
                ) : (
                  <>
                    <p>{t(consuming ? 'inventory.nothing_to_consume' : 'inventory.no_product_items')}</p>
                    <p className="mt-1 text-sm text-muted-foreground">
                      {t(consuming ? 'inventory.nothing_to_consume_hint' : 'inventory.product_description_empty')}
                    </p>
                  </>
                )}
              </div>
            )}

            {items.length > 0 && (
              <section aria-labelledby="inventory-selected-items" className="space-y-3">
                <h3 id="inventory-selected-items" className="font-medium">{t('inventory.selected_items')} ({items.length})</h3>
                <ul className="divide-y rounded-lg border">
                  {items.map(item => {
                    const name = item.item_name || `#${item.item_id}`;
                    return (
                      <li key={item.item_id} className="grid grid-cols-[1fr_1fr_auto] items-start gap-x-3 gap-y-2 p-3 sm:grid-cols-[1fr_7rem_7rem_7rem_auto]">
                        <div className="col-span-3 min-w-0 sm:col-span-1 sm:pt-7">
                          <p className="break-words font-medium">{name}</p>
                          {item.sku && <p className="text-sm text-muted-foreground">{t('inventory.sku')}: {item.sku}</p>}
                        </div>
                        <NumberField
                          id={`inventory-quantity-${item.item_id}`}
                          label={t('inventory.quantity')}
                          value={item.quantity}
                          onChange={quantity => update(item.item_id, { quantity })}
                          error={item.quantity > 0 ? undefined : t('inventory.quantity_too_low')}
                        />
                        <NumberField
                          id={`inventory-cost-${item.item_id}`}
                          label={t('inventory.cost')}
                          value={item.unit_cost || 0}
                          onChange={unit_cost => update(item.item_id, { unit_cost })}
                        />
                        <p className="order-last col-span-3 text-sm tabular-nums sm:order-none sm:col-span-1 sm:pt-8 sm:text-right">
                          <span className="sm:sr-only">{t('inventory.total')}: </span>
                          {formatCurrencyAmount(item.quantity * (item.unit_cost || 0), currency)}
                        </p>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="mt-6"
                          aria-label={t('inventory.remove_named', { name })}
                          onClick={() => onChange(items.filter(i => i.item_id !== item.item_id))}
                        >
                          <X className="h-4 w-4" aria-hidden="true" />
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              </section>
            )}
          </div>

          <div className="flex items-center justify-between gap-4 border-t p-4 sm:px-6">
            <p className="text-sm font-medium tabular-nums">
              {t('inventory.total')}: {formatCurrencyAmount(total, currency)}
            </p>
            <Button type="button" onClick={() => setOpen(false)}>{t('inventory.done_items')}</Button>
          </div>
        </DialogContent>
      </Dialog>

      {error && id && <p id={`${id}-error`} className="text-sm text-destructive">{error}</p>}

      {items.length > 0 && <InventoryItemsSummary items={items} currency={currency} />}

      {consuming && items.length > 0 && (
        <p className="text-sm text-muted-foreground">{t('inventory.consumption_stock_note')}</p>
      )}
      {!consuming && items.length > 0 && expenseAmount > 0 && Math.abs(total - expenseAmount) > 0.01 && (
        <p className="flex items-start gap-2 text-sm text-warning">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          {t('inventory.purchase_total_mismatch', {
            purchaseTotal: formatCurrencyAmount(total, currency),
            expenseAmount: formatCurrencyAmount(expenseAmount, currency),
          })}
        </p>
      )}
    </div>
  );
}
