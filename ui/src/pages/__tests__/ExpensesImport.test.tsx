import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import ExpensesImport from '../ExpensesImport';

const api = vi.hoisted(() => ({ createExpense: vi.fn(), uploadReceipt: vi.fn() }));
vi.mock('@/lib/api', () => ({ expenseApi: api }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } }));

const pdf = (name: string) => new File(['receipt'], name, { type: 'application/pdf' });

describe('Expense import', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    render(<MemoryRouter><ExpensesImport /></MemoryRouter>);
  });

  it('allows keyboard file selection and applies the same limit on drop', async () => {
    const user = userEvent.setup();
    const input = screen.getByLabelText(/click_to_upload/);
    await user.tab();
    await user.tab();
    expect(input).toHaveFocus();
    await user.upload(input, pdf('keyboard.pdf'));
    expect(screen.getByText('keyboard.pdf')).toBeInTheDocument();
    const files = [new File(['bad'], 'invalid.txt', { type: 'text/plain' }),
      ...Array.from({ length: 11 }, (_, i) => pdf(String(i) + '.pdf'))];
    fireEvent.drop(input, { dataTransfer: { files } });
    expect(screen.queryByText('invalid.txt')).toBeNull();
    expect(screen.queryByText('10.pdf')).toBeNull();
    expect(screen.getAllByRole('listitem')).toHaveLength(10);
  });

  it('retries only failed uploads and reuses a previously created expense', async () => {
    api.createExpense.mockResolvedValueOnce({ id: 11 }).mockResolvedValueOnce({ id: 12 });
    api.uploadReceipt.mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('Offline')).mockResolvedValue({});
    const second = pdf('second.pdf');
    fireEvent.drop(screen.getByLabelText(/click_to_upload/), { dataTransfer: { files: [pdf('first.pdf'), second] } });
    const start = screen.getByRole('button', { name: /start_import/ });
    fireEvent.click(start);
    await screen.findByText(/Offline/);
    fireEvent.click(start);
    await waitFor(() => expect(api.uploadReceipt).toHaveBeenCalledTimes(3));
    expect(api.uploadReceipt).toHaveBeenLastCalledWith(12, second);
    expect(api.createExpense).toHaveBeenCalledTimes(2);
  });
});
