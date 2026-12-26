import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PluginsTab } from '../PluginsTab';
import { PluginProvider } from '@/contexts/PluginContext';

const state = vi.hoisted(() => ({
  enabled: [] as string[],
  available: undefined as string[] | undefined,
  registry: [] as object[],
  superuser: false,
  licensed: true,
  request: vi.fn(),
}));

vi.mock('@/lib/api', async (orig) => ({ ...(await orig<object>()), apiRequest: state.request }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { is_superuser: state.superuser } }) }));
vi.mock('@/contexts/FeatureContext', () => ({
  useFeatures: () => ({
    isFeatureEnabled: (id: string) => id === 'plugin_management' || state.licensed,
    isFeatureExpired: () => false,
    isFeatureReadOnly: () => false,
    loading: false,
    refetch: vi.fn(),
  }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() } }));

const show = async (isAdmin = true) => {
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <BrowserRouter>
        <PluginProvider><PluginsTab isAdmin={isAdmin} /></PluginProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
  await screen.findByText('Investment Management');
  return view;
};
const toggle = () => screen.getByRole('switch', { name: 'Investment Management' });
const posts = () => state.request.mock.calls.filter(([, options]) => options?.method === 'POST').map(([path]) => path);

describe('PluginsTab', () => {
  beforeEach(() => {
    Object.assign(state, { enabled: [], available: undefined, registry: [], superuser: false, licensed: true });
    vi.mocked(localStorage.getItem).mockImplementation((key) => (key === 'user' ? '{"id":1}' : null));
    state.request.mockReset().mockImplementation((path: string) => {
      if (path === '/plugins/settings') return Promise.resolve({ enabled_plugins: state.enabled, available_plugins: state.available });
      const change = path.match(/^\/plugins\/settings\/(.+)\/(enable|disable)$/);
      if (change) state.enabled = change[2] === 'enable' ? [change[1]] : [];
      return Promise.resolve({ plugins: state.registry });
    });
  });

  it('describes each plugin', async () => {
    await show();

    expect(screen.getByText(/Track portfolios, holdings, transactions/)).toBeInTheDocument();
    expect(screen.getAllByText('v1.0.0')).toHaveLength(2);
    expect(screen.getByText('Projects & Time Tracking')).toBeInTheDocument();
    expect(screen.getAllByText('Inactive')).toHaveLength(2);
    expect(screen.getByText('Homepage')).toBeInTheDocument();
  });

  it('turns a plugin on, saves it on the server, and still shows it next time', async () => {
    const { unmount } = await show();
    expect(toggle()).not.toBeChecked();

    fireEvent.click(toggle());

    await waitFor(() => expect(toggle()).toBeChecked());
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(posts()).toEqual(['/plugins/settings/investments/enable']);
    unmount();
    await show();
    expect(toggle()).toBeChecked();
  });

  it('turns a plugin off', async () => {
    state.enabled = ['investments'];
    await show();

    fireEvent.click(toggle());

    await waitFor(() => expect(toggle()).not.toBeChecked());
    expect(posts()).toEqual(['/plugins/settings/investments/disable']);
  });

  it('puts the switch back and says why when the server refuses', async () => {
    await show();
    state.request.mockRejectedValue(new Error('Plugin limit reached'));

    fireEvent.click(toggle());

    expect(await screen.findByText(/Plugin limit reached/)).toBeInTheDocument();
    await waitFor(() => expect(toggle()).not.toBeChecked());
  });

  it('lets only administrators change plugins', async () => {
    await show(false);

    expect(screen.getByText(/Plugin management is restricted to administrators only/)).toBeInTheDocument();
    expect(toggle()).toBeDisabled();
    expect(screen.queryByText('Manage Data Access')).not.toBeInTheDocument();
  });

  it('locks a commercial plugin without a license', async () => {
    state.licensed = false;
    state.registry = [{ name: 'payroll', description: 'Pay your staff', version: '1.0.0', author: 'Acme', license_tier: 'commercial' }];
    await show();

    expect(screen.getByText(/requires a commercial license/)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'payroll' })).toBeDisabled();
    expect(toggle()).toBeEnabled();
  });

  it('locks a plugin the organization was not given', async () => {
    state.available = ['time-tracking'];
    await show();

    expect(screen.getByText(/has not been granted to your organization/)).toBeInTheDocument();
    expect(toggle()).toBeDisabled();
  });

  it('shows why a plugin on the server could not load', async () => {
    state.registry = [{ name: 'payroll', description: 'Pay your staff', version: '1.0.0', author: 'Acme', load_error: 'missing module' }];
    await show();

    expect(screen.getByText(/missing module/)).toBeInTheDocument();
  });

  it('finds newly installed plugins when refreshed', async () => {
    await show();
    state.registry = [{ name: 'payroll', description: 'Pay your staff', version: '1.0.0', author: 'Acme' }];

    fireEvent.click(screen.getByRole('button', { name: 'Refresh Plugins' }));

    expect(await screen.findByText('payroll')).toBeInTheDocument();
  });

  it('searches by name', async () => {
    await show();

    fireEvent.change(screen.getByPlaceholderText('Search plugins...'), { target: { value: 'time' } });
    expect(screen.queryByText('Investment Management')).not.toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText('Search plugins...'), { target: { value: 'zzz' } });
    expect(screen.getByText('No plugins match your search')).toBeInTheDocument();
  });

  it('offers installing from Git to super administrators only', async () => {
    const { unmount } = await show();
    expect(screen.queryByText('Install from Git')).not.toBeInTheDocument();
    unmount();

    state.superuser = true;
    await show();
    expect(screen.getByText('Install from Git')).toBeInTheDocument();
  });
});
