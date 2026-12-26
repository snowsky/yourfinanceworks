import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SmartClientSelector } from '../SmartClientSelector';

const api = vi.hoisted(() => ({ getClients: vi.fn(), getClient: vi.fn() }));
vi.mock('@/lib/api', () => ({ clientApi: api }));

const client = (id: number, name: string, balance = 0) => ({
  id, name, email: `${name.toLowerCase()}@example.com`, phone: '', balance, preferred_currency: 'USD',
}) as any;
const loaded = [client(1, 'Acme', 20), client(2, 'Birch')];
const far = client(150, 'Zenith');
const onValueChange = vi.fn();

const show = (value = '') => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui = (current: string) => (
    <QueryClientProvider client={queryClient}>
      <SmartClientSelector clients={loaded} value={current} onValueChange={onValueChange} placeholder="Select a client" />
    </QueryClientProvider>
  );
  const view = render(ui(value));
  return { choose: (next: string) => view.rerender(ui(next)) };
};
const trigger = () => screen.getAllByRole('combobox')[0];
const open = () => fireEvent.click(trigger());
const type = (text: string) => fireEvent.change(screen.getByPlaceholderText(/search/i), { target: { value: text } });
const names = () => screen.queryAllByRole('option').map((option) => option.textContent);

describe('SmartClientSelector', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getClients.mockResolvedValue({ items: [], total: 0 });
  });

  it('lists the loaded clients without another request', () => {
    show();
    open();

    expect(screen.getAllByRole('option')).toHaveLength(2);
    expect(api.getClients).not.toHaveBeenCalled();
    expect(api.getClient).not.toHaveBeenCalled();
  });

  it('hides clients that do not match, with or without a balance', async () => {
    show();
    open();
    type('acm');

    await waitFor(() => expect(names()).toEqual([expect.stringContaining('Acme')]));
    expect(screen.queryByText('Birch')).not.toBeInTheDocument();
  });

  it('finds and picks a client beyond the loaded ones', async () => {
    api.getClients.mockResolvedValue({ items: [far], total: 1 });
    const { choose } = show();
    open();
    type('zen');

    fireEvent.click(await screen.findByRole('option', { name: /Zenith/ }));

    expect(api.getClients).toHaveBeenCalledTimes(1);
    expect(api.getClients.mock.calls[0][3]).toBe('zen');
    expect(onValueChange).toHaveBeenCalledTimes(1);
    expect(onValueChange).toHaveBeenCalledWith('150', far);
    choose('150');
    expect(trigger()).toHaveTextContent('Zenith');
  });

  it('lists a client once when it is loaded and found', async () => {
    api.getClients.mockResolvedValue({ items: [loaded[1], client(160, 'Birchwood')], total: 2 });
    show();
    open();
    type('birch');

    await screen.findByRole('option', { name: /Birchwood/ });
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  it('shows the name of a saved client that was not loaded', async () => {
    api.getClient.mockResolvedValue(far);
    show('150');

    await waitFor(() => expect(trigger()).toHaveTextContent('Zenith'));
    expect(api.getClient).toHaveBeenCalledWith(150);
  });

  it('says when nothing matches', async () => {
    show();
    open();
    type('nobody');

    expect(await screen.findByText(/No clients found/)).toBeInTheDocument();
  });

  it('says when the search failed instead of claiming there is no match', async () => {
    api.getClients.mockRejectedValue(new Error('offline'));
    show();
    open();
    type('zen');

    expect(await screen.findByText(/Could not search clients/)).toBeInTheDocument();
    expect(screen.queryByText(/No clients found/)).not.toBeInTheDocument();
  });

  it('can be used with the keyboard', async () => {
    show();
    open();
    type('birch');
    await waitFor(() => expect(names()).toHaveLength(1));

    fireEvent.keyDown(screen.getByPlaceholderText(/search/i), { key: 'Enter' });

    expect(onValueChange).toHaveBeenCalledWith('2', loaded[1]);
  });
});
