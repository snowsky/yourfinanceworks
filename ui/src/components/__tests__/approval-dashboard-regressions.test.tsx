import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApprovalDashboard } from '../approvals/ApprovalDashboard';
import { approvalApi } from '@/lib/api';
vi.mock('@/lib/api', () => ({ approvalApi: { getDashboardStats: vi.fn(), getPendingInvoiceApprovals: vi.fn(), rejectInvoice: vi.fn() } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, fallback: unknown) => typeof fallback === 'string' ? fallback : (fallback as {defaultValue?: string})?.defaultValue || key }) }));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));
vi.mock('../approvals/PendingApprovalsList', () => ({ PendingApprovalsList: () => null }));
vi.mock('../approvals/ProcessedExpensesList', () => ({ ProcessedExpensesList: () => null }));
vi.mock('../approvals/ProcessedInvoicesList', () => ({ ProcessedInvoicesList: () => null }));
vi.mock('@/components/help/ApprovalHelpTooltips', () => ({ default: ({children}: {children: React.ReactNode}) => children, HelpTooltip: ({children}: {children: React.ReactNode}) => children, QuickHelp: () => null }));
const invoice = { id: 1, invoice_id: 2, invoice_number: 'INV-2', client_name: 'Client', amount: 100, currency: 'USD', submitted_at: '2024-01-01', status: 'pending', approver_id: 1, approval_level: 1 };
describe('approval dashboard', () => {
 beforeEach(() => { vi.resetAllMocks(); vi.mocked(approvalApi.getDashboardStats).mockResolvedValue({pending_count:1, approved_today:0, rejected_today:0, overdue_count:0, average_approval_time_hours:0}); vi.mocked(approvalApi.getPendingInvoiceApprovals).mockResolvedValue({approvals:[invoice], total: 21} as never); });
 it('asks for a reason before rejecting and sends that reason', async () => {
  vi.mocked(approvalApi.rejectInvoice).mockResolvedValue({} as never);
  render(<MemoryRouter><ApprovalDashboard /></MemoryRouter>);
  await userEvent.click(screen.getAllByRole('tab', {name:'Invoices'})[0]);
  fireEvent.click(await screen.findByRole('button', {name:'Reject'}));
  expect(approvalApi.rejectInvoice).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Rejection reason'), {target:{value:'Incorrect amount'}});
  fireEvent.click(screen.getByRole('button', {name:'Reject invoice'}));
  await waitFor(() => expect(approvalApi.rejectInvoice).toHaveBeenCalledWith(1, 'Incorrect amount', ''));
 });
 it('requests the next invoice page', async () => {
  render(<MemoryRouter><ApprovalDashboard /></MemoryRouter>);
  await userEvent.click(screen.getAllByRole('tab', {name:'Invoices'})[0]);
  fireEvent.click(await screen.findByRole('button', {name:'Next'}));
  await waitFor(() => expect(approvalApi.getPendingInvoiceApprovals).toHaveBeenLastCalledWith({limit:10, offset:10, search:''}));
 });
 it('says whose approval it is when standing in', async () => {
  vi.mocked(approvalApi.getPendingInvoiceApprovals).mockResolvedValue({approvals:[{...invoice, on_behalf_of:'Ann Approver'}], total: 1} as never);
  render(<MemoryRouter><ApprovalDashboard /></MemoryRouter>);
  await userEvent.click(screen.getAllByRole('tab', {name:'Invoices'})[0]);
  expect(await screen.findByText(/^For /)).toBeInTheDocument();
 });
});
