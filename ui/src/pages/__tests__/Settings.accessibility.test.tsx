import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import Settings from '../Settings';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/utils/auth', () => ({ getCurrentUser: () => ({ role: 'user' }) }));
vi.mock('@/hooks/usePermissions', () => ({ usePermissionChecker: () => ({ isLoading: false, hasPermission: () => false }) }));
vi.mock('@/components/settings', () => {
  const tab = () => <div>Settings content</div>;
  return Object.fromEntries(['CompanyInfoTab', 'InvoiceSettingsTab', 'UserProfileTab', 'DiscountRulesTab', 'AIConfigTab', 'NotificationsTab', 'DataManagementTab', 'CurrenciesTab', 'SearchSettingsTab', 'CookieSettingsTab', 'ExportDestinationsTab', 'EmailIntegrationSettingsTab', 'APIClientManagementTab', 'LicenseManagementTab', 'GamificationTab', 'PluginsTab', 'AppearanceTab', 'PaymentSettingsTab', 'ExpensesSettingsTab', 'CashFlowSettingsTab', 'SharingSettingsTab'].map(name => [name, tab]));
});
vi.mock('../PromptManagement', () => ({ default: () => null }));

describe('settings navigation', () => {
  it.each(['unknown', 'company'])('falls back from unavailable tab %s and exposes a selected tab and labelled panel', async (tab) => {
    const NativeSearchParams = URLSearchParams;
    let first = true;
    vi.stubGlobal('URLSearchParams', class extends NativeSearchParams {
      constructor(init?: string) {
        super(first ? `tab=${tab}` : init);
        first = false;
      }
    });
    render(<MemoryRouter><Settings /></MemoryRouter>);
    const selected = await screen.findByRole('tab', { name: 'settings.tabs.profile', selected: true });
    expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', selected.id);
    await waitFor(() => expect(window.history.replaceState).toHaveBeenCalledWith({}, '', expect.stringContaining('tab=profile')));
    vi.unstubAllGlobals();
  });
});
