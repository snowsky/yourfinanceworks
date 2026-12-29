import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import NewClient from '../NewClient';
import EditClient from '../EditClient';

const api = vi.hoisted(() => ({
  createClient: vi.fn(), updateClient: vi.fn(), getClientRecord: vi.fn(), updateClientRecord: vi.fn(),
  getTenantInfo: vi.fn(), getNotes: vi.fn(), createNote: vi.fn(),
}));

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>);
  return {
    ...actual,
    clientApi: { ...actual.clientApi, createClient: api.createClient, updateClient: api.updateClient, getClientRecord: api.getClientRecord, updateClientRecord: api.updateClientRecord },
    crmApi: { ...actual.crmApi, getNotesForClient: api.getNotes, createNoteForClient: api.createNote },
    tenantApi: { ...actual.tenantApi, getTenantInfo: api.getTenantInfo },
    userApi: { ...actual.userApi, getUsers: () => Promise.resolve([{ id: 4, name: 'Olive Owner', email: 'o@example.com' }]) },
    currencyApi: { ...actual.currencyApi, getSupportedCurrencies: () => Promise.resolve([
      { id: 1, code: 'USD', name: 'US Dollar', symbol: '$', decimal_places: 2, is_active: true },
      { id: 2, code: 'EUR', name: 'Euro', symbol: '€', decimal_places: 2, is_active: true },
    ]) },
  };
});
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));
vi.mock('@/contexts/PluginContext', () => ({ usePlugins: () => ({ isPluginEnabled: () => false }) }));
vi.mock('@/components/sharing/ShareButton', () => ({ ShareButton: () => null }));

const CLIENT = {
  id: 5, name: 'Acme', email: 'a@example.com', phone: '1', address: '12 High Street\nFloor 3', company: null,
  preferred_currency: null, stage: 'active_client', relationship_status: 'healthy', source: null, owner_user_id: null,
  last_contact_at: '2026-12-01T10:00:28.938000Z', next_follow_up_at: null, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
};
const RECORD = {
  client: CLIENT,
  summary: { open_invoices_count: 0, overdue_invoices_count: 0, total_outstanding: 0, total_paid: 0, open_tasks_count: 0, completed_tasks_count: 0 },
  recent_activity: [{
    type: 'client_updated', timestamp: '2026-12-01T10:00:00Z', title: 'Client record updated', description: 'Stage: active_client -> quoted',
    actor_name: null, entity_type: 'client', entity_id: '5',
    metadata: { changed_fields: { stage: { from: 'active_client', to: 'quoted' }, owner_user_id: { from: null, to: 4 } } },
  }],
  open_tasks: [],
};

const show = (path: string) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retryDelay: 1 } } })}>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/clients" element={<p>CLIENT LIST</p>} />
        <Route path="/clients/new" element={<NewClient />} />
        <Route path="/clients/edit/:id" element={<EditClient />} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>
);
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const openTab = (name: string) => userEvent.click(screen.getByRole('tab', { name }));

beforeEach(() => {
  vi.clearAllMocks();
  api.getTenantInfo.mockResolvedValue({ default_currency: 'EUR' });
  api.getClientRecord.mockResolvedValue(RECORD);
  api.getNotes.mockResolvedValue([]);
  api.createNote.mockResolvedValue({});
  api.createClient.mockResolvedValue({ id: 9 });
  api.updateClient.mockResolvedValue({});
  api.updateClientRecord.mockImplementation((_id: number, changes: object) => Promise.resolve({ ...CLIENT, ...changes }));
});

describe('new client', () => {
  it("shows the organization's currency and lets the server apply it", async () => {
    show('/clients/new');
    expect((await screen.findAllByText('EUR - Euro (€)')).length).toBeGreaterThan(0);
    type(/^Name/, '  Acme  ');
    type('Address', 'Line 1\nLine 2');
    fireEvent.click(screen.getByRole('button', { name: 'Create Client' }));

    expect(await screen.findByText('CLIENT LIST')).toBeInTheDocument();
    expect(api.createClient.mock.calls[0][0]).toMatchObject({ name: 'Acme', address: 'Line 1\nLine 2', preferred_currency: undefined });
  });

  it('refuses a blank name and a bad email, and marks the fields', async () => {
    show('/clients/new');
    type(/^Name/, '   ');
    type('Email', 'nope');
    fireEvent.click(screen.getByRole('button', { name: 'Create Client' }));

    expect(await screen.findByText('Name is required')).toBeInTheDocument();
    expect(screen.getByText('Invalid email address')).toBeInTheDocument();
    expect(screen.getByLabelText(/^Name/)).toHaveClass('border-destructive');
    expect(screen.getByLabelText(/^Name/)).toBeRequired();
    expect(api.createClient).not.toHaveBeenCalled();
  });

  it('asks before Cancel throws typed values away', async () => {
    show('/clients/new');
    type(/^Name/, 'Acme');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Your changes to this client have not been saved.');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep editing' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(screen.getByLabelText(/^Name/)).toHaveValue('Acme');
  });
});

describe('edit client', () => {
  it('keeps overview edits when the client is marked contacted or a note is added', async () => {
    show('/clients/edit/5');
    fireEvent.change(await screen.findByLabelText('Source'), { target: { value: 'Referral' } });
    await openTab('Activity');
    fireEvent.click(screen.getByRole('button', { name: 'Mark Contacted' }));
    await waitFor(() => expect(api.getClientRecord).toHaveBeenCalledTimes(2));
    type('Note Text', 'hello');
    fireEvent.click(screen.getByRole('button', { name: 'Add Note' }));
    await waitFor(() => expect(api.getClientRecord).toHaveBeenCalledTimes(3));

    await openTab('Overview');
    expect(screen.getByLabelText('Source')).toHaveValue('Referral');
  });

  it('saves only the fields that changed, so the last contact time is not rewritten', async () => {
    show('/clients/edit/5');
    fireEvent.change(await screen.findByLabelText('Source'), { target: { value: 'Referral' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save record' }));
    await waitFor(() => expect(api.updateClientRecord).toHaveBeenCalledWith(5, { source: 'Referral' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save record' })).toBeDisabled());
  });

  it('keeps the details form across tabs and shows every address line', async () => {
    show('/clients/edit/5');
    await screen.findByLabelText('Source');
    await openTab('Details');
    expect(screen.getByLabelText('Address')).toHaveValue('12 High Street\nFloor 3');
    type('Company', 'Acme Ltd');
    await openTab('Overview');
    await openTab('Details');
    expect(screen.getByLabelText('Company')).toHaveValue('Acme Ltd');
  });

  it('returns to the list after saving, unless another tab has unsaved work', async () => {
    show('/clients/edit/5');
    fireEvent.change(await screen.findByLabelText('Source'), { target: { value: 'Referral' } });
    await openTab('Details');
    type('Company', 'Acme Ltd');
    fireEvent.click(screen.getByRole('button', { name: 'Update Client' }));
    await waitFor(() => expect(api.updateClient).toHaveBeenCalled());
    // A client without a currency is not given one behind the user's back.
    expect(api.updateClient.mock.calls[0][1].preferred_currency).toBeUndefined();
    await openTab('Overview');
    expect(screen.getByLabelText('Source')).toHaveValue('Referral');

    fireEvent.click(screen.getByRole('button', { name: 'Save record' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save record' })).toBeDisabled());
    await openTab('Details');
    type('Company', 'Acme Inc');
    fireEvent.click(screen.getByRole('button', { name: 'Update Client' }));
    expect(await screen.findByText('CLIENT LIST')).toBeInTheDocument();
  });

  it('keeps what is typed while the save is running', async () => {
    let finish = (_: object) => {};
    api.updateClient.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    show('/clients/edit/5');
    await screen.findByLabelText('Source');
    await openTab('Details');
    type('Company', 'Acme Ltd');
    fireEvent.click(screen.getByRole('button', { name: 'Update Client' }));
    await waitFor(() => expect(api.updateClient).toHaveBeenCalled());
    type('Address', 'New address');
    finish({});
    await waitFor(() => expect(screen.getByRole('button', { name: 'Update Client' })).toBeEnabled());
    expect(screen.getByLabelText('Address')).toHaveValue('New address');
    expect(screen.getByLabelText('Company')).toHaveValue('Acme Ltd');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(await screen.findByRole('alertdialog')).toBeInTheDocument();
  });

  it('stays on the page when a task is started while the save is running', async () => {
    let finish = (_: object) => {};
    api.updateClient.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    show('/clients/edit/5');
    await screen.findByLabelText('Source');
    await openTab('Details');
    type('Company', 'Acme Ltd');
    fireEvent.click(screen.getByRole('button', { name: 'Update Client' }));
    await waitFor(() => expect(api.updateClient).toHaveBeenCalled());
    await openTab('Tasks');
    type('Title', 'Call them');
    finish({});
    await waitFor(() => expect(api.getClientRecord).toHaveBeenCalledTimes(2));
    expect(screen.getByLabelText('Title')).toHaveValue('Call them');
  });

  it("does not bring an undone edit back over a colleague's change", async () => {
    show('/clients/edit/5');
    const source = await screen.findByLabelText('Source');
    fireEvent.change(source, { target: { value: 'Referral' } });
    fireEvent.change(source, { target: { value: '' } });
    api.getClientRecord.mockResolvedValue({ ...RECORD, client: { ...CLIENT, source: 'Website' } });
    await openTab('Activity');
    type('Note Text', 'hello');
    fireEvent.click(screen.getByRole('button', { name: 'Add Note' }));
    await waitFor(() => expect(api.getClientRecord).toHaveBeenCalledTimes(2));
    await openTab('Overview');
    await waitFor(() => expect(screen.getByLabelText('Source')).toHaveValue('Website'));
  });

  it('moves between tabs with the arrow keys and links each tab to its panel', async () => {
    show('/clients/edit/5');
    await screen.findByLabelText('Source');
    screen.getByRole('tab', { name: 'Overview' }).focus();
    await userEvent.keyboard('{ArrowRight}');
    const details = screen.getByRole('tab', { name: 'Details' });
    await waitFor(() => expect(details).toHaveAttribute('aria-selected', 'true'));
    expect(document.getElementById(details.getAttribute('aria-controls')!)).toHaveAttribute('role', 'tabpanel');
  });

  it('describes changes with names instead of codes', async () => {
    show('/clients/edit/5');
    await screen.findByLabelText('Source');
    await openTab('Activity');
    expect(screen.getByText(/Stage: Active Client → Quoted/)).toHaveTextContent('Owner: Not set → Olive Owner');
  });

  it('offers a retry when loading fails, and says not found only for a missing client', async () => {
    api.getClientRecord.mockRejectedValue(Object.assign(new Error('FAILED_TO_FETCH_CLIENT'), { status: 500 }));
    const failed = show('/clients/edit/5');
    expect(await screen.findByRole('heading', { name: 'Failed to load client data' })).toBeInTheDocument();
    api.getClientRecord.mockResolvedValue(RECORD);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'Acme' })).toBeInTheDocument();
    failed.unmount();

    api.getClientRecord.mockRejectedValue(Object.assign(new Error('CLIENT_NOT_FOUND'), { status: 404 }));
    show('/clients/edit/6');
    expect(await screen.findByRole('heading', { name: 'Client Not Found' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Back to clients' }));
    expect(await screen.findByText('CLIENT LIST')).toBeInTheDocument();
  });
});
