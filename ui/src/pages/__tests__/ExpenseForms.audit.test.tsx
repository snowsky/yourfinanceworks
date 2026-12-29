import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { InventoryItemsField } from '@/components/inventory/InventoryItemsField';
import { expenseStatusOptionsFor } from '@/constants/expenses';
import * as api from '@/lib/api';
import { expenseChanges, patchExpenseForm, toExpenseForm } from '@/lib/expenseForm';
import { render } from '@/test/test-utils';
import ExpensesEdit from '../ExpensesEdit';
import ExpensesNew from '../ExpensesNew';

const navigate = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api', () => ({
  expenseApi: {
    createExpense: vi.fn(), updateExpense: vi.fn(), getExpense: vi.fn(), listAttachments: vi.fn(),
    uploadReceipt: vi.fn(), deleteAttachment: vi.fn(), reprocessExpense: vi.fn(),
    downloadAttachmentBlob: vi.fn(),
  },
  approvalApi: { submitForApproval: vi.fn(), getApprovers: vi.fn() },
  linkApi: { getInvoicesBasic: vi.fn() },
  clientApi: { getClients: vi.fn() },
  inventoryApi: { getItems: vi.fn() },
  currencyApi: { getSupportedCurrencies: vi.fn().mockResolvedValue([]) },
  getErrorMessage: (e: Error) => e.message,
}));
vi.mock('react-router-dom', async () => ({
  ...(await vi.importActual('react-router-dom')),
  useParams: () => ({ id: '7' }),
  useNavigate: () => navigate,
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }));
vi.mock('@/utils/auth', () => ({ canEditExpense: () => true }));

const mocked = vi.mocked;
const expense = {
  id: 7, amount: 100, tax_rate: 10, tax_amount: 10, total_amount: 110, currency: 'USD', category: 'Merged',
  vendor: 'Rail Co', status: 'recorded', expense_date: '2026-12-01', invoice_id: 3, client_id: 5,
  client_name: 'Acme', created_at: '', updated_at: '',
};
const pdf = (name: string) => new File(['%PDF'], name, { type: 'application/pdf' });
const fileInput = () => document.querySelector<HTMLInputElement>('input[type=file]')!;
const saveButton = () => screen.getAllByRole('button', { name: 'Save Changes' })[0];

beforeEach(() => {
  vi.clearAllMocks();
  mocked(api.expenseApi.getExpense).mockResolvedValue(expense);
  mocked(api.expenseApi.listAttachments).mockResolvedValue([]);
  mocked(api.expenseApi.updateExpense).mockResolvedValue(expense);
  mocked(api.expenseApi.createExpense).mockResolvedValue({ ...expense, id: 42 });
  mocked(api.expenseApi.uploadReceipt).mockResolvedValue({});
  mocked(api.linkApi.getInvoicesBasic).mockResolvedValue([{ id: 3, number: 'INV-3', client_id: 5, client_name: 'Acme' }] as never);
  mocked(api.clientApi.getClients).mockResolvedValue({ items: [{ id: 5, name: 'Acme' }] } as never);
  mocked(api.approvalApi.getApprovers).mockResolvedValue([{ id: 9, name: 'Pat', email: 'pat@example.com' }] as never);
});

describe('what an edit sends', () => {
  const saved = toExpenseForm(expense);

  it('sends only changed fields, with the ones checked against them', () => {
    expect(expenseChanges(saved, saved)).toEqual({});
    expect(expenseChanges({ ...saved, amount: 250 }, saved, 10)).toEqual({ amount: 250 });
    expect(expenseChanges({ ...saved, invoice_id: null }, saved)).toEqual({ invoice_id: null, client_id: 5 });
    expect(expenseChanges({ ...saved, total_amount: null }, saved, 10)).toEqual({ total_amount: null, tax_amount: null });
    expect(expenseChanges({ ...saved, total_amount: null }, saved, null)).toEqual({ total_amount: null });
  });

  it('moves the receipt time to a new date and totals consumed items', () => {
    const timed = { ...saved, receipt_timestamp: '2026-12-01T14:30:00Z' };
    expect(patchExpenseForm(timed, { expense_date: '2026-12-05' }).receipt_timestamp).toBe('2026-12-05T14:30:00Z');
    const items = [{ item_id: 1, quantity: 0.5, unit_cost: 4 }];
    expect(patchExpenseForm({ ...saved, is_inventory_consumption: true }, { consumption_items: items }).amount).toBe(2);
  });

  it('offers only statuses the server accepts', () => {
    const values = (status?: string) => expenseStatusOptionsFor(status).map(o => o.value);
    expect(values('recorded')).toEqual(['recorded', 'reimbursed']);
    expect(values('draft')).toEqual(['draft', 'recorded']);
    expect(values('reimbursed')).toEqual(['reimbursed']);
    expect(values()).toEqual(['draft', 'recorded', 'reimbursed']);
  });
});

describe('ExpensesEdit', () => {
  it('shows an error with a retry, not a blank form, when loading fails', async () => {
    mocked(api.expenseApi.getExpense).mockRejectedValueOnce(new Error('boom'));
    render(<ExpensesEdit />);
    expect(await screen.findByRole('alert')).toHaveTextContent('boom');
    expect(screen.queryByLabelText('Amount')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByLabelText('Amount')).toHaveValue(100);
  });

  it('keeps an unlisted category and sends only the edit', async () => {
    render(<ExpensesEdit />);
    const vendor = await screen.findByLabelText('Vendor');
    expect(screen.getByLabelText('Category')).toHaveTextContent('Merged');
    await userEvent.type(vendor, ' Ltd');
    await userEvent.click(saveButton());
    await waitFor(() => expect(api.expenseApi.updateExpense).toHaveBeenCalledWith(7, { vendor: 'Rail Co Ltd' }));
    expect(navigate).toHaveBeenCalledWith('/expenses');
  });

  it('stays, names the file and keeps only it for a retry when an upload fails', async () => {
    mocked(api.expenseApi.uploadReceipt).mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('too large'));
    render(<ExpensesEdit />);
    await screen.findByLabelText('Amount');
    fireEvent.change(fileInput(), { target: { files: [pdf('good.pdf'), pdf('bad.pdf')] } });
    await screen.findByText('bad.pdf');
    await userEvent.click(saveButton());
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('bad.pdf'), expect.anything()));
    expect(toast.success).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.queryByText('good.pdf')).not.toBeInTheDocument();
    expect(screen.getByText('bad.pdf')).toBeInTheDocument();
  });

  it('needs an amount even with a receipt, which is not read after an edit', async () => {
    mocked(api.expenseApi.listAttachments).mockResolvedValue([{ id: 1, filename: 'r.pdf' }]);
    render(<ExpensesEdit />);
    await userEvent.clear(await screen.findByLabelText('Amount'));
    await userEvent.click(saveButton());
    expect(screen.getByLabelText('Amount')).toHaveAccessibleDescription(/Amount is required/);
    expect(api.expenseApi.updateExpense).not.toHaveBeenCalled();
  });

  it('gives focus back to Save when saving fails, and to the field after removing a label', async () => {
    mocked(api.expenseApi.getExpense).mockResolvedValue({ ...expense, labels: ['one'] });
    mocked(api.expenseApi.updateExpense).mockRejectedValue(new Error('boom'));
    render(<ExpensesEdit />);
    await screen.findByLabelText('Amount');
    await userEvent.click(screen.getByRole('button', { name: 'Remove one' }));
    expect(screen.getByLabelText('Labels')).toHaveFocus();
    await userEvent.click(saveButton());
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('boom'));
    await waitFor(() => expect(saveButton()).toHaveFocus());
  });

  it('gives focus back to the save button when the approval dialog is cancelled', async () => {
    render(<ExpensesEdit />);
    await userEvent.click(await screen.findByLabelText('Submit this expense for approval after saving changes'));
    screen.getByRole('combobox', { name: /select approver/i }).focus();
    await userEvent.keyboard('{Enter}');
    (await screen.findByRole('option', { name: /Pat/ })).focus();
    await userEvent.keyboard('{Enter}');
    const save = screen.getAllByRole('button', { name: /Save & Submit/ })[1];
    await userEvent.click(save);
    await screen.findByRole('dialog', { name: 'Submit for Approval' });
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(save).toHaveFocus());
  });

  it('saves a label that was typed but not added, without moving the page', async () => {
    render(<ExpensesEdit />);
    await userEvent.type(await screen.findByLabelText('Labels'), 'trip');
    await userEvent.tab();
    expect(screen.queryByRole('button', { name: 'Remove trip' })).not.toBeInTheDocument();
    await userEvent.click(saveButton());
    await waitFor(() => expect(api.expenseApi.updateExpense).toHaveBeenCalledWith(7, { labels: ['trip'] }));
  });

  it('hides the upload area when all file slots are used', async () => {
    mocked(api.expenseApi.listAttachments).mockResolvedValue(
      Array.from({ length: 10 }, (_, i) => ({ id: i + 1, filename: `${i}.pdf` })));
    render(<ExpensesEdit />);
    expect(await screen.findByText(/No more files can be added/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'browse' })).not.toBeInTheDocument();
  });

  it('asks before leaving or reprocessing with unsaved edits', async () => {
    mocked(api.expenseApi.listAttachments).mockResolvedValue([{ id: 1, filename: 'r.pdf' }]);
    render(<ExpensesEdit />);
    await userEvent.type(await screen.findByLabelText('Vendor'), 'x');
    await userEvent.click(screen.getByRole('button', { name: 'Process Again' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(api.expenseApi.reprocessExpense).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getAllByRole('button')[0]);
    await userEvent.click(screen.getByRole('button', { name: 'Back to Expenses' }));
    expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe('saved attachments', () => {
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    mocked(api.expenseApi.listAttachments).mockResolvedValue([{ id: 1, filename: 'r.png' }]);
  });

  it('previews one in a dialog that Escape closes', async () => {
    mocked(api.expenseApi.downloadAttachmentBlob).mockResolvedValue({ blob: new Blob(['x']), contentType: 'image/png' });
    render(<ExpensesEdit />);
    await userEvent.click(await screen.findByRole('button', { name: 'Preview r.png' }));
    expect(await screen.findByRole('img', { name: 'r.png' })).toHaveAttribute('src', 'blob:x');
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:x');
  });

  it('deletes one only on save, and keeps it pending if that fails', async () => {
    mocked(api.expenseApi.deleteAttachment).mockRejectedValueOnce(new Error('no'));
    render(<ExpensesEdit />);
    await userEvent.click(await screen.findByRole('button', { name: 'Remove r.png' }));
    expect(api.expenseApi.deleteAttachment).not.toHaveBeenCalled();
    await userEvent.click(saveButton());
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('r.png'), expect.anything()));
    expect(screen.getByRole('button', { name: 'Keep r.png' })).toBeInTheDocument();
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe('ExpensesNew', () => {
  it('marks and focuses the amount when it is missing', async () => {
    render(<ExpensesNew />);
    await userEvent.click(await screen.findByRole('button', { name: 'Create Expense' }));
    const amount = screen.getByLabelText('Amount');
    expect(amount).toHaveFocus();
    expect(amount).toHaveAttribute('aria-invalid', 'true');
    expect(amount).toHaveAccessibleDescription(/Amount is required/);
  });

  it('goes to the created expense, without a second one, when approval is cancelled', async () => {
    render(<ExpensesNew />);
    await userEvent.type(await screen.findByLabelText('Amount'), '77');
    await userEvent.click(screen.getByLabelText('Submit this expense for approval after creation'));
    expect(screen.queryByText(/leave this empty/)).not.toBeInTheDocument(); // an approver needs an amount
    screen.getByRole('combobox', { name: /select approver/i }).focus();
    await userEvent.keyboard('{Enter}');
    (await screen.findByRole('option', { name: /Pat/ })).focus();
    await userEvent.keyboard('{Enter}');
    await userEvent.click(screen.getByRole('button', { name: 'Create & Submit for Approval' }));
    const dialog = await screen.findByRole('dialog', { name: 'Submit for Approval' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(navigate).toHaveBeenCalledWith('/expenses/edit/42', { replace: true });
    expect(api.expenseApi.createExpense).toHaveBeenCalledTimes(1);
  });

  it('says which fields were typed, so reading the receipt keeps them', async () => {
    render(<ExpensesNew />);
    await userEvent.type(await screen.findByLabelText('Amount'), '88');
    await userEvent.type(screen.getByLabelText('Vendor'), 'Typed');
    fireEvent.change(fileInput(), { target: { files: [pdf('a.pdf')] } });
    await screen.findByText('a.pdf');
    await userEvent.click(screen.getByRole('button', { name: 'Create Expense' }));
    await waitFor(() => expect(api.expenseApi.createExpense).toHaveBeenCalledWith(
      expect.objectContaining({ amount: 88, typed_fields: ['amount', 'vendor'] })));
  });

  it('removes every selected file at once', async () => {
    render(<ExpensesNew />);
    await screen.findByLabelText('Amount');
    fireEvent.change(fileInput(), { target: { files: [pdf('a.pdf'), pdf('b.pdf'), pdf('c.pdf')] } });
    await screen.findByText('c.pdf');
    await userEvent.click(screen.getByRole('button', { name: 'Select' }));
    for (const name of ['a.pdf', 'b.pdf', 'c.pdf']) await userEvent.click(screen.getByRole('checkbox', { name }));
    await userEvent.click(screen.getByRole('button', { name: /Remove \(3\)/ }));
    expect(screen.queryByText(/\.pdf$/)).not.toBeInTheDocument();
  });

  it('warns about a possible duplicate', async () => {
    mocked(api.expenseApi.createExpense).mockResolvedValue({ ...expense, id: 42, potential_duplicate_id: 6 });
    render(<ExpensesNew />);
    await userEvent.type(await screen.findByLabelText('Amount'), '5');
    await userEvent.click(screen.getByRole('button', { name: 'Create Expense' }));
    await waitFor(() => expect(toast.warning).toHaveBeenCalledWith(expect.stringContaining('#6'), expect.anything()));
  });
});

describe('InventoryItemsField', () => {
  it('works by keyboard and accepts quantities below 1', async () => {
    mocked(api.inventoryApi.getItems).mockResolvedValue({
      items: [{ id: 1, name: 'Coffee', unit_price: 5, cost_price: 4, track_stock: true, current_stock: 9, unit_of_measure: 'each', is_active: true }],
      has_more: true,
    } as never);
    const onChange = vi.fn();
    const { rerender } = render(<InventoryItemsField mode="consumption" items={[]} onChange={onChange} currency="USD" />);
    await userEvent.click(screen.getByRole('button', { name: 'Select Inventory Items' }));
    (await screen.findByRole('button', { name: /Coffee/ })).focus();
    await userEvent.keyboard('{Enter}');
    expect(screen.getByText(/first 100 items/)).toBeInTheDocument();
    const [added] = onChange.mock.lastCall![0];
    expect(added).toMatchObject({ item_id: 1, quantity: 1, unit_cost: 4 });

    await userEvent.type(screen.getByRole('searchbox'), 'cof');
    await waitFor(() => expect(api.inventoryApi.getItems).toHaveBeenLastCalledWith(
      { limit: 100, is_active: true, track_stock: true, query: 'cof' }));

    onChange.mockImplementation(items => rerender(
      <InventoryItemsField mode="consumption" items={items} onChange={onChange} currency="USD" />));
    onChange([added]);
    const quantity = await screen.findByLabelText('Quantity');
    await userEvent.clear(quantity);
    expect(screen.getByText('Must be more than 0')).toBeInTheDocument();
    await userEvent.type(quantity, '0.5');
    expect(quantity).toHaveValue(0.5);
    expect(onChange.mock.lastCall![0][0].quantity).toBe(0.5);
  });
});
