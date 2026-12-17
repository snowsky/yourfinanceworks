import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import PaymentCharts from './PaymentCharts';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(cleanup);

const fmt = (amount: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(amount);

it('shows totals per currency and never adds currencies together', () => {
  render(
    <PaymentCharts
      chartData={{
        timeline: [
          { date: '2026-12-01', currency: 'EUR', amount: 1000 },
          { date: '2026-12-02', currency: 'GBP', amount: 500 },
        ],
        by_method: [
          { method: 'bank_transfer', currency: 'EUR', amount: 1000 },
          { method: 'card', currency: 'GBP', amount: 500 },
        ],
        summary: {
          total_payments: 2,
          total_amount: null,
          average_amount: null,
          totals_by_currency: [
            { currency: 'EUR', amount: 1000, count: 1, average: 1000 },
            { currency: 'GBP', amount: 500, count: 1, average: 500 },
          ],
          date_range: { earliest: '2026-12-01', latest: '2026-12-02' },
        },
      }}
    />,
  );
  expect(screen.getAllByText(fmt(1000, 'EUR')).length).toBeGreaterThan(0);
  expect(screen.getAllByText(fmt(500, 'GBP')).length).toBeGreaterThan(0);
  expect(screen.queryByText(fmt(1500, 'USD'))).toBeNull();
  // Each method is 100% of its own currency's total.
  expect(screen.getAllByText('100%')).toHaveLength(2);
});

it('renders chart data saved in older chat messages as USD', () => {
  render(
    <PaymentCharts
      chartData={{
        timeline: [{ date: '2026-12-01', amount: 40 }],
        by_method: [{ method: 'cash', amount: 40 }],
        summary: {
          total_amount: 40,
          total_payments: 1,
          average_amount: 40,
          date_range: { earliest: '2026-12-01', latest: '2026-12-01' },
        },
      }}
    />,
  );
  expect(screen.getAllByText(fmt(40, 'USD')).length).toBeGreaterThan(0);
});

it('does not produce NaN widths when a currency total is zero', () => {
  const { container } = render(
    <PaymentCharts
      chartData={{
        timeline: [],
        by_method: [{ method: 'cash', currency: 'USD', amount: 0 }],
        summary: {
          total_payments: 0,
          total_amount: 0,
          average_amount: 0,
          totals_by_currency: [{ currency: 'USD', amount: 0, count: 0, average: 0 }],
          date_range: { earliest: null, latest: null },
        },
      }}
    />,
  );
  expect(container.innerHTML).not.toContain('NaN');
});
