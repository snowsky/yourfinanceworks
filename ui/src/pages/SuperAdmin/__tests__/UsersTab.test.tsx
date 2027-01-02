import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { UsersTab } from '../UsersTab';
import type { Tenant, User } from '../types';

vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('@/hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: 1, email: 'owner@example.com' }, refreshAuth: vi.fn() }),
}));
vi.mock('../../../lib/api', () => ({ apiRequest: vi.fn(), superAdminApi: {} }));

const user = (id: number, email: string, isSuper: boolean) => ({
  id, email, first_name: 'User', last_name: String(id), role: 'admin', tenant_id: 1, tenant_name: 'Org',
  is_active: true, is_superuser: isSuper, created_at: '2026-01-01T00:00:00Z',
}) as User;

const owner = user(1, 'owner@example.com', true);
const regular = user(2, 'regular@example.com', false);
const second = user(3, 'second@example.com', true);
// Not in the loaded page of users, as when there are more than 100.
const beyondPage = user(150, 'beyond@example.com', true);

const renderTab = (users: User[], tenant: Tenant | null = null) => render(
  <UsersTab
    users={users}
    allSuperUsers={[owner, second, beyondPage]}
    tenants={[]}
    selectedTenantForUsers={tenant}
    onSelectedTenantChange={vi.fn()}
    onUsersChanged={vi.fn()}
  />,
);
const turnOnFilter = () => fireEvent.click(screen.getByRole('switch', { name: 'superAdmin.super_users_only' }));

describe('UsersTab super user filter', () => {
  it('shows every super user, including those beyond the loaded page', () => {
    renderTab([owner, regular, second]);
    expect(screen.getByText('regular@example.com')).toBeInTheDocument();
    turnOnFilter();
    expect(screen.queryByText('regular@example.com')).not.toBeInTheDocument();
    expect(screen.getByText('owner@example.com')).toBeInTheDocument();
    expect(screen.getByText('beyond@example.com')).toBeInTheDocument();
  });

  it('stays within the selected organization', () => {
    renderTab([regular, second], { id: 1, name: 'Org' } as Tenant);
    turnOnFilter();
    expect(screen.getByText('second@example.com')).toBeInTheDocument();
    expect(screen.queryByText('beyond@example.com')).not.toBeInTheDocument();
  });

  it('says so when nobody matches', () => {
    renderTab([regular], { id: 1, name: 'Org' } as Tenant);
    turnOnFilter();
    expect(screen.getByText('superAdmin.no_users_match')).toBeInTheDocument();
  });

  it('offers removal when the organization has only one of several super users', () => {
    renderTab([regular, second], { id: 1, name: 'Org' } as Tenant);
    expect(screen.getByText('superAdmin.remove_super_admin_button')).toBeInTheDocument();
  });
});
