import { render, screen } from '@testing-library/react';
import { format } from 'date-fns';
import { expect, it, vi } from 'vitest';
import { BulkExpenseModal } from '../BulkExpenseModal';

vi.mock('@/lib/api', () => ({ expenseApi: {} }));
vi.mock('@/components/ui/currency-selector', () => ({ CurrencySelector: () => null }));
vi.mock('@/components/markdown/MarkdownEditor', () => ({ MarkdownEditor: () => null }));

// Only fails west of UTC, where a bare date read as UTC shows the day before.
it('starts on today, as shown on the date button', () => {
  render(<BulkExpenseModal open onOpenChange={vi.fn()} onSuccess={vi.fn()} />);

  expect(screen.getByRole('button', { name: format(new Date(), 'PPP') })).toBeInTheDocument();
});
