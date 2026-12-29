import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Link, MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CompanyInfoTab } from '../CompanyInfoTab';
import { PaymentSettingsTab } from '../PaymentSettingsTab';
import { SharingSettingsTab } from '../SharingSettingsTab';
import { SettingsSectionContext, useUnsavedSections } from '@/hooks/useSettingsDraft';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';

const server = vi.hoisted(() => ({
  settings: {} as Record<string, unknown>,
  payment: {} as Record<string, unknown>,
  reads: 0,
  save: vi.fn(),
}));

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  settingsApi: {
    getSettings: async () => { server.reads += 1; return structuredClone(server.settings); },
    getSetting: async () => ({ value: structuredClone(server.payment) }),
    updateSettings: server.save,
  },
}));

function Page() {
  const { unsavedSections, reportUnsaved } = useUnsavedSections();
  const { unsavedDialog } = useUnsavedChanges(unsavedSections.length > 0, `Unsaved: ${unsavedSections.join(', ')}`);
  const section = (name: string, tab: React.ReactNode) => (
    <SettingsSectionContext.Provider value={{ section: name, reportUnsaved }}>
      <section aria-label={name}>{tab}</section>
    </SettingsSectionContext.Provider>
  );
  return (
    <>
      <Link to="/clients">Clients</Link>
      {section('company', <CompanyInfoTab isAdmin />)}
      {section('sharing', <SharingSettingsTab isAdmin />)}
      {section('payments', <PaymentSettingsTab />)}
      <output>{unsavedSections.join(',') || 'clean'}</output>
      {unsavedDialog}
    </>
  );
}

const open = async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter><Page /></MemoryRouter></QueryClientProvider>);
  await screen.findByDisplayValue('Acme');
  await screen.findByDisplayValue('Main');
};
const status = () => document.querySelector('output')!.textContent;
const saveIn = (name: string) =>
  fireEvent.click(Array.from(document.querySelectorAll<HTMLButtonElement>(`section[aria-label="${name}"] button`)).find((b) => /save/i.test(b.textContent ?? ''))!);

describe('unsaved settings edits', () => {
  beforeEach(() => {
    server.settings = { company_info: { name: 'Acme', email: 'a@example.com', phone: '1', address: '', tax_id: '' }, timezone: 'UTC' };
    server.payment = { provider: 'stripe', stripe: { enabled: false, accountLabel: 'Main', publishableKey: '', secretKey: '', webhookSecret: '' } };
    server.reads = 0;
    server.save.mockReset().mockImplementation(async (data) => { Object.assign(server.settings, structuredClone(data)); return {}; });
  });

  it('keeps edits in one section when another section is saved', async () => {
    await open();
    expect(status()).toBe('clean');
    fireEvent.change(screen.getByDisplayValue('Acme'), { target: { value: 'Acme Two' } });
    fireEvent.change(screen.getByDisplayValue('Main'), { target: { value: 'Backup' } });
    expect(status()).toBe('company,payments');

    // Another admin changed the settings meanwhile, so the refetch brings new data.
    server.settings.timezone = 'Asia/Tokyo';
    server.payment = { ...server.payment, stripe: { ...(server.payment.stripe as object), publishableKey: 'pk_new' } };
    const before = server.reads;
    saveIn('sharing');
    await waitFor(() => expect(server.reads).toBeGreaterThan(before));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(screen.getByDisplayValue('Acme Two')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Backup')).toBeInTheDocument();
  });

  it('is clean again after saving, and after an edit is undone', async () => {
    await open();
    fireEvent.change(screen.getByDisplayValue('Acme'), { target: { value: 'Acme Two' } });
    fireEvent.change(screen.getByDisplayValue('Acme Two'), { target: { value: 'Acme' } });
    expect(status()).toBe('clean');

    fireEvent.change(screen.getByDisplayValue('Acme'), { target: { value: 'Acme Two' } });
    saveIn('company');
    await waitFor(() => expect(status()).toBe('clean'));
    expect(screen.getByDisplayValue('Acme Two')).toBeInTheDocument();
  });

  it('keeps typing that happens while a save is running', async () => {
    let finish = () => {};
    server.save.mockImplementation((data) => new Promise((resolve) => {
      finish = () => { Object.assign(server.settings, structuredClone(data)); resolve({}); };
    }));
    await open();
    fireEvent.change(screen.getByDisplayValue('Acme'), { target: { value: 'Acme Two' } });
    saveIn('company');
    await waitFor(() => expect(server.save).toHaveBeenCalled());
    fireEvent.change(screen.getByDisplayValue('Acme Two'), { target: { value: 'Acme Three' } });
    const before = server.reads;
    finish();
    await waitFor(() => expect(server.reads).toBeGreaterThan(before));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(screen.getByDisplayValue('Acme Three')).toBeInTheDocument();
    expect(status()).toBe('company');
  });

  it('asks before a link leaves unsaved edits, and names the section', async () => {
    await open();
    fireEvent.change(screen.getByDisplayValue('Acme'), { target: { value: 'Acme Two' } });
    fireEvent.click(screen.getByRole('link', { name: 'Clients' }));
    expect(await screen.findByText('Unsaved: company')).toBeInTheDocument();
  });
});
