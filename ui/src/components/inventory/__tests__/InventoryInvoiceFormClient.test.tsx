import { expect, it, vi } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { InventoryInvoiceForm } from '../InventoryInvoiceForm'

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    clientApi: {
      ...actual.clientApi,
      getClients: () => Promise.resolve({
        items: [{ id: 1, name: 'Client A', email: 'a@example.com', balance: 0, preferred_currency: 'USD' }],
      }),
    },
    discountRulesApi: { ...actual.discountRulesApi, getDiscountRules: () => Promise.resolve([]) },
    tenantApi: { ...actual.tenantApi, getTenantInfo: () => Promise.resolve({ default_currency: 'USD' }) },
    settingsApi: { ...actual.settingsApi, getSettings: () => Promise.resolve({}) },
    expenseApi: { ...actual.expenseApi, getExpensesFiltered: () => Promise.resolve([]) },
  }
})

it('links the client label to the picker', async () => {
  render(<InventoryInvoiceForm />)

  expect(await screen.findByLabelText(/^Client \*$/)).toHaveAttribute('role', 'combobox')
})
