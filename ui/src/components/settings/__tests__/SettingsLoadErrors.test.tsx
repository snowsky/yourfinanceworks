import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { APIClientManagementTab } from '../APIClientManagementTab';
import { ExpensesSettingsTab } from '../ExpensesSettingsTab';
import { PaymentSettingsTab } from '../PaymentSettingsTab';

const { getSetting, getSettings, updateSetting, updateSettings, get } = vi.hoisted(() => ({
  getSetting: vi.fn(),
  getSettings: vi.fn(),
  updateSetting: vi.fn(),
  updateSettings: vi.fn(),
  get: vi.fn(),
}));

vi.mock('@/lib/api', () => ({
  settingsApi: { getSetting, getSettings, updateSetting, updateSettings },
  api: { get },
  getErrorMessage: () => 'Request failed',
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string, fallback?: string) => typeof fallback === 'string' ? fallback : key }),
}));
vi.mock('@/components/FeatureGate', () => ({
  FeatureGate: ({ children }: { children: React.ReactNode }) => children,
}));

function renderTab(tab: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{tab}</MemoryRouter></QueryClientProvider>);
}

describe('Settings request failures', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    getSetting.mockResolvedValue({ value: null });
    getSettings.mockResolvedValue({});
    updateSetting.mockResolvedValue({});
    updateSettings.mockResolvedValue({});
    get.mockResolvedValue([]);
  });

  it('withholds the payment form until retry succeeds and names the Stripe switch', async () => {
    getSetting.mockRejectedValueOnce(new Error('Unavailable'));
    const user = userEvent.setup();
    renderTab(<PaymentSettingsTab />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load payment settings.');
    expect(screen.queryByRole('button', { name: /save/i })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('switch', { name: 'Enable Stripe' })).toBeInTheDocument();
    expect(updateSetting).not.toHaveBeenCalled();
  });

  it('requires both expense reads and gives every expense switch an accessible name', async () => {
    getSettings.mockRejectedValueOnce(new Error('Unavailable'));
    const user = userEvent.setup();
    renderTab(<ExpensesSettingsTab isAdmin />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load expense settings.');
    expect(screen.queryByRole('button', { name: 'Save Changes' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('switch', { name: 'Include totals by category' })).toBeInTheDocument();
    screen.getAllByRole('switch').forEach((control) => expect(control).toHaveAccessibleName());
    expect(getSetting).toHaveBeenCalledTimes(1);
  });

  it('identifies which expense settings write failed after a partial save', async () => {
    updateSettings.mockRejectedValueOnce(new Error('Unavailable'));
    const user = userEvent.setup();
    renderTab(<ExpensesSettingsTab isAdmin />);

    await user.click(await screen.findByRole('button', { name: 'Save Changes' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Mobile expense settings could not be saved.');
    expect(screen.queryByText(/^Expense settings could not be saved/)).not.toBeInTheDocument();
    expect(updateSetting).toHaveBeenCalledTimes(1);
  });

  it('shows a retry instead of an empty API client list on failure', async () => {
    get.mockImplementation(async (path: string) => {
      if (path === '/license/status') return { features: [] };
      throw new Error('Unavailable');
    });
    const user = userEvent.setup();
    renderTab(<APIClientManagementTab />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load API clients.');
    expect(screen.queryByText('settings.api_keys.no_api_clients_found')).not.toBeInTheDocument();
    get.mockResolvedValue([]);
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('settings.api_keys.no_api_clients_found')).toBeInTheDocument();
  });
});
