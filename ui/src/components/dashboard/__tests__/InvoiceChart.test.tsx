import { Children, isValidElement } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Bar } from 'recharts';
import { InvoiceChart } from '../InvoiceChart';

const getInvoices = vi.hoisted(() => vi.fn());
const chartChildren = vi.hoisted(() => ({ current: undefined as React.ReactNode }));
const translate = vi.hoisted(() => (_key: string, fallback: string) => fallback);
vi.mock('@/lib/api', () => ({ invoiceApi: { getInvoices } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate }) }));
vi.mock('recharts', () => {
  const Container = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  return { BarChart: ({ children }: { children?: React.ReactNode }) => { chartChildren.current = children; return <div>{children}</div>; }, Bar: () => null, XAxis: () => null, YAxis: () => null, Tooltip: () => null, Legend: () => null, ResponsiveContainer: Container, CartesianGrid: () => null };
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

  it('passes bars as direct chart children, since recharts drops bars inside fragments', async () => {
    getInvoices.mockResolvedValue({ items: [
      { id: 1, date: new Date().toISOString(), currency: 'CAD', amount: 50, status: 'paid' },
      { id: 2, date: new Date().toISOString(), currency: 'USD', amount: 70, status: 'pending' },
    ], total: 2 });
    render(<InvoiceChart />);
    await screen.findByText('View chart data');
    const keys = Children.toArray(chartChildren.current)
      .filter((child) => isValidElement(child) && child.type === Bar)
      .map((child) => (child as React.ReactElement<{ dataKey: string }>).props.dataKey);
    expect(keys).toEqual(['paid_CAD', 'partiallyPaid_CAD', 'pending_CAD', 'paid_USD', 'partiallyPaid_USD', 'pending_USD']);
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
