import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const { getPayments } = vi.hoisted(() => ({ getPayments: vi.fn() }));
vi.mock('@/lib/api', () => ({ paymentApi: { getPayments }, settingsApi: {} }));
vi.mock('@/utils/auth', () => ({ getCurrentUser: () => ({ role: 'user', tenant_id: 1 }) }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, options?: { defaultValue?: string }) => options?.defaultValue || key }) }));
vi.mock('@/components/sharing/ShareButton', () => ({ ShareButton: () => null }));
vi.mock('@/components/ui/currency-display', () => ({ CurrencyDisplay: ({ amount, currency }: { amount: number; currency: string }) => <span>{currency} {amount}</span> }));

import Payments from '../Payments';

beforeEach(() => {
  localStorage.setItem('selected_tenant_id', '1');
  getPayments.mockReset().mockResolvedValue({ data: [], count: 0, totals_by_currency: [] });
});

describe('Payments audit regressions', () => {
  it('sends search to the API and distinguishes no matches', async () => {
    render(<MemoryRouter><Payments /></MemoryRouter>);
    fireEvent.change(screen.getByPlaceholderText('payments.search_placeholder'), { target: { value: 'Acme' } });
    await waitFor(() => expect(getPayments).toHaveBeenCalledWith(expect.objectContaining({ search: 'Acme', offset: 0 })));
    expect(await screen.findByText('No matching payments')).toBeInTheDocument();
  });

  it('offers retry after a list request fails', async () => {
    getPayments.mockRejectedValue(new Error('offline'));
    render(<MemoryRouter><Payments /></MemoryRouter>);
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument();
    expect(screen.queryByText(/common.total/)).not.toBeInTheDocument();
  });

  it('shows server totals separately by currency and names row actions', async () => {
    getPayments.mockImplementation(async ({ paymentMethod }: { paymentMethod?: string }) => paymentMethod ? { data: [], count: 0 } : {
      data: [{ id: 7, invoice_id: 1, invoice_number: 'INV-1', client_name: 'Acme', amount: 10, currency: 'USD', payment_method: 'cash', status: 'completed' }],
      count: 15,
      totals_by_currency: [{ currency: 'USD', amount: 100 }, { currency: 'CAD', amount: 50 }],
    });
    render(<MemoryRouter><Payments /></MemoryRouter>);
    expect(await screen.findByText('USD 100')).toBeInTheDocument();
    expect(screen.getByText('CAD 50')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Actions for payment {{id}}' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next page' })).toBeInTheDocument();
  });
});
