import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@/test/test-utils'
import EditInvoice from '../EditInvoice'

const api = vi.hoisted(() => ({
  getInvoice: vi.fn(), getHistory: vi.fn(), reReview: vi.fn(), getExpenses: vi.fn(), updateExpense: vi.fn(),
}))

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    invoiceApi: { ...actual.invoiceApi, getInvoice: api.getInvoice, getHistory: api.getHistory, reReview: api.reReview },
    expenseApi: { ...actual.expenseApi, getExpensesFiltered: api.getExpenses, updateExpense: api.updateExpense },
    clientApi: { ...actual.clientApi, getClients: () => Promise.resolve({ items: [{ id: 1, name: 'Acme', email: 'a@example.com', balance: 0, preferred_currency: 'USD' }] }) },
    discountRulesApi: { ...actual.discountRulesApi, getDiscountRules: () => Promise.resolve([]) },
    tenantApi: { ...actual.tenantApi, getTenantInfo: () => Promise.resolve({ default_currency: 'USD' }) },
    settingsApi: { ...actual.settingsApi, getSettings: () => Promise.resolve({}) },
    approvalApi: { ...actual.approvalApi, getApprovers: () => Promise.resolve([]) },
    inventoryApi: { ...actual.inventoryApi, getStockMovementsByReference: () => Promise.resolve([]) },
  }
})
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }))
vi.mock('@/components/ui/currency-display', () => ({ CurrencyDisplay: ({ amount }: { amount: number }) => <>{amount}</> }))

const invoice = {
  id: 1, number: 'INV-1', client_id: 1, client_name: 'Acme', status: 'pending', currency: 'USD',
  date: '2026-12-01T00:00:00Z', created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z', due_date: '2026-12-31T00:00:00',
  amount: 135, subtotal: 135, paid_amount: 0, notes: '', attachments: [], review_status: 'not_started',
  items: [{ id: 1, description: 'Design', quantity: 3, price: 45, amount: 135 }],
}
const expense = { id: 7, amount: 20, currency: 'USD', category: 'Travel', vendor: 'Rail Co' }

const show = () => {
  localStorage.setItem('user', JSON.stringify({ id: 1, email: 'a@example.com', role: 'admin' }))
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/invoices/edit/1']}>
        <Routes><Route path="/invoices/edit/:id" element={<EditInvoice />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const price = () => screen.findByRole('spinbutton', { name: 'Price, line 1' })
const total = async () => (await screen.findByTestId('invoice-live-total')).textContent

describe('Edit invoice page', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.getInvoice.mockResolvedValue(invoice)
    api.getHistory.mockResolvedValue([])
    api.getExpenses.mockImplementation(({ invoiceId }) => Promise.resolve(invoiceId ? [expense] : []))
  })

  it('keeps the total and the line total in step with the form', async () => {
    show()
    fireEvent.change(await price(), { target: { value: '200' } })

    await waitFor(async () => expect(await total()).toContain('$600.00'))
    expect(screen.getByTestId('line-total-0')).toHaveTextContent('$600.00')
    expect(screen.queryByText('$135.00')).not.toBeInTheDocument()
  })

  it('shows the form without waiting for the linked expenses', async () => {
    api.getExpenses.mockReturnValue(new Promise(() => {}))
    show()

    expect(await price()).toBeInTheDocument()
    expect(screen.queryByText('No Expenses Linked Yet')).not.toBeInTheDocument()
  })

  it('says when the linked expenses could not be loaded, and tries again', async () => {
    api.getExpenses.mockRejectedValueOnce(new Error('offline')).mockRejectedValueOnce(new Error('offline'))
    show()

    const message = await screen.findByText("Couldn't load the linked expenses.")
    fireEvent.click(message.closest('[role="alert"]')!.querySelector('button')!)

    expect(await screen.findByText('Rail Co')).toBeInTheDocument()
    expect(message).not.toBeInTheDocument()
  })

  it('does not count the history when it could not be loaded', async () => {
    api.getHistory.mockRejectedValueOnce(new Error('offline'))
    show()
    await price()

    fireEvent.click(await screen.findByRole('button', { name: 'View History' }))
    expect(await screen.findByText("Couldn't load the history.")).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No update history available')).toBeInTheDocument()
  })

  it('offers a retry when the invoice could not be loaded', async () => {
    api.getInvoice.mockRejectedValueOnce(Object.assign(new Error('boom'), { status: 500 }))
    show()

    expect(await screen.findByRole('heading', { name: "Couldn't load this invoice" })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to Invoices' })).toHaveAttribute('href', '/invoices')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await price()).toBeInTheDocument()
  })

  it('says an invoice that does not exist was not found', async () => {
    api.getInvoice.mockRejectedValue(Object.assign(new Error('gone'), { status: 404 }))
    show()

    expect(await screen.findByRole('heading', { name: 'Invoice Not Found' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it('sends one review however often the button is clicked', async () => {
    api.reReview.mockReturnValue(new Promise(() => {}))
    show()
    const button = await screen.findByRole('button', { name: /Trigger Review/ })
    fireEvent.click(button)
    fireEvent.click(button)

    expect(api.reReview).toHaveBeenCalledTimes(1)
    expect(button).toBeDisabled()
  })

  it('unlinks an expense', async () => {
    api.updateExpense.mockResolvedValue({ ...expense, invoice_id: null })
    show()
    const button = await screen.findByRole('button', { name: 'Unlink expense #7' })
    api.getExpenses.mockImplementation(({ invoiceId }) => Promise.resolve(invoiceId ? [] : [expense]))
    fireEvent.click(button)

    await waitFor(() => expect(screen.queryByText('Rail Co')).not.toBeInTheDocument())
    expect(api.updateExpense).toHaveBeenCalledWith(7, { invoice_id: null })
  })
})
