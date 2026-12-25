import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi, describe, it, expect, beforeEach } from 'vitest'
import { PendingApprovalsList } from '../approvals/PendingApprovalsList';
import { approvalApi } from '@/lib/api';
import { ExpenseApproval } from '@/types';

// Mock the API
vi.mock('@/lib/api', () => ({
  approvalApi: {
    getPendingApprovals: vi.fn(),
    approveExpense: vi.fn(),
    rejectExpense: vi.fn(),
  },
}));

// Mock child components - ApprovalActionButtons removed from component

// Mock toast
vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
    success: vi.fn(),
  },
}));

// Mock date-fns
vi.mock('date-fns', () => ({
  formatDistanceToNow: vi.fn(() => '2 hours'),
}));

// Mock react-router-dom
vi.mock('react-router-dom', () => ({
  useNavigate: vi.fn(() => vi.fn()),
}));

describe('PendingApprovalsList', () => {
  const mockApprovals: ExpenseApproval[] = [
    {
      id: 1,
      expense_id: 101,
      approver_id: 1,
      status: 'pending',
      submitted_at: '2024-01-15T10:00:00Z',
      approval_level: 1,
      is_current_level: true,
      expense: {
        id: 101,
        amount: 150.00,
        currency: 'USD',
        expense_date: '2024-01-14',
        category: 'Travel',
        vendor: 'Uber',
        status: 'pending_approval',
        notes: 'Business trip to client meeting',
      },
      approver: {
        id: 1,
        name: 'John Manager',
        email: 'john@company.com',
      },
    },
    {
      id: 2,
      expense_id: 102,
      approver_id: 1,
      status: 'pending',
      submitted_at: '2024-01-15T09:00:00Z',
      approval_level: 1,
      is_current_level: true,
      expense: {
        id: 102,
        amount: 75.50,
        currency: 'USD',
        expense_date: '2024-01-13',
        category: 'Meals',
        vendor: 'Restaurant ABC',
        status: 'pending_approval',
      },
    },
  ];

  const mockApiResponse = {
    approvals: mockApprovals,
    total: 2,
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders loading state initially', () => {
    vi.mocked(approvalApi.getPendingApprovals).mockImplementation(() => new Promise(() => {}));
    
    const { container } = render(<PendingApprovalsList />);
    
    expect(container.querySelectorAll('.animate-pulse').length).toBeGreaterThan(0);
    expect(screen.queryByText('No pending approvals')).not.toBeInTheDocument();
  });

  it('displays approvals when loaded successfully', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue(mockApiResponse);
    
    render(<PendingApprovalsList />);
    
    await waitFor(() => {
      expect(screen.getByText('USD 150.00')).toBeInTheDocument();
      expect(screen.getByText('Travel')).toBeInTheDocument();
      expect(screen.getByText('Uber')).toBeInTheDocument();
      expect(screen.getByText('Business trip to client meeting')).toBeInTheDocument();
      
      expect(screen.getByText('USD 75.50')).toBeInTheDocument();
      expect(screen.getByText('Meals')).toBeInTheDocument();
      expect(screen.getByText('Restaurant ABC')).toBeInTheDocument();
    });
  });

  it('handles search functionality', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue(mockApiResponse);
    
    render(<PendingApprovalsList />);
    
    await waitFor(() => {
      expect(screen.getByText('Uber')).toBeInTheDocument();
      expect(screen.getByText('Restaurant ABC')).toBeInTheDocument();
    });

    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue({ approvals: [mockApprovals[0]], total: 1 });
    await userEvent.type(screen.getByRole('textbox', { name: /search/i }), 'Uber');

    // The server does the matching.
    await waitFor(() => {
      expect(vi.mocked(approvalApi.getPendingApprovals)).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: 'Uber', offset: 0 })
      );
      expect(screen.queryByText('Restaurant ABC')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Uber')).toBeInTheDocument();
  });

  it('handles sorting functionality', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue(mockApiResponse);
    
    render(<PendingApprovalsList />);
    
    const sortSelect = await screen.findByRole('combobox', { name: /sort by/i });
    expect(sortSelect).toHaveTextContent('Date Submitted');
    sortSelect.focus();
    await userEvent.keyboard('{Enter}');
    screen.getByRole('option', { name: 'Amount' }).focus();
    await userEvent.keyboard('{Enter}');

    await waitFor(() => {
      expect(vi.mocked(approvalApi.getPendingApprovals)).toHaveBeenCalledWith(
        expect.objectContaining({
          sort_by: 'amount',
          sort_order: 'asc',
        })
      );
    });
  });

  it('handles filter functionality', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue(mockApiResponse);
    
    render(<PendingApprovalsList />);
    
    await waitFor(() => {
      expect(screen.getByText('Filters')).toBeInTheDocument();
    });

    // Open filters
    const filtersButton = screen.getByText('Filters');
    await userEvent.click(filtersButton);

    // Set category filter
    const categoryInput = screen.getByPlaceholderText('Filter by category');
    await userEvent.type(categoryInput, 'Travel');

    await waitFor(() => {
      expect(vi.mocked(approvalApi.getPendingApprovals)).toHaveBeenCalledWith(
        expect.objectContaining({
          category: 'Travel',
        })
      );
    });
  });


  it('displays empty state when no approvals', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue({ approvals: [], total: 0 });
    
    render(<PendingApprovalsList />);
    
    await waitFor(() => {
      expect(screen.getByText('No pending approvals')).toBeInTheDocument();
    });
  });

  it('handles pagination correctly', async () => {
    const largeResponse = {
      approvals: mockApprovals,
      total: 25, // More than page size
    };
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue(largeResponse);
    
    render(<PendingApprovalsList />);
    
    await waitFor(() => {
      expect(screen.getByText('Showing 1 to 10 of 25 approvals')).toBeInTheDocument();
      expect(screen.getByText('Next')).toBeInTheDocument();
    });

    const nextButton = screen.getByText('Next');
    await userEvent.click(nextButton);

    await waitFor(() => {
      expect(vi.mocked(approvalApi.getPendingApprovals)).toHaveBeenCalledWith(
        expect.objectContaining({
          offset: 10,
        })
      );
    });
  });

  it('handles API error gracefully', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockRejectedValue(new Error('API Error'));
    
    render(<PendingApprovalsList />);
    
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load pending expenses');
    expect(screen.queryByText('No pending approvals')).not.toBeInTheDocument();
  });

  it('says whose approval it is when standing in', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue({
      approvals: [{ ...mockApprovals[0], on_behalf_of: 'Ann Approver' }], total: 1,
    } as never);
    render(<PendingApprovalsList />);
    expect(await screen.findByText('For Ann Approver')).toBeInTheDocument();
  });
});
