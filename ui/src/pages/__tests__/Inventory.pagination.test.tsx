import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@/test/test-utils';
import Inventory from '../Inventory';

const { getItems } = vi.hoisted(() => ({ getItems: vi.fn() }));
vi.mock('@/lib/api', () => ({
  currencyApi: { getSupportedCurrencies: async () => [] },
  getErrorMessage: () => 'Request failed',
  inventoryApi: {
    getItems,
    getCategories: async () => [],
    getAnalytics: async () => ({ total_items: 101 }),
    getAdvancedAnalytics: async () => null,
    getSalesVelocity: async () => null,
    getForecasting: async () => null,
  },
}));

const lateItem = {
  id: 101,
  name: 'Late catalogue item',
  sku: 'SKU-101',
  is_active: true,
  unit_price: 10,
  currency: 'USD',
  current_stock: 1,
  track_stock: true,
};

describe('Inventory pagination and search', () => {
  beforeEach(() => {
    getItems.mockReset();
  });

  it('reaches the next page and searches the catalogue from the first page', async () => {
    getItems.mockImplementation(async ({ query, skip }) => {
      if (query || skip === 100) {
        return { items: [lateItem], total: query ? 1 : 101, has_more: false };
      }
      return { items: [{ ...lateItem, id: 1, name: 'First catalogue item' }], total: 101, has_more: true };
    });

    const user = userEvent.setup();
    render(<Inventory />);
    await screen.findByText('First catalogue item');
    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Late catalogue item')).toBeInTheDocument();

    await user.type(screen.getByRole('textbox', { name: 'Search items...' }), 'SKU-101');
    await waitFor(() => expect(getItems).toHaveBeenLastCalledWith(
      expect.objectContaining({ skip: 0, limit: 100, query: 'SKU-101' }),
    ));
    expect(await screen.findByText('Late catalogue item')).toBeInTheDocument();
    expect(screen.queryByText('First catalogue item')).not.toBeInTheDocument();
  });

  it('refreshes the list on return even when its cached page is fresh', async () => {
    getItems.mockResolvedValueOnce({ items: [lateItem], total: 1, has_more: false });
    const { rerender } = render(<Inventory />);
    expect(await screen.findByText('Late catalogue item')).toBeInTheDocument();

    rerender(<div>Item form</div>);
    getItems.mockResolvedValueOnce({
      items: [{ ...lateItem, name: 'Updated catalogue item' }],
      total: 1,
      has_more: false,
    });
    rerender(<Inventory />);

    expect(await screen.findByText('Updated catalogue item')).toBeInTheDocument();
    expect(getItems).toHaveBeenCalledTimes(2);
  });
});
