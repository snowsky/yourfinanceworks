import type { ExpenseChanges, ExpenseInventoryItem } from '@/lib/api/expenses';
import { isInvalidExpenseAmount } from '@/constants/expenses';
import { sumMoney } from '@/lib/money';

/** What the create and edit forms hold. Empty text is '', an empty link is null. */
export interface ExpenseForm {
  amount: number | undefined;
  currency: string;
  expense_date: string;
  category: string;
  vendor: string;
  payment_method: string;
  reference_number: string;
  notes: string;
  status: string;
  labels: string[];
  invoice_id: number | null;
  client_id: number | null;
  receipt_timestamp: string | null;
  receipt_time_extracted: boolean;
  is_inventory_purchase: boolean;
  inventory_items: ExpenseInventoryItem[];
  is_inventory_consumption: boolean;
  consumption_items: ExpenseInventoryItem[];
  /** Worked out by the server. null asks it to work the total out again. */
  total_amount: number | null;
}

export const MAX_EXPENSE_LABELS = 10;
export const MAX_EXPENSE_FILES = 10;

export function toExpenseForm(e: ExpenseChanges): ExpenseForm {
  // Older expenses keep their tag in the single legacy `label` field.
  const labels = e.labels?.length ? e.labels : e.label ? [e.label] : [];
  return {
    amount: e.amount ?? undefined,
    currency: e.currency || 'USD',
    expense_date: e.expense_date ?? '',
    category: e.category || 'General',
    vendor: e.vendor ?? '',
    payment_method: e.payment_method ?? '',
    reference_number: e.reference_number ?? '',
    notes: e.notes ?? '',
    status: e.status || 'recorded',
    labels,
    invoice_id: e.invoice_id ?? null,
    client_id: e.client_id ?? null,
    receipt_timestamp: e.receipt_timestamp ?? null,
    receipt_time_extracted: !!e.receipt_time_extracted,
    is_inventory_purchase: !!e.is_inventory_purchase,
    inventory_items: e.inventory_items ?? [],
    is_inventory_consumption: !!e.is_inventory_consumption,
    consumption_items: e.consumption_items ?? [],
    total_amount: e.total_amount ?? null,
  };
}

/** The form as a new expense, without the values the server works out. */
export function toNewExpense(form: ExpenseForm) {
  const { total_amount: _total, ...rest } = form;
  return {
    ...rest,
    amount: form.amount ?? 0,
    inventory_items: form.is_inventory_purchase ? form.inventory_items : undefined,
    consumption_items: form.is_inventory_consumption ? form.consumption_items : undefined,
  };
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Fields the user filled in, which reading a receipt must not replace. */
export const typedFields = (form: ExpenseForm, initial: ExpenseForm) =>
  (Object.keys(form) as (keyof ExpenseForm)[]).filter(key =>
    key === 'amount' ? !!form.amount : !same(form[key], initial[key]));

// Fields the server checks against each other, so they are sent together.
const SENT_TOGETHER: (keyof ExpenseForm)[][] = [
  ['invoice_id', 'client_id'],
  ['receipt_timestamp', 'receipt_time_extracted'],
  ['is_inventory_purchase', 'inventory_items'],
  ['is_inventory_consumption', 'consumption_items'],
];

/**
 * Only what the user changed, so saving never puts back values that were
 * changed elsewhere (or read from a receipt) since the page was opened.
 */
export function expenseChanges(form: ExpenseForm, saved: ExpenseForm, taxRate?: number | null): ExpenseChanges {
  const changed = new Set(
    (Object.keys(form) as (keyof ExpenseForm)[]).filter(key => !same(form[key], saved[key])),
  );
  for (const group of SENT_TOGETHER) {
    if (group.some(key => changed.has(key))) group.forEach(key => changed.add(key));
  }
  const changes: Record<string, unknown> = {};
  changed.forEach(key => { changes[key] = form[key]; });

  if (changed.has('amount')) changes.amount = form.amount ?? 0;
  if (changed.has('inventory_items') && !form.is_inventory_purchase) changes.inventory_items = null;
  if (changed.has('consumption_items') && !form.is_inventory_consumption) changes.consumption_items = null;
  // Tax follows from the rate; without one, keep the tax that was entered.
  if (changed.has('total_amount') && taxRate != null) changes.tax_amount = null;
  return changes as ExpenseChanges;
}

export const inventoryItemsTotal = (items: ExpenseInventoryItem[]) =>
  sumMoney(items.map(item => item.quantity * (item.unit_cost || 0)));

/** Apply an edit, keeping the values that depend on it in step. */
export function patchExpenseForm(form: ExpenseForm, patch: Partial<ExpenseForm>): ExpenseForm {
  const next = { ...form, ...patch };
  if (patch.expense_date && next.receipt_timestamp) {
    next.receipt_timestamp = `${patch.expense_date}${next.receipt_timestamp.slice(10)}`;
  }
  const itemsChanged = 'consumption_items' in patch || 'is_inventory_consumption' in patch;
  if (itemsChanged && next.is_inventory_consumption && next.consumption_items.length > 0) {
    next.amount = inventoryItemsTotal(next.consumption_items);
  }
  return next;
}

export type ExpenseFormErrors = { amount?: string; inventory?: string };

/**
 * Problems by field, as translation keys. `receiptFillsAmount`: an attached receipt
 * will be read, so the amount may be left empty.
 */
export function expenseFormErrors(form: ExpenseForm, receiptFillsAmount = false): ExpenseFormErrors {
  const errors: ExpenseFormErrors = {};
  if (isInvalidExpenseAmount(form.amount)) {
    errors.amount = 'expenses.amount_invalid';
  } else if (!form.amount && !receiptFillsAmount && !form.is_inventory_consumption) {
    errors.amount = 'expenses.amount_missing';
  }
  const items = form.is_inventory_consumption ? form.consumption_items
    : form.is_inventory_purchase ? form.inventory_items : null;
  if (items?.length === 0) {
    errors.inventory = form.is_inventory_consumption
      ? 'expenses.at_least_one_inventory_item_must_be_selected_for_consumption'
      : 'expenses.purchase_items_required';
  } else if (items?.some(item => !(item.quantity > 0))) {
    errors.inventory = 'inventory.quantity_invalid';
  }
  return errors;
}

/** Move to the first field with a problem. */
export function focusExpenseError(errors: ExpenseFormErrors) {
  document.getElementById(errors.amount ? 'expense-amount' : 'expense-inventory-items')?.focus();
}

/** `HH:MM` of the receipt; the server keeps the printed time as UTC. */
export function receiptTime(timestamp: string | null): string {
  if (!timestamp) return '';
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? '' : date.toISOString().slice(11, 16);
}
