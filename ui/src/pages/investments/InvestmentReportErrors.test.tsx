import { fireEvent, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { investmentApi } from '@/lib/api';
import CrossPortfolioAnalysis from './CrossPortfolioAnalysis';
import PortfolioPerformance from './PortfolioPerformance';

vi.mock('@/lib/api', () => ({
  investmentApi: {
    get: vi.fn(),
    getPerformance: vi.fn(),
    getCrossPortfolioSummary: vi.fn(),
    getConsolidatedHoldings: vi.fn(),
    getOverlapAnalysis: vi.fn(),
    getExposureReport: vi.fn(),
    getMonthlyComparison: vi.fn(),
  },
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string, fallback?: string) => fallback ?? key, i18n: { language: 'en' } }),
}));

const api = vi.mocked(investmentApi);
const unavailable = new Error('Service unavailable');

function renderReport(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/cross-portfolio" element={<CrossPortfolioAnalysis />} />
          <Route path="/portfolio/:id/performance" element={<PortfolioPerformance />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => vi.resetAllMocks());

it('reports a missing summary and retries it while showing a separately failed section', async () => {
  api.getCrossPortfolioSummary.mockRejectedValueOnce(unavailable).mockResolvedValueOnce({
    total_combined_value: 125, portfolio_count: 1,
  } as Awaited<ReturnType<typeof investmentApi.getCrossPortfolioSummary>>);
  api.getConsolidatedHoldings.mockResolvedValue({ consolidated_holdings: [] });
  api.getOverlapAnalysis.mockRejectedValue(unavailable);
  api.getExposureReport.mockResolvedValue({});
  api.getMonthlyComparison.mockResolvedValue({ portfolios: [] });

  renderReport('/cross-portfolio');
  const summaryError = await screen.findByText('Unable to load the portfolio summary.');
  expect(screen.queryByText('$0.00')).toBeNull();
  expect(await screen.findByText('Unable to load overlap analysis.')).toBeVisible();

  fireEvent.click(within(summaryError.closest('[role="alert"]')!.parentElement!).getByRole('button'));
  expect(await screen.findByText('$125.00')).toBeVisible();
  expect(api.getCrossPortfolioSummary).toHaveBeenCalledTimes(2);
  expect(api.getOverlapAnalysis).toHaveBeenCalledTimes(1);
});

it('retries just the failed performance request and displays the recovered result', async () => {
  api.get.mockResolvedValue({ id: 5, currency: 'USD', name: 'Test portfolio' } as Awaited<ReturnType<typeof investmentApi.get>>);
  api.getPerformance.mockRejectedValueOnce(unavailable).mockResolvedValueOnce({
    total_gain_loss: 25, total_cost: 100, total_return_percentage: 25,
  } as Awaited<ReturnType<typeof investmentApi.getPerformance>>);

  renderReport('/portfolio/5/performance');
  expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load portfolio performance.');
  expect(screen.queryByText('$0.00')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('$100.00')).toBeVisible();
  expect(api.get).toHaveBeenCalledTimes(1);
  expect(api.getPerformance).toHaveBeenCalledTimes(2);
});
