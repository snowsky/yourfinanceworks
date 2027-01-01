import type { TFunction } from 'i18next';
import type { InventoryItem } from '@/lib/api';

/** Stock saved for a service that isn't counted, so invoices never run it out. */
export const UNCOUNTED_SERVICE_STOCK = 999999;

export const ITEM_TYPES = ['product', 'material', 'service'] as const;
export const UNITS = [
  'each', 'kg', 'lb', 'liter', 'meter', 'box', 'pack',
  'hours', 'days', 'sessions', 'consultations',
] as const;

export interface ItemValues {
  name: string;
  description: string;
  sku: string;
  category_id: string;
  unit_price: string;
  cost_price: string;
  currency: string;
  track_stock: boolean;
  current_stock: string;
  minimum_stock: string;
  unit_of_measure: string;
  item_type: string;
  is_active: boolean;
}

export type ItemErrors = Partial<Record<keyof ItemValues, string>>;

/** The fields that can show an error, in the order they appear. */
export const ITEM_FIELDS: (keyof ItemValues)[] = [
  'name', 'sku', 'description', 'category_id', 'item_type',
  'unit_price', 'cost_price', 'currency', 'unit_of_measure',
  'current_stock', 'minimum_stock',
];

export const EMPTY_ITEM: ItemValues = {
  name: '',
  description: '',
  sku: '',
  category_id: '',
  unit_price: '',
  cost_price: '',
  currency: '', // the organization's currency until one is chosen
  track_stock: true,
  current_stock: '',
  minimum_stock: '',
  unit_of_measure: 'each',
  item_type: 'product',
  is_active: true,
};

export const toItemValues = (item: InventoryItem): ItemValues => ({
  name: item.name,
  description: item.description || '',
  sku: item.sku || '',
  category_id: item.category_id ? String(item.category_id) : '',
  unit_price: String(item.unit_price),
  cost_price: item.cost_price == null ? '' : String(item.cost_price),
  currency: item.currency,
  track_stock: item.track_stock,
  current_stock: item.track_stock ? String(item.current_stock) : '',
  minimum_stock: item.track_stock ? String(item.minimum_stock) : '',
  unit_of_measure: item.unit_of_measure,
  item_type: item.item_type,
  is_active: item.is_active,
});

const unitFor = (type: string) => (type === 'service' ? 'hours' : 'each');

/** A new item follows its type: services start uncounted and by the hour. A unit already chosen stays. */
export const withItemType = (values: ItemValues, type: string): ItemValues => ({
  ...values,
  item_type: type,
  track_stock: (values.item_type === 'service') === (type === 'service') ? values.track_stock : type !== 'service',
  unit_of_measure: values.unit_of_measure === unitFor(values.item_type) ? unitFor(type) : values.unit_of_measure,
});

const negative = (value: string) => value !== '' && !(Number(value) >= 0);

/** `saved` is the item as loaded; leave it out for a new one. */
export function validateItem(values: ItemValues, t: TFunction, saved?: ItemValues): ItemErrors {
  const errors: ItemErrors = {};
  const name = values.name.trim();
  if (!name) errors.name = t('inventory.validation.name_required');
  else if (name.length > 200) errors.name = t('inventory.validation.too_long', { max: 200 });
  if (values.sku.trim().length > 50) errors.sku = t('inventory.validation.too_long', { max: 50 });
  if (values.description.trim().length > 1000) errors.description = t('inventory.validation.too_long', { max: 1000 });
  if (!(Number(values.unit_price) > 0)) errors.unit_price = t('inventory.validation.price_required');
  if (negative(values.cost_price)) errors.cost_price = t('inventory.validation.not_negative');
  if (values.track_stock) {
    // Emptying a saved count is more likely a slip than "none left"
    const emptied = Boolean(saved?.current_stock) && values.current_stock === '';
    if (emptied || negative(values.current_stock)) errors.current_stock = t('inventory.validation.not_negative');
    if (negative(values.minimum_stock)) errors.minimum_stock = t('inventory.validation.not_negative');
  }
  return errors;
}

function toPayload(values: ItemValues) {
  const { track_stock } = values;
  return {
    name: values.name.trim(),
    // null, not undefined: a field left out of an update keeps its old value
    description: values.description.trim() || null,
    sku: values.sku.trim() || null,
    category_id: values.category_id ? Number(values.category_id) : null,
    unit_price: Number(values.unit_price),
    cost_price: values.cost_price === '' ? null : Number(values.cost_price),
    currency: values.currency,
    track_stock,
    current_stock: track_stock
      ? Number(values.current_stock || 0)
      : values.item_type === 'service' ? UNCOUNTED_SERVICE_STOCK : 0,
    minimum_stock: track_stock ? Number(values.minimum_stock || 0) : 0,
    unit_of_measure: values.unit_of_measure,
    item_type: values.item_type,
    is_active: values.is_active,
  };
}

export type ItemPayload = ReturnType<typeof toPayload>;
export type ItemUpdate = Partial<ItemPayload> & { expected_stock?: number };

export const toCreatePayload = toPayload;

/**
 * Only what the user changed, so a save never puts back stock that was sold,
 * or another person's edit, since the page loaded.
 */
export function toUpdatePayload(values: ItemValues, saved: ItemValues): ItemUpdate {
  const before = toPayload(saved);
  const after = toPayload(values);
  const update: ItemUpdate = Object.fromEntries(
    Object.entries(after).filter(([key, value]) => value !== before[key as keyof ItemPayload]),
  );
  if (values.track_stock !== saved.track_stock) {
    update.current_stock = after.current_stock;
    update.minimum_stock = after.minimum_stock;
  } else if (!values.track_stock) {
    delete update.current_stock;
    delete update.minimum_stock;
  }
  if (update.current_stock !== undefined && saved.track_stock) update.expected_stock = before.current_stock;
  return update;
}

interface ServerRefusal {
  message?: string;
  fieldErrors?: { loc?: unknown[]; msg?: string }[];
  response?: { data?: { detail?: { error_code?: string; details?: { current_stock?: number } } | string } };
}

/** The stock now, when a save was refused because it moved in the meantime. */
export function changedStock(error: unknown): number | undefined {
  const detail = (error as ServerRefusal | null)?.response?.data?.detail;
  if (typeof detail !== 'object' || detail?.error_code !== 'STOCK_CHANGED') return undefined;
  return detail.details?.current_stock;
}

/** Per-field messages from a server refusal, for the fields the form shows. */
export function itemServerErrors(error: unknown, t: TFunction): ItemErrors {
  const refusal = error as ServerRefusal | null;
  const detail = refusal?.response?.data?.detail;
  const code = typeof detail === 'object' ? detail?.error_code : undefined;
  if (code === 'DUPLICATE_SKU' || refusal?.message === 'SKU already exists') {
    return { sku: t('inventory.validation.sku_taken') };
  }
  if (code === 'CATEGORY_NOT_FOUND' || refusal?.message === 'Invalid category') {
    return { category_id: t('inventory.validation.category_gone') };
  }
  const errors: ItemErrors = {};
  for (const { loc, msg } of refusal?.fieldErrors ?? []) {
    const field = loc?.[loc.length - 1] as keyof ItemValues;
    if (msg && ITEM_FIELDS.includes(field)) errors[field] = msg.replace('Value error, ', '');
  }
  return errors;
}
