import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { InvoiceForm } from '@/components/invoices/InvoiceForm'

const save = vi.hoisted(() => ({ update: vi.fn(), create: vi.fn() }))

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
    invoiceApi: { ...actual.invoiceApi, updateInvoice: save.update, createInvoice: save.create },
  }
})
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))

const items = [{ id: 1, description: 'Work', quantity: 1, price: 10, amount: 10 }]

const submit = async () => {
  await waitFor(() => expect(screen.getByText('Client A')).toBeInTheDocument())
  fireEvent.submit(document.querySelector('form')!)
}

afterEach(() => vi.unstubAllEnvs())

describe('InvoiceForm dates', () => {
  it.each(['Europe/Berlin', 'America/New_York'])('keeps the due date when an invoice is saved in %s', async (zone) => {
    vi.stubEnv('TZ', zone)
    save.update.mockReset().mockRejectedValue(new Error('stop here'))
    const invoice = {
      id: 23, number: 'INV-0023', client_id: 1, client_name: 'Client A',
      created_at: '2026-03-01T00:00:00+00:00', updated_at: '2026-03-01T00:00:00+00:00',
      date: '2026-03-01T00:00:00+00:00',
      due_date: '2026-03-31T00:00:00', // how the API sends it
      amount: 10, currency: 'USD', paid_amount: 0, status: 'draft', notes: '', items, is_recurring: false,
    }

    render(<InvoiceForm invoice={invoice as any} isEdit />)
    await submit()

    await waitFor(() => expect(save.update).toHaveBeenCalled())
    expect(save.update.mock.calls[0][1].due_date).toBe('2026-03-31')
  })

  it.each([
    ['Europe/Berlin', 0],
    ['America/New_York', 23],
  ])('saves a new invoice with the dates shown on screen in %s', async (zone, hour) => {
    vi.stubEnv('TZ', zone)
    save.create.mockReset().mockRejectedValue(new Error('stop here'))

    render(<InvoiceForm initialData={{
      client: '1',
      invoiceNumber: 'INV-1',
      date: new Date(2026, 2, 1, hour, 30),
      dueDate: new Date(2026, 2, 31, hour, 30),
      items,
    } as any} />)
    await submit()

    await waitFor(() => expect(save.create).toHaveBeenCalled())
    expect(save.create.mock.calls[0][0]).toMatchObject({ date: '2026-03-01', due_date: '2026-03-31' })
  })

  const saved = (over = {}) => ({
    id: 23, number: 'INV-0023', client_id: 1, client_name: 'Client A',
    created_at: '2026-03-01T00:00:00+00:00', date: '2026-03-01T00:00:00+00:00', due_date: '2026-03-31T00:00:00',
    amount: 10, currency: 'USD', paid_amount: 0, status: 'draft', notes: '', items, is_recurring: false, ...over,
  }) as any

  it.each(['Europe/Berlin', 'America/New_York'])('shows the stored dates, and sends the invoice date only once changed, in %s', async (zone) => {
    vi.stubEnv('TZ', zone)
    save.update.mockReset().mockRejectedValue(new Error('stop here'))

    render(<InvoiceForm invoice={saved()} isEdit />)
    await waitFor(() => expect(screen.getByText('Client A')).toBeInTheDocument())
    expect(screen.getByLabelText('Invoice Date')).toHaveValue('2026-03-01')
    expect(screen.getByLabelText('Due Date')).toHaveValue('2026-03-31')

    fireEvent.change(screen.getByLabelText('Due Date'), { target: { value: '2026-04-15' } })
    await submit()
    await waitFor(() => expect(save.update).toHaveBeenCalledTimes(1))
    expect(save.update.mock.calls[0][1].due_date).toBe('2026-04-15')
    expect(save.update.mock.calls[0][1]).not.toHaveProperty('date')

    fireEvent.change(screen.getByLabelText('Invoice Date'), { target: { value: '2026-03-02' } })
    await waitFor(() => { fireEvent.submit(document.querySelector('form')!); expect(save.update).toHaveBeenCalledTimes(2) })
    expect(save.update.mock.calls[1][1].date).toBe('2026-03-02')
  })

  it('will not save without a due date', async () => {
    save.update.mockReset()
    render(<InvoiceForm invoice={saved()} isEdit />)
    await waitFor(() => expect(screen.getByText('Client A')).toBeInTheDocument())

    fireEvent.change(screen.getByLabelText('Due Date'), { target: { value: '' } })
    await submit()

    expect(await screen.findByText('Enter a valid date')).toBeInTheDocument()
    expect(save.update).not.toHaveBeenCalled()
  })
})
