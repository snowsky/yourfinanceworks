import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ExpenseTable } from './ExpenseTable';
import type { Expense } from '@/lib/api';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/utils/auth', () => ({ canPerformActions: () => true, canEditExpense: () => true, canDeleteExpense: () => true }));
vi.mock('@/components/approvals/ExpenseApprovalStatus', () => ({ ExpenseApprovalStatus: () => null }));
vi.mock('@/components/ReviewStatusCell', () => ({ ReviewStatusCell: () => null }));
vi.mock('@/components/CreatedAtByCell', () => ({ CreatedAtByCell: () => null }));

describe('expense receipts', () => {
  it('exposes an enabled file input to keyboard users and disables it during upload', () => {
    const noop = vi.fn();
    const props = {
      loading: false, filteredExpenses: [{ id: 42, category: 'Other', amount: 10 } as Expense],
      selectedIds: [], setSelectedIds: noop, isVisible: (key: string) => key === 'receipt',
      getLocale: () => 'en-US', timezone: 'UTC', attachments: {}, setAttachments: noop,
      setAttachmentPreviewOpen: noop, uploadingId: null as number | null, onUpload: noop,
      onRequeue: noop, processingLocks: new Set<number>(), onReviewClick: noop, onRunReview: noop,
      onCancelReview: noop, newLabelValueById: {}, setNewLabelValueById: noop,
      onSetShareExpenseId: noop, onSetExpenseIdToDelete: noop, setExpenses: noop,
    };
    const { rerender } = render(<MemoryRouter><ExpenseTable {...props} /></MemoryRouter>);
    const input = screen.getByLabelText('expenses.upload', { selector: 'input' }) as HTMLInputElement;
    input.focus();
    expect(document.activeElement).toBe(input);
    expect(input.disabled).toBe(false);
    rerender(<MemoryRouter><ExpenseTable {...props} uploadingId={42} /></MemoryRouter>);
    expect(input.disabled).toBe(true);
  });
});
