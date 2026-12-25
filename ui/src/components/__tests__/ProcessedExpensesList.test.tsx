import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ProcessedExpensesList } from '../approvals/ProcessedExpensesList';
import { approvalApi } from '@/lib/api';
import { mockT } from '@/test/mockT';

vi.mock('@/lib/api', () => ({ approvalApi: { getProcessedExpenses: vi.fn() } }));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mockT }) }));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

const expense = (id: number, vendor: string) => ({
  id, vendor, description: vendor, amount: 5, currency: 'USD', category: 'Travel', status: 'approved', date: '2026-12-01',
});
const lastRequest = () => vi.mocked(approvalApi.getProcessedExpenses).mock.lastCall?.[0];

async function choose(box: number, option: string) {
  fireEvent.keyDown(screen.getAllByRole('combobox')[box], { key: 'Enter' });
  fireEvent.keyDown(await screen.findByRole('option', { name: option }), { key: 'Enter' });
}

describe('ProcessedExpensesList', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(approvalApi.getProcessedExpenses).mockResolvedValue({ expenses: [expense(1, 'City Taxi')], total: 25 } as any);
  });

  it('sends the search to the server and returns to the first page', async () => {
    render(<ProcessedExpensesList />);
    await screen.findByText('City Taxi');
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(lastRequest()).toMatchObject({ skip: 10 }));

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'hotel' } });

    await waitFor(() => expect(lastRequest()).toMatchObject({ search: 'hotel', skip: 0 }));
  });

  it('sends the chosen category and sort to the server', async () => {
    render(<ProcessedExpensesList />);
    await screen.findByText('City Taxi');
    expect(lastRequest()).toMatchObject({ sort_by: 'decided_at', sort_order: 'desc' });
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }));

    await choose(0, 'Office Supplies');
    await waitFor(() => expect(lastRequest()).toMatchObject({ category: 'Office Supplies' }));
    await choose(1, 'Amount');
    await waitFor(() => expect(lastRequest()).toMatchObject({ category: 'Office Supplies', sort_by: 'amount' }));
    await choose(0, 'All categories');
    await waitFor(() => expect(lastRequest()?.category).toBeUndefined());
  });

  it('ignores a slow answer to an earlier search', async () => {
    let answerFirst: (value: any) => void = () => {};
    vi.mocked(approvalApi.getProcessedExpenses)
      .mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve; }))
      .mockResolvedValue({ expenses: [expense(2, 'Grand Hotel')], total: 1 } as any);
    render(<ProcessedExpensesList />);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'hotel' } });
    await screen.findByText('Grand Hotel');

    answerFirst({ expenses: [expense(1, 'City Taxi')], total: 1 });
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(screen.queryByText('City Taxi')).not.toBeInTheDocument();
    expect(screen.getByText('Grand Hotel')).toBeInTheDocument();
  });

  it('says nothing matched instead of claiming nothing was processed', async () => {
    render(<ProcessedExpensesList />);
    await screen.findByText('City Taxi');
    vi.mocked(approvalApi.getProcessedExpenses).mockResolvedValue({ expenses: [], total: 0 });

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'zzz' } });

    expect(await screen.findByText('No matching expenses')).toBeInTheDocument();
  });
});
