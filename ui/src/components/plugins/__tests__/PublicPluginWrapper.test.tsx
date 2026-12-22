import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  getPluginPublicConfig: vi.fn(),
  apiRequest: vi.fn(),
}));

vi.mock('@/lib/api/plugins', () => ({
  pluginApi: { getPluginPublicConfig: mocks.getPluginPublicConfig },
}));
vi.mock('@/lib/api/_base', () => ({ apiRequest: mocks.apiRequest }));
vi.mock('@/pages/PluginAuth', () => ({ PluginAuth: () => <div>sign-in-screen</div> }));
vi.mock('@/pages/PluginPaywall', () => ({ PluginPaywall: () => <div>paywall</div> }));
vi.mock('react-i18next', () => {
  const t = (k: string) => k;
  const value = { t };
  return { useTranslation: () => value };
});
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { PublicPluginWrapper } from '../PublicPluginWrapper';

const config = {
  enabled: true,
  require_login: true,
  has_paywall: true,
  free_clicks: 3,
  show_sidebar: false,
  show_header: false,
  manual_usage_tracking: false,
  public_page: null,
};

const KEY = 'plugin_token_time-tracking';

const renderWrapper = () =>
  render(
    <MemoryRouter initialEntries={['/p/time-tracking']}>
      <PublicPluginWrapper pluginId="time-tracking">
        <div>plugin-content</div>
      </PublicPluginWrapper>
    </MemoryRouter>,
  );

// The shared test setup stubs localStorage so it always reads as empty; this test needs a real one.
function useRealLocalStorage() {
  const data = new Map<string, string>();
  Object.defineProperty(window, 'localStorage', {
    configurable: true,
    writable: true,
    value: {
      getItem: (k: string) => (data.has(k) ? data.get(k)! : null),
      setItem: (k: string, v: string) => void data.set(k, String(v)),
      removeItem: (k: string) => void data.delete(k),
      clear: () => data.clear(),
      key: () => null,
      length: 0,
    },
  });
}

beforeEach(() => {
  useRealLocalStorage();
  mocks.getPluginPublicConfig.mockReset().mockResolvedValue(config);
  mocks.apiRequest.mockReset();
  localStorage.setItem(
    KEY,
    JSON.stringify({ access_token: 'old', tenant_id: 1, user: { id: 7, email: 'pat@example.invalid' } }),
  );
});

describe('public plugin session', () => {
  it('asks for sign-in again and forgets the session when the server refuses the stored token', async () => {
    mocks.apiRequest.mockRejectedValue(new Error('Invalid or expired plugin token'));
    renderWrapper();
    expect(await screen.findByText('sign-in-screen')).toBeInTheDocument();
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(screen.queryByText('plugin-content')).not.toBeInTheDocument();
  });

  it('does the same when the token is missing from the request', async () => {
    mocks.apiRequest.mockRejectedValue(new Error('Plugin access token required'));
    renderWrapper();
    expect(await screen.findByText('sign-in-screen')).toBeInTheDocument();
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it('keeps the session when the check fails for another reason', async () => {
    mocks.apiRequest.mockRejectedValue(new Error('Bad gateway'));
    renderWrapper();
    await waitFor(() => expect(mocks.apiRequest).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText('sign-in-screen')).not.toBeInTheDocument());
    expect(localStorage.getItem(KEY)).not.toBeNull();
  });

  it('shows the plugin when the token is accepted', async () => {
    mocks.apiRequest.mockResolvedValue({ is_paid: false, usage_count: 0, free_clicks: 3, trial_limit_reached: false });
    renderWrapper();
    expect(await screen.findByText('plugin-content')).toBeInTheDocument();
    expect(localStorage.getItem(KEY)).not.toBeNull();
  });

  it('asks to sign in again when the stored session cannot be read', async () => {
    localStorage.setItem(KEY, 'not json');
    renderWrapper();
    expect(await screen.findByText('sign-in-screen')).toBeInTheDocument();
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});
