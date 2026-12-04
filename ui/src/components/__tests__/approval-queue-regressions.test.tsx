import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { PendingApprovalsList } from '../approvals/PendingApprovalsList';
import { approvalApi } from '@/lib/api';
vi.mock('@/lib/api', () => ({ approvalApi: { getPendingApprovals: vi.fn() } }));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));
describe('pending approval queue recovery', () => {
  beforeEach(() => vi.resetAllMocks());
  it('offers a retry instead of claiming the queue is empty after a failure', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ approvals: [], total: 0 });
    render(<PendingApprovalsList />);
    fireEvent.click(await screen.findByRole('button', { name: /retry/i }));
    await waitFor(() => expect(approvalApi.getPendingApprovals).toHaveBeenCalledTimes(2));
  });
  it('sends search to the server and labels sort direction', async () => {
    vi.mocked(approvalApi.getPendingApprovals).mockResolvedValue({ approvals: [], total: 0 });
    render(<PendingApprovalsList />);
    const search = await screen.findByRole('textbox', { name: /search/i });
    fireEvent.change(search, { target: { value: 'Uber' } });
    await waitFor(() => expect(approvalApi.getPendingApprovals).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'Uber', offset: 0 })));
    expect(screen.getByRole('button', { name: /sort.*(ascending|descending)/i })).toBeInTheDocument();
  });
});
