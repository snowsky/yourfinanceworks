export const EXPENSE_STATUS_OPTIONS = [
  { value: 'draft',            labelKey: 'expenses.status_draft' },
  { value: 'recorded',         labelKey: 'expenses.status_recorded' },
  { value: 'pending_approval', labelKey: 'expenses.status_pending_approval' },
  { value: 'approved',         labelKey: 'expenses.status_approved' },
  { value: 'rejected',         labelKey: 'expenses.status_rejected' },
  { value: 'resubmitted',      labelKey: 'expenses.status_resubmitted' },
  { value: 'reimbursed',       labelKey: 'expenses.status_reimbursed' },
];

// Statuses a user can pick directly. Approval statuses (pending_approval,
// approved, rejected, resubmitted) are set only by the approval workflow.
const USER_SETTABLE_STATUSES = new Set(['draft', 'recorded', 'reimbursed']);

export const EXPENSE_EDITABLE_STATUS_OPTIONS = EXPENSE_STATUS_OPTIONS.filter(o => USER_SETTABLE_STATUSES.has(o.value));

/** Editable options plus the expense's current status, so the select can show it. */
export const expenseStatusOptionsFor = (current?: string | null) =>
  EXPENSE_STATUS_OPTIONS.filter(o => USER_SETTABLE_STATUSES.has(o.value) || o.value === current);

export const EXPENSE_CATEGORY_OPTIONS = [
  'General',
  'Travel',
  'Meals',
  'Transportation',
  'Software',
  'Supplies',
];

/** True for an amount the API will refuse: negative, NaN or infinite. Empty is not invalid. */
export function isInvalidExpenseAmount(value: unknown): boolean {
  if (value === undefined || value === null || value === '') return false;
  const n = Number(value);
  return !Number.isFinite(n) || n < 0;
}
