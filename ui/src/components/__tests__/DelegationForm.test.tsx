import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { addDays, endOfDay, startOfDay } from 'date-fns';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { DelegationForm } from '../approvals/DelegationForm';
import { approvalApi } from '@/lib/api';

vi.mock('@/lib/api', () => ({ approvalApi: { getApprovers: vi.fn() } }));

const delegation = {
  id: 1,
  approver_id: 1,
  delegate_id: 2,
  start_date: startOfDay(new Date()).toISOString(),
  end_date: endOfDay(addDays(new Date(), 10)).toISOString(),
  is_active: true,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  delegate: { id: 2, name: 'Jane Smith', email: 'jane@example.com' },
};

describe('DelegationForm', () => {
  const onSubmit = vi.fn();
  const onCancel = vi.fn();
  const show = (props = {}) => render(<DelegationForm onSubmit={onSubmit} onCancel={onCancel} {...props} />);

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(localStorage.getItem).mockReturnValue(JSON.stringify({ id: 1, email: 'me@example.com', role: 'user' }));
    vi.mocked(approvalApi.getApprovers).mockResolvedValue([
      { id: 2, name: 'Jane Smith', email: 'jane@example.com' },
      { id: 3, name: 'Bob Johnson', email: 'bob@example.com' },
    ]);
  });

  const choose = async (name: string) => {
    const select = await screen.findByRole('combobox', { name: 'Stand-in' });
    await waitFor(() => expect(select).toBeEnabled());
    select.focus();
    await userEvent.keyboard('{Enter}');
    (await screen.findByRole('option', { name: new RegExp(name) })).focus();
    await userEvent.keyboard('{Enter}');
  };

  it('delegates the current user\'s own approvals, from the start of the first day to the end of the last', async () => {
    show();
    await choose('Bob Johnson');
    fireEvent.click(screen.getByRole('button', { name: 'Create delegation' }));

    expect(onSubmit).toHaveBeenCalledWith({
      approver_id: 1,
      delegate_id: 3,
      start_date: startOfDay(new Date()).toISOString(),
      end_date: endOfDay(addDays(new Date(), 7)).toISOString(),
      is_active: true,
    });
  });

  it('offers no choice of whose approvals to delegate', async () => {
    show();
    expect(await screen.findAllByRole('combobox')).toHaveLength(1);
  });

  it('asks for a stand-in', async () => {
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Create delegation' }));

    expect(screen.getByText('Choose who will stand in for you.')).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('lets a delegation start today', async () => {
    show();
    await userEvent.click(await screen.findByRole('button', { name: /First day/ }));
    const today = document.querySelector(`[data-day="${new Date().toLocaleDateString('en-CA')}"] button`)
      ?? document.querySelector('[data-today] button, button[name="day"].rdp-day_today, .rdp-today button');

    expect(today).not.toBeNull();
    expect(today).toBeEnabled();
  });

  it('says so when the list of people cannot be loaded', async () => {
    vi.mocked(approvalApi.getApprovers).mockRejectedValue(new Error('down'));
    show();
    expect(await screen.findByText('Could not load the people who can approve.')).toBeInTheDocument();
  });

  it('changes the dates but not the person when editing', async () => {
    show({ delegation });

    expect(screen.getByText(/Jane Smith/)).toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(onSubmit).toHaveBeenCalledWith({
      start_date: delegation.start_date, end_date: delegation.end_date, is_active: true,
    });
  });

  it('refuses a last day that has passed', () => {
    show({ delegation: { ...delegation,
      start_date: startOfDay(addDays(new Date(), -9)).toISOString(),
      end_date: endOfDay(addDays(new Date(), -2)).toISOString() } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(screen.getByText('The last day has already passed.')).toBeInTheDocument();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('can be cancelled, and cannot be sent twice', () => {
    show({ loading: true });
    expect(screen.getByRole('button', { name: 'Create delegation' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onCancel).toHaveBeenCalled();
  });
});
