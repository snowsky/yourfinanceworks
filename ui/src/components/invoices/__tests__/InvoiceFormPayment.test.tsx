import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { InvoiceForm } from '@/components/invoices/InvoiceForm'

const update = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    clientApi: { ...actual.clientApi, getClients: () => Promise.resolve({ items: [{ id: 1, name: 'Client A', email: 'a@example.com' }] }) },
    discountRulesApi: { ...actual.discountRulesApi, getDiscountRules: () => Promise.resolve([]) },
    tenantApi: { ...actual.tenantApi, getTenantInfo: () => Promise.resolve({ default_currency: 'USD' }) },
    settingsApi: { ...actual.settingsApi, getSettings: () => Promise.resolve({}) },
    invoiceApi: { ...actual.invoiceApi, updateInvoice: update },
  }
})
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))

const open = async (over: object) => {
  const invoice = {
    id: 5, number: 'INV-5', client_id: 1, client_name: 'Client A', date: '2026-03-01', due_date: '2026-03-31',
    amount: 100, currency: 'USD', paid_amount: 0, status: 'pending', notes: '', is_recurring: false,
    items: [{ id: 1, description: 'Work', quantity: 1, price: 100, amount: 100 }], ...over,
  }
  render(<InvoiceForm invoice={invoice as any} isEdit canEditPayment />)
  return screen.findByLabelText('Paid Amount')
}
const submit = () => fireEvent.submit(document.querySelector('form')!)

beforeEach(() => { update.mockReset().mockRejectedValue(new Error('stop here')) })

describe('InvoiceForm payments', () => {
  it('asks before removing recorded payments', async () => {
    const paid = await open({ status: 'partially_paid', paid_amount: 40 })
    fireEvent.change(paid, { target: { value: '10' } })
    submit()

    expect(await screen.findByText(/removes .*30\.00/)).toBeInTheDocument()
    expect(update).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Remove and save' }))
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][1]).toMatchObject({ paid_amount: 10, expected_paid_amount: 40 })
  })

  it('refuses an overpayment and points at the amount', async () => {
    const paid = await open({})
    fireEvent.change(paid, { target: { value: '250' } })
    submit()

    expect(await screen.findByText("Paid amount can't be more than the invoice total")).toBeInTheDocument()
    expect(paid).toHaveFocus()
    expect(update).not.toHaveBeenCalled()
  })

  it('still saves an invoice that was already overpaid', async () => {
    await open({ status: 'paid', paid_amount: 120 })
    submit()
    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][1]).toMatchObject({ status: 'paid', expected_paid_amount: 120 })
    expect(update.mock.calls[0][1]).not.toHaveProperty('paid_amount')
  })

  it.each(['paid', 'partially_paid'])('lets the server restore the earlier status when payments on a %s invoice are cleared', async (status) => {
    const paid = await open({ status, paid_amount: status === 'paid' ? 100 : 40 })
    fireEvent.change(paid, { target: { value: '' } })
    submit()
    fireEvent.click(await screen.findByRole('button', { name: 'Remove and save' }))

    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][1]).toMatchObject({ paid_amount: 0 })
    expect([undefined, status]).toContain(update.mock.calls[0][1].status)
  })

  it('leaves working out the status of a payment to the server', async () => {
    const paid = await open({ status: 'overdue' })
    fireEvent.change(paid, { target: { value: '45' } })
    submit()

    await waitFor(() => expect(update).toHaveBeenCalled())
    expect(update.mock.calls[0][1]).toMatchObject({ paid_amount: 45, expected_paid_amount: 0 })
    expect(update.mock.calls[0][1]).not.toHaveProperty('status')
  })

  it('sends no payment or status when only something else changed', async () => {
    await open({ status: 'partially_paid', paid_amount: 40 })
    submit()

    await waitFor(() => expect(update).toHaveBeenCalled())
    for (const field of ['status', 'paid_amount', 'expected_paid_amount']) {
      expect(update.mock.calls[0][1]).not.toHaveProperty(field)
    }
  })
})
