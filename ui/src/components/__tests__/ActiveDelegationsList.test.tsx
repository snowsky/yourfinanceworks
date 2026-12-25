import { render, screen, fireEvent, within } from '@testing-library/react';
import { addDays, endOfDay, startOfDay } from 'date-fns';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ActiveDelegationsList } from '../approvals/ActiveDelegationsList';
import { approvalApi } from '@/lib/api';

vi.mock('@/lib/api', () => ({ approvalApi: { getDelegations: vi.fn() } }));

const row = (id: number, name: string, from: number, to: number, is_active = true) => ({
  id,
  approver_id: 1,
  delegate_id: id + 10,
  start_date: startOfDay(addDays(new Date(), from)).toISOString(),
  end_date: endOfDay(addDays(new Date(), to)).toISOString(),
  is_active,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  delegate: { id: id + 10, name, email: `${name.toLowerCase()}@example.com` },
});

const rows = [
  row(1, 'Active', -1, 7),
  row(2, 'Expiring', -1, 0),
  row(3, 'Expired', -5, -2),
  row(4, 'Stopped', -1, 7, false),
  row(5, 'Later', 2, 9),
];

describe('ActiveDelegationsList', () => {
  const onEdit = vi.fn();
  const onEnd = vi.fn();
  const show = () => render(<ActiveDelegationsList onEdit={onEdit} onEnd={onEnd} />);
  const rowOf = async (name: string) => (await screen.findByText(`${name.toLowerCase()}@example.com`)).closest('tr')!;

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(approvalApi.getDelegations).mockResolvedValue(rows);
  });

  it.each([
    ['Active', 'Active now', '9 days'],
    ['Expiring', 'Active now', '2 days'],
    ['Expired', 'Finished', '4 days'],
    ['Stopped', 'Ended early', '9 days'],
    ['Later', 'Scheduled', '8 days'],
  ])('shows the state and length of %s', async (name, status, length) => {
    show();
    const cells = within(await rowOf(name));
    expect(cells.getByText(status)).toBeInTheDocument();
    expect(cells.getByText(length)).toBeInTheDocument();
  });

  it('warns on the last day', async () => {
    show();
    expect(within(await rowOf('Expiring')).getByText('Last day is today')).toBeInTheDocument();
    expect(within(await rowOf('Active')).queryByText(/Last day/)).not.toBeInTheDocument();
  });

  it('ends a delegation only after confirming', async () => {
    show();
    await rowOf('Later');
    fireEvent.click(screen.getByRole('button', { name: 'End delegation to Later' }));
    expect(onEnd).not.toHaveBeenCalled();

    fireEvent.click(await screen.findByRole('button', { name: 'End delegation' }));
    expect(onEnd).toHaveBeenCalledWith(5);
  });

  it('offers to end only what has not ended', async () => {
    show();
    await rowOf('Active');
    expect(screen.getAllByRole('button', { name: /^End delegation to/ })).toHaveLength(3);
  });

  it('opens a delegation for changes', async () => {
    show();
    await rowOf('Active');
    fireEvent.click(screen.getByRole('button', { name: 'Change delegation to Active' }));
    expect(onEdit).toHaveBeenCalledWith(rows[0]);
  });

  it('explains an empty list', async () => {
    vi.mocked(approvalApi.getDelegations).mockResolvedValue([]);
    show();
    expect(await screen.findByText('You have no delegations.')).toBeInTheDocument();
  });

  it('offers a retry when loading fails', async () => {
    vi.mocked(approvalApi.getDelegations).mockRejectedValueOnce(new Error('down'));
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(await rowOf('Active')).toBeInTheDocument();
  });
});
