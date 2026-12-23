import { describe, it, expect, vi } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@/test/test-utils'
import { toast } from 'sonner'
import { InvoiceForm } from '@/components/invoices/InvoiceForm'

const mockUpdateInvoice = vi.fn()

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    clientApi: {
      ...actual.clientApi,
      getClients: () => Promise.resolve({
        items: [{ id: 1, name: 'Client A', email: 'a@example.com', preferred_currency: 'USD' }],
      }),
    },
    discountRulesApi: { ...actual.discountRulesApi, getDiscountRules: () => Promise.resolve([]) },
    tenantApi: { ...actual.tenantApi, getTenantInfo: () => Promise.resolve({ default_currency: 'USD' }) },
    settingsApi: { ...actual.settingsApi, getSettings: () => Promise.resolve({}) },
    expenseApi: { ...actual.expenseApi, getExpensesFiltered: () => Promise.resolve([]) },
    invoiceApi: {
      ...actual.invoiceApi,
      updateInvoice: (...args: any[]) => mockUpdateInvoice(...args),
    },
  }
})

vi.mock('sonner', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return { ...actual, toast: { ...actual.toast, error: vi.fn(), success: vi.fn() } }
})

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }))

describe('InvoiceForm save errors', () => {
  it("shows the server's reason when an update is refused", async () => {
    const reason = 'This invoice requires approval before it can be marked as sent'
    mockUpdateInvoice.mockRejectedValueOnce(new Error(reason))
    const now = new Date().toISOString()
    const invoice = {
      id: 23,
      number: 'INV-0023',
      client_id: 1,
      client_name: 'Client A',
      created_at: now,
      updated_at: now,
      date: now,
      due_date: now,
      amount: 10,
      currency: 'USD',
      paid_amount: 0,
      status: 'draft',
      notes: '',
      items: [{ id: 1, description: 'Work', quantity: 1, price: 10, amount: 10 }],
      is_recurring: false,
    }

    render(<InvoiceForm invoice={invoice as any} isEdit={true} />)
    await waitFor(() => expect(screen.getByText('Client A')).toBeInTheDocument())

    fireEvent.submit(document.querySelector('form')!)

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(reason))
  })
})
