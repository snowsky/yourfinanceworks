import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { InventoryItem } from '@/lib/api';
import { toCreatePayload, toItemValues, toUpdatePayload, withItemType, EMPTY_ITEM } from '@/lib/inventoryItem';
import InventoryItemForm from '../InventoryItemForm';

const api = vi.hoisted(() => ({
  getItem: vi.fn(), updateItem: vi.fn(), createItem: vi.fn(), getCategories: vi.fn(),
  getStockMovements: vi.fn(), getInvoicesLinkedToInventoryItem: vi.fn(),
}));
const apiRequest = vi.hoisted(() => vi.fn());

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => (options?.stock === undefined ? key : `${key} ${options.stock}`),
    i18n: { language: 'en' },
  }),
  initReactI18next: { type: '3rdParty', init: () => {} },
}));
vi.mock('@/lib/api', () => ({
  inventoryApi: api,
  apiRequest,
  getErrorMessage: (e: Error) => e.message,
  tenantApi: { getTenantInfo: () => Promise.resolve({ default_currency: 'EUR' }) },
  currencyApi: { getSupportedCurrencies: () => Promise.resolve([{ id: 1, code: 'EUR', name: 'Euro', symbol: '€', decimal_places: 2, is_active: true }]) },
}));

const item = (changes: Partial<InventoryItem> = {}): InventoryItem => ({
  id: 1, name: 'Beans', description: 'House blend', sku: 'BEAN-1', category_id: 3, unit_price: 24.5, cost_price: 12,
  currency: 'EUR', track_stock: true, current_stock: 42, minimum_stock: 10, unit_of_measure: 'kg',
  item_type: 'product', is_active: true, created_at: '', updated_at: '', ...changes,
});

function show(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/inventory" element={<p>the list</p>} />
          <Route path="/inventory/new" element={<InventoryItemForm />} />
          <Route path="/inventory/edit/:id" element={<InventoryItemForm isEdit />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}
const save = () => screen.getByRole('button', { name: 'common.save' });
const box = (name: string) => screen.getByLabelText(new RegExp(`^inventory\\.${name}`));

beforeEach(() => {
  vi.resetAllMocks();
  api.getCategories.mockResolvedValue([]);
  api.getItem.mockResolvedValue(item());
  api.updateItem.mockResolvedValue({});
  api.createItem.mockResolvedValue({});
  apiRequest.mockResolvedValue([]);
});

describe('what an update sends', () => {
  const saved = toItemValues(item());

  it('is only what changed, never the stock that came with the page', () => {
    expect(toUpdatePayload({ ...saved, name: 'Renamed' }, saved)).toEqual({ name: 'Renamed' });
  });

  it('clears emptied fields with null', () => {
    expect(toUpdatePayload({ ...saved, description: '', sku: '', category_id: '', cost_price: '' }, saved))
      .toEqual({ description: null, sku: null, category_id: null, cost_price: null });
  });

  it('carries the stock a count started from', () => {
    expect(toUpdatePayload({ ...saved, current_stock: '40' }, saved)).toEqual({ current_stock: 40, expected_stock: 42 });
  });

  it('clears the count when tracking is turned off', () => {
    expect(toUpdatePayload({ ...saved, track_stock: false }, saved))
      .toEqual({ track_stock: false, current_stock: 0, minimum_stock: 0, expected_stock: 42 });
  });

  it('leaves the stored number of an uncounted service alone', () => {
    const service = toItemValues(item({ item_type: 'service', track_stock: false, current_stock: 999997, minimum_stock: 0 }));
    expect(toUpdatePayload({ ...service, item_type: 'product' }, service)).toEqual({ item_type: 'product' });
    expect(toUpdatePayload({ ...service, track_stock: true }, service))
      .toEqual({ track_stock: true, current_stock: 0, minimum_stock: 0 });
  });
});

describe('a new item', () => {
  it('follows its type, and counts stock again after leaving Service', () => {
    const service = withItemType(EMPTY_ITEM, 'service');
    expect(service).toMatchObject({ track_stock: false, unit_of_measure: 'hours' });
    expect(toCreatePayload(service)).toMatchObject({ track_stock: false, current_stock: 999999 });
    expect(withItemType(service, 'material')).toMatchObject({ track_stock: true, unit_of_measure: 'each' });
    expect(withItemType({ ...EMPTY_ITEM, unit_of_measure: 'kg' }, 'service').unit_of_measure).toBe('kg');
  });

  it("starts in the organization's currency", async () => {
    const user = show('/inventory/new');
    await waitFor(() => expect(save()).toBeEnabled());
    await user.type(box('name'), 'Rod');
    await user.type(box('unit_price'), '0.005');
    await user.click(save());
    await waitFor(() => expect(api.createItem).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Rod', unit_price: 0.005, currency: 'EUR', item_type: 'product', track_stock: true }),
    ));
    expect(await screen.findByText('the list')).toBeInTheDocument();
  });

  it('marks and focuses the first field with a problem', async () => {
    const user = show('/inventory/new');
    await waitFor(() => expect(save()).toBeEnabled());
    await user.click(save());
    await waitFor(() => expect(box('name')).toHaveFocus());
    expect(box('name')).toHaveAccessibleDescription('inventory.validation.name_required');
    expect(box('unit_price')).toBeInvalid();
    expect(api.createItem).not.toHaveBeenCalled();
  });

  it('shows a taken SKU at its field', async () => {
    api.createItem.mockRejectedValue(new Error('SKU already exists'));
    const user = show('/inventory/new');
    await waitFor(() => expect(save()).toBeEnabled());
    await user.type(box('name'), 'Rod');
    await user.type(box('unit_price'), '5');
    await user.type(box('sku'), 'BEAN-1');
    await user.click(save());
    await waitFor(() => expect(box('sku')).toHaveAccessibleDescription('inventory.validation.sku_taken'));
    await waitFor(() => expect(box('sku')).toHaveFocus());
  });
});

describe('editing an item', () => {
  it('shows no form when the item fails to load, and can try again', async () => {
    api.getItem.mockRejectedValue(Object.assign(new Error('gone'), { status: 404 }));
    show('/inventory/edit/1');
    expect(await screen.findByText('inventory.item_not_found')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'common.save' })).toBeNull();
  });

  it('names every dropdown and keeps a unit and category no longer offered', async () => {
    api.getItem.mockResolvedValue(item({ unit_of_measure: 'gallon', category: { id: 3, name: 'Retired' } as InventoryItem['category'] }));
    show('/inventory/edit/1');
    expect(await screen.findByRole('combobox', { name: 'inventory.unit_of_measure' })).toHaveTextContent('gallon');
    expect(screen.getByRole('combobox', { name: 'inventory.category' })).toHaveTextContent('Retired');
    expect(screen.getByRole('combobox', { name: 'inventory.item_type' })).toBeInTheDocument();
  });

  it('says so when stock moved meanwhile, and saves against the new number', async () => {
    api.updateItem.mockRejectedValueOnce(Object.assign(new Error('changed'), {
      response: { data: { detail: { error_code: 'STOCK_CHANGED', details: { current_stock: 39 } } } },
    }));
    const user = show('/inventory/edit/1');
    const stock = await screen.findByLabelText('inventory.current_stock');
    await user.clear(stock);
    await user.type(stock, '50');
    await user.click(save());
    await waitFor(() => expect(stock).toHaveAccessibleDescription('inventory.form.stock_changed 39'));
    await user.click(save());
    await waitFor(() => expect(api.updateItem).toHaveBeenLastCalledWith(1, { current_stock: 50, expected_stock: 39 }));
  });

  it('warns before tracking is turned off with stock on hand', async () => {
    const user = show('/inventory/edit/1');
    await user.click(await screen.findByRole('switch', { name: 'inventory.track_stock' }));
    expect(screen.getByText('inventory.form.tracking_off_clears 42')).toBeInTheDocument();
  });

  it('asks before Cancel drops edits', async () => {
    const user = show('/inventory/edit/1');
    await user.type(await screen.findByLabelText(/^inventory\.name/), '!');
    await user.click(screen.getByRole('button', { name: 'common.cancel' }));
    expect(await screen.findByText('inventory.form.unsaved')).toBeInTheDocument();
    expect(screen.queryByText('the list')).toBeNull();
  });
});
