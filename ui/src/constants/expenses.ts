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

// The changes the server accepts by hand (can_transition_to in api/core/constants/expense_status.py).
const NEXT_STATUSES: Record<string, string[]> = {
  draft: ['recorded'],
  recorded: ['reimbursed'],
  rejected: ['draft'],
};

/** The expense's current status plus those it can be changed to. */
export const expenseStatusOptionsFor = (current?: string | null) =>
  current
    ? EXPENSE_STATUS_OPTIONS.filter(o => o.value === current || NEXT_STATUSES[current]?.includes(o.value))
    : EXPENSE_EDITABLE_STATUS_OPTIONS;

export const EXPENSE_CATEGORY_OPTIONS = [
  'General',
  'Travel',
  'Meals',
  'Transportation',
  'Software',
  'Supplies',
];

/** The standard categories, plus the expense's own when it has another one (e.g. after a merge). */
export const expenseCategoryOptionsFor = (current?: string | null) =>
  !current || EXPENSE_CATEGORY_OPTIONS.includes(current) ? EXPENSE_CATEGORY_OPTIONS : [...EXPENSE_CATEGORY_OPTIONS, current];

/** True for an amount the API will refuse: negative, NaN or infinite. Empty is not invalid. */
export function isInvalidExpenseAmount(value: unknown): boolean {
  if (value === undefined || value === null || value === '') return false;
  const n = Number(value);
  return !Number.isFinite(n) || n < 0;
}
