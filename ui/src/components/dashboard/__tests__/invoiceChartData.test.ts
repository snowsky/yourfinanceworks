import { describe, expect, it, vi } from 'vitest';
import { fetchAllInvoices } from '../invoiceChartData';

describe('fetchAllInvoices', () => {
  it('includes invoices beyond the first page', async () => {
    const fetchPage = vi.fn(async (_status, _label, skip: number) => ({
      items: skip === 0 ? [{ id: 1 }, { id: 2 }] : [{ id: 3 }],
      total: 3,
    }));
    const invoices = await fetchAllInvoices(fetchPage as never, 2);
    expect(invoices.map(invoice => invoice.id)).toEqual([1, 2, 3]);
  });

  it('rejects incomplete pagination instead of showing partial totals', async () => {
    const fetchPage = vi.fn(async () => ({ items: [], total: 3 }));
    await expect(fetchAllInvoices(fetchPage as never, 2)).rejects.toThrow();
  });
});
