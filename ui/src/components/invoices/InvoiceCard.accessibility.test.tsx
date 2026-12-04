import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@/test/test-utils';
import { InvoiceCard } from './InvoiceCard';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, options?: any) => options?.number ? `Actions for ${options.number}` : key }) }));

describe('invoice card actions', () => {
  it('exposes a named action menu without requiring hover', () => {
    const invoice = { id: 7, number: 'INV-7', client_name: 'Example', amount: 10, paid_amount: 0, currency: 'USD', status: 'draft', created_at: '2026-01-01', due_date: '2026-01-02' } as any;
    render(<InvoiceCard invoice={invoice} />);
    const menu = screen.getByRole('button', { name: /actions.*INV-7/i });
    expect(menu).not.toHaveClass('opacity-0');
  });
});
