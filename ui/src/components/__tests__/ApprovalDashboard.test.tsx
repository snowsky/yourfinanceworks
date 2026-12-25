import { render as renderPlain, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { vi, describe, it, expect, beforeEach } from 'vitest'
import { ApprovalDashboard } from '../approvals/ApprovalDashboard';
import { approvalApi } from '@/lib/api';

// Mock the API
vi.mock('@/lib/api', () => ({
  approvalApi: {
    getDashboardStats: vi.fn(),
    getPendingInvoiceApprovals: vi.fn(),
  },
}));

// Mock the child components
vi.mock('../approvals/PendingApprovalsList', () => ({
  PendingApprovalsList: ({ onApprovalAction }: { onApprovalAction: () => void }) => (
    <div data-testid="pending-approvals-list">
      <button onClick={onApprovalAction}>Mock Action</button>
    </div>
  ),
}));

vi.mock('../approvals/ProcessedExpensesList', () => ({ ProcessedExpensesList: () => null }));
vi.mock('../approvals/ProcessedInvoicesList', () => ({ ProcessedInvoicesList: () => null }));

// Mock toast
vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
  },
}));

const render = (ui: React.ReactElement) => renderPlain(<MemoryRouter>{ui}</MemoryRouter>);

// The number shown on the statistics card with this title.
const card = (title: string) =>
  within(screen.getAllByText(title).map((el) => el.closest('.rounded-xl, .rounded-lg, .rounded-2xl') as HTMLElement)[0]);

describe('ApprovalDashboard', () => {
  const mockStats = {
    pending_count: 5,
    approved_today: 3,
    rejected_today: 1,
    overdue_count: 2,
    average_approval_time_hours: 24,
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(approvalApi.getPendingInvoiceApprovals).mockResolvedValue({ approvals: [], total: 0 });
  });

  it('renders loading state initially', () => {
    vi.mocked(approvalApi.getDashboardStats).mockImplementation(() => new Promise(() => {}));
    
    const { container } = render(<ApprovalDashboard />);
    
    // Placeholders, not zeros that look like real figures.
    expect(container.querySelectorAll('.animate-pulse').length).toBeGreaterThan(0);
    expect(screen.queryByText('Approved Today')).not.toBeInTheDocument();
  });

  it('displays stats when loaded successfully', async () => {
    vi.mocked(approvalApi.getDashboardStats).mockResolvedValue(mockStats);
    
    render(<ApprovalDashboard />);
    
    await screen.findByText('Approved Today');
    expect(card('Pending Approvals').getByText('5')).toBeInTheDocument();
    expect(card('Approved Today').getByText('3')).toBeInTheDocument();
    expect(card('Rejected Today').getByText('1')).toBeInTheDocument();
    expect(card('Overdue').getByText('2')).toBeInTheDocument();
    expect(card('Avg. Approval Time').getByText('24h')).toBeInTheDocument();
  });

  it('handles API error gracefully', async () => {
    vi.mocked(approvalApi.getDashboardStats).mockRejectedValue(new Error('API Error'));
    
    render(<ApprovalDashboard />);
    
    // It says so rather than showing zeros as if they were real figures.
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load approval statistics');
    expect(screen.queryByText('Approved Today')).not.toBeInTheDocument();
  });

  it('renders pending approvals list', () => {
    vi.mocked(approvalApi.getDashboardStats).mockResolvedValue(mockStats);
    
    render(<ApprovalDashboard />);
    
    expect(screen.getByTestId('pending-approvals-list')).toBeInTheDocument();
    expect(screen.getAllByText('Pending Approvals').length).toBeGreaterThan(0);
  });

  it('refreshes stats when approval action is triggered', async () => {
    vi.mocked(approvalApi.getDashboardStats).mockResolvedValue(mockStats);
    
    render(<ApprovalDashboard />);
    
    await waitFor(() => {
      expect(vi.mocked(approvalApi.getDashboardStats)).toHaveBeenCalledTimes(1);
    });

    // Trigger approval action
    const actionButton = screen.getByText('Mock Action');
    actionButton.click();

    await waitFor(() => {
      expect(vi.mocked(approvalApi.getDashboardStats)).toHaveBeenCalledTimes(2);
    });
  });

  it.each([
    ['Approved Today', 'Pending Approvals', /Expenses and invoices waiting for approval/],
    ['Filter & Sort Options', 'Filter & Sort Options', /Search pending expenses by vendor/],
    ['Items approved or rejected', 'Processed Items', /already been approved or rejected/],
  ])('explains itself on hover (%s)', async (_ready, _title, help) => {
    vi.mocked(approvalApi.getDashboardStats).mockResolvedValue(mockStats);
    render(<ApprovalDashboard />);
    await screen.findByText('Approved Today');
    const target = _title === 'Pending Approvals' ? screen.getAllByText(_title)[0]
      : _title === 'Processed Items' ? document.querySelectorAll('.cursor-help')[1]
      : document.querySelectorAll('.cursor-help')[0];

    await userEvent.hover(target);

    expect(screen.getByText(help)).toBeInTheDocument();
  });

  it('links to the approval reports and delegation, except for viewers', async () => {
    vi.mocked(approvalApi.getDashboardStats).mockResolvedValue(mockStats);
    vi.mocked(localStorage.getItem).mockReturnValue(JSON.stringify({ id: 1, email: 'a@example.com', role: 'user' }));
    const { unmount } = render(<ApprovalDashboard />);
    expect(await screen.findByRole('link', { name: 'Approval Reports & Analytics' })).toHaveAttribute('href', '/approvals/reports');
    expect(screen.getByRole('link', { name: 'Approval delegation' })).toHaveAttribute('href', '/approvals/delegations');
    unmount();

    vi.mocked(localStorage.getItem).mockReturnValue(JSON.stringify({ id: 2, email: 'b@example.com', role: 'viewer' }));
    render(<ApprovalDashboard />);
    await screen.findByText('Approved Today');
    expect(screen.queryByRole('link', { name: 'Approval Reports & Analytics' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Approval delegation' })).not.toBeInTheDocument();
    vi.mocked(localStorage.getItem).mockReset();
  });
});
