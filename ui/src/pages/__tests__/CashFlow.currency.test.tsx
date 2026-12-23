import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CashFlowTabContent } from '../CashFlow';

const api = vi.hoisted(() => ({
  getForecast: vi.fn(),
  getRunway: vi.fn(),
  getAlerts: vi.fn(),
  getThresholds: vi.fn(),
  runScenario: vi.fn(),
  updateThresholds: vi.fn(),
}));
vi.mock('@/lib/api/cashflow', () => ({ cashflowApi: api }));
vi.mock('@/lib/api', () => ({ getErrorMessage: () => 'error' }));
vi.mock('@/contexts/FeatureContext', () => ({ useFeatures: () => ({ isFeatureEnabled: () => true }) }));
vi.mock('recharts', () => {
  const Empty = () => null;
  return { AreaChart: Empty, Area: Empty, XAxis: Empty, YAxis: Empty, CartesianGrid: Empty,
    Tooltip: Empty, ResponsiveContainer: Empty, ReferenceLine: Empty, BarChart: Empty, Bar: Empty, Legend: Empty };
});

const forecast = (currency: string, currencies: string[]) => ({
  currency, currencies, period: '30d', start_date: '2027-01-01', end_date: '2027-01-31',
  current_balance: 0, projected_end_balance: currency === 'EUR' ? 222 : 111, total_projected_inflows: 0,
  total_projected_outflows: 0, net_change: 0, daily_balances: [], inflow_entries: [],
  outflow_entries: [], alerts: [],
});

const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><CashFlowTabContent /></MemoryRouter>
  </QueryClientProvider>,
);

describe('CashFlow currencies', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getRunway.mockReturnValue(new Promise(() => {}));
    api.getAlerts.mockReturnValue(new Promise(() => {}));
    api.getThresholds.mockResolvedValue({ currency: 'USD', bank_statement_lookback_days: 120 });
  });

  it('switches every figure to the chosen currency', async () => {
    api.getForecast.mockImplementation((_p, _b, currency) =>
      Promise.resolve(forecast(currency ?? 'USD', ['USD', 'EUR'])));
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: 'EUR' }));

    await waitFor(() => expect(screen.getByText(/€222/)).toBeInTheDocument());
    expect(api.getRunway).toHaveBeenLastCalledWith(undefined, 'EUR');
    expect(api.getAlerts).toHaveBeenLastCalledWith(undefined, 'EUR');
  });

  it('shows no currency choice when there is only one', async () => {
    api.getForecast.mockResolvedValue(forecast('USD', ['USD']));
    renderPage();

    await waitFor(() => expect(screen.getByText(/\$111/)).toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'USD' })).toBeNull();
  });
});

describe('CashFlow labels', () => {
  it('names the chosen currency in the scenario form', async () => {
    api.getRunway.mockReturnValue(new Promise(() => {}));
    api.getAlerts.mockReturnValue(new Promise(() => {}));
    api.getThresholds.mockResolvedValue({ currency: 'CAD', bank_statement_lookback_days: 120 });
    api.getForecast.mockResolvedValue(forecast('CAD', ['CAD']));
    renderPage();

    expect(await screen.findByLabelText('Additional One-Time Outflow (CAD)')).toBeInTheDocument();
  });
});
