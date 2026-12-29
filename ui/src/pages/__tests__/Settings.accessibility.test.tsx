import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { Link, MemoryRouter } from 'react-router-dom';
import Settings from '../Settings';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/utils/auth', () => ({ getCurrentUser: () => ({ role: 'user' }) }));
vi.mock('@/hooks/usePermissions', () => ({ usePermissionChecker: () => ({ isLoading: false, hasPermission: () => false }) }));
vi.mock('@/components/settings', () => {
  const tab = () => <div>Settings content<input aria-label="draft" /></div>;
  return Object.fromEntries(['CompanyInfoTab', 'InvoiceSettingsTab', 'UserProfileTab', 'DiscountRulesTab', 'AIConfigTab', 'NotificationsTab', 'DataManagementTab', 'CurrenciesTab', 'SearchSettingsTab', 'CookieSettingsTab', 'ExportDestinationsTab', 'EmailIntegrationSettingsTab', 'APIClientManagementTab', 'LicenseManagementTab', 'GamificationTab', 'PluginsTab', 'AppearanceTab', 'PaymentSettingsTab', 'ExpensesSettingsTab', 'CashFlowSettingsTab', 'SharingSettingsTab'].map(name => [name, tab]));
});
vi.mock('../PromptManagement', () => ({ default: () => null }));

describe('settings navigation', () => {
  it.each(['unknown', 'company'])('falls back from unavailable tab %s and exposes a selected tab and labelled panel', async (tab) => {
    render(<MemoryRouter initialEntries={[`/settings?tab=${tab}`]}><Settings /></MemoryRouter>);
    const selected = await screen.findByRole('tab', { name: 'settings.tabs.profile', selected: true });
    expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', selected.id);
  });

  it('selects the next section with the desktop arrow key', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={['/settings']}><Settings /></MemoryRouter>);
    screen.getByRole('tab', { name: 'settings.tabs.profile' }).focus();

    await user.keyboard('{ArrowDown}');

    const selected = await screen.findByRole('tab', { name: 'settings.tabs.appearance', selected: true });
    expect(selected).toHaveFocus();
    expect(screen.getByRole('tabpanel')).toHaveAttribute('aria-labelledby', selected.id);
  });

  it('updates selection from the mobile picker and resets on navigation to bare Settings', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/settings?tab=appearance']}>
        <Link to="/settings">Open settings</Link>
        <Settings />
      </MemoryRouter>,
    );
    const picker = screen.getByRole('combobox', { name: 'settings.section' });
    expect(picker).toHaveValue('appearance');
    await user.selectOptions(picker, 'cookies');
    expect(screen.getByRole('tab', { name: 'settings.tabs.cookies', selected: true })).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Open settings' }));
    expect(picker).toHaveValue('profile');
  });

  it('keeps unsaved edits when switching sections and back', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={['/settings']}><Settings /></MemoryRouter>);
    await user.type(screen.getByRole('textbox', { name: 'draft' }), 'unsaved');

    await user.click(screen.getByRole('tab', { name: 'settings.tabs.appearance' }));
    expect(screen.getByRole('textbox', { name: 'draft' })).toHaveValue('');
    await user.click(screen.getByRole('tab', { name: 'settings.tabs.profile' }));

    expect(screen.getByRole('textbox', { name: 'draft' })).toHaveValue('unsaved');
  });
});
