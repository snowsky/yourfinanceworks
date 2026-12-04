import type { Invoice } from '@/lib/api';

type FetchPage = (status?: string, label?: string, skip?: number, limit?: number) => Promise<{ items: Invoice[]; total: number }>;

export async function fetchAllInvoices(fetchPage: FetchPage, pageSize = 100): Promise<Invoice[]> {
  const invoices: Invoice[] = [];
  let total = 0;
  do {
    const page = await fetchPage(undefined, undefined, invoices.length, pageSize);
    total = page.total;
    if (!page.items.length && invoices.length < total) throw new Error('Incomplete invoice data');
    invoices.push(...page.items);
  } while (invoices.length < total);
  return invoices;
}
