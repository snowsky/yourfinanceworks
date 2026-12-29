import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CompanyInfoTab } from '../CompanyInfoTab';
import { InvoiceSettingsTab } from '../InvoiceSettingsTab';
import { NotificationsTab } from '../NotificationsTab';
import { SharingSettingsTab } from '../SharingSettingsTab';
import { UserProfileTab } from '../UserProfileTab';

const { getCurrentUser, read } = vi.hoisted(() => ({ getCurrentUser: vi.fn(), read: vi.fn() }));

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  authApi: { getCurrentUser },
  settingsApi: {
    getSettings: read, getSetting: read, getNotificationSettings: read,
    getClientPortalLink: vi.fn().mockResolvedValue(null),
  },
}));
vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('@/contexts/FeatureContext', () => ({ useFeatures: () => ({ isFeatureEnabled: () => false }) }));

function renderTab(tab: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{tab}</MemoryRouter></QueryClientProvider>);
}

describe('settings forms whose saved values failed to load', () => {
  beforeEach(() => {
    getCurrentUser.mockReset();
    read.mockReset().mockRejectedValue(new Error('Unavailable'));
  });

  it.each([
    ['company', <CompanyInfoTab isAdmin />],
    ['invoices', <InvoiceSettingsTab isAdmin />],
    ['notifications', <NotificationsTab isAdmin />],
    ['sharing', <SharingSettingsTab isAdmin />],
  ])('%s offers a retry instead of a form that could overwrite them', async (_name, tab) => {
    renderTab(tab);
    expect(await screen.findByRole('alert')).toHaveTextContent('settings.load_failed');
    expect(screen.queryByRole('button', { name: /save/i })).not.toBeInTheDocument();
  });

  it('shows the profile form once a retry succeeds', async () => {
    getCurrentUser
      .mockRejectedValueOnce(new Error('Unavailable'))
      .mockResolvedValue({ id: 1, email: 'a@example.com', first_name: 'Ada', last_name: 'L', sso_provider: null });
    renderTab(<UserProfileTab />);

    expect(await screen.findByRole('alert')).toHaveTextContent('settings.load_failed');
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button', { name: 'common.retry' }));
    expect(await screen.findByDisplayValue('Ada')).toBeInTheDocument();
  });
});
