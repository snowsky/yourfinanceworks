import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { InvoiceChart } from '../InvoiceChart';

const getInvoices = vi.hoisted(() => vi.fn());
const translate = vi.hoisted(() => (_key: string, fallback: string) => fallback);
vi.mock('@/lib/api', () => ({ invoiceApi: { getInvoices } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate }) }));
vi.mock('recharts', () => {
  const Container = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  return { BarChart: Container, Bar: () => null, XAxis: () => null, YAxis: () => null, Tooltip: () => null, Legend: () => null, ResponsiveContainer: Container, CartesianGrid: () => null };
});
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

describe('InvoiceChart', () => {
  beforeEach(() => getInvoices.mockReset());

  it('offers currency-labeled totals in a table', async () => {
    getInvoices.mockResolvedValue({ items: [{ id: 1, date: new Date().toISOString(), currency: 'CAD', amount: 50, status: 'paid' }], total: 1 });
    render(<InvoiceChart />);
    await screen.findByText('View chart data');
    fireEvent.click(screen.getByText('View chart data'));
    expect(screen.getByRole('table', { name: 'Invoice totals by month and currency' })).toBeTruthy();
    expect(screen.getAllByText('CAD').length).toBeGreaterThan(0);
    expect(screen.getByText('50')).toBeTruthy();
  });

  it('shows an error and allows retry when invoices cannot load', async () => {
    getInvoices.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ items: [], total: 0 });
    render(<InvoiceChart />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to load invoice data for chart');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(await screen.findByText('View chart data')).toBeTruthy();
  });
});
