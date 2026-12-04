import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ExpenseFilters } from './ExpenseFilters';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

describe('expense filters', () => {
  it('provides persistent accessible names for filters and page size', () => {
    const noop = vi.fn();
    render(<ExpenseFilters searchQuery="coffee" setSearchQuery={noop} categoryFilter="all" setCategoryFilter={noop}
      categoryOptions={[]} labelFilter="tax" setLabelFilter={noop} statusFilter="all" setStatusFilter={noop}
      unlinkedOnly={false} setUnlinkedOnly={noop} pageSize={50} setPageSize={noop} setPage={noop}
      isVisible={() => true} toggle={noop} reset={noop} hiddenCount={0} />);
    expect(screen.getByRole('textbox', { name: 'expenses.search_placeholder' })).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'expenses.filter_by_label' })).toBeTruthy();
    expect(screen.getByRole('combobox', { name: 'expenses.filter_by_category' })).toBeTruthy();
    expect(screen.getByRole('combobox', { name: 'expenses.status_filter_label' })).toBeTruthy();
    expect(screen.getByRole('combobox', { name: 'common.page_size' })).toBeTruthy();
  });
});
