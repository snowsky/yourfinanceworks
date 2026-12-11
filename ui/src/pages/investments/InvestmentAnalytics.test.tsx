import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { investmentApi } from '@/lib/api';
import InvestmentAnalytics from './InvestmentAnalytics';

vi.mock('@/lib/api', () => ({ investmentApi: { getAggregatedAnalytics: vi.fn() } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it('shows a retry on failure and renders only data-backed insights after recovery', async () => {
  vi.mocked(investmentApi.getAggregatedAnalytics)
    .mockRejectedValueOnce(new Error('Service unavailable'))
    .mockResolvedValueOnce({
      portfolio_type_filter: 'all',
      portfolio_count: 1,
      total_value: 125,
      total_cost: 100,
      total_gain_loss: 25,
      total_return_percentage: 25,
      unrealized_gain_loss: 25,
      realized_gain_loss: 0,
      asset_allocation: {},
      dividend_income_last_12_months: 0,
    });

  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <InvestmentAnalytics />
      </QueryClientProvider>
    </MemoryRouter>,
  );

  expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load investment analytics.');
  expect(screen.queryByText('$0.00')).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  expect(await screen.findByText('$125.00')).toBeVisible();
  expect(screen.queryByText(/Above Average Return|Allocation Diversified|Rebalancing Suggestion/)).toBeNull();
});
