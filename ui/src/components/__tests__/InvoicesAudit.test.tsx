import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import Invoices from '@/pages/Invoices'

const getInvoices = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', async (original) => {
  const actual = await original<typeof import('@/lib/api')>()
  return { ...actual, invoiceApi: { ...actual.invoiceApi, getInvoices } }
})
vi.mock('@/utils/auth', async (original) => ({ ...await original<typeof import('@/utils/auth')>(), canPerformActions: () => true }))

const invoice = { id: 1, number: 'INV-001', client_name: 'Example', amount: 10, paid_amount: 0, currency: 'USD', status: 'draft', created_at: '2026-01-01', due_date: '2026-01-02', labels: [] }

describe('invoice list recovery and search', () => {
  beforeEach(() => { getInvoices.mockReset() })

  it('passes search to the API instead of filtering a single page', async () => {
    getInvoices.mockImplementation(async (_status, _label, _skip, _limit, search) => ({ items: search ? [invoice] : [], total: search ? 1 : 0 }))
    render(<Invoices />)
    fireEvent.change(screen.getByRole('textbox', { name: /search/i }), { target: { value: 'Example' } })
    await waitFor(() => expect(screen.getByText('INV-001')).toBeInTheDocument())
    expect(getInvoices).toHaveBeenLastCalledWith(undefined, undefined, 0, 50, 'Example')
  })

  it('offers retry when the invoice request fails', async () => {
    getInvoices.mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ items: [invoice], total: 1 })
    render(<Invoices />)
    const retry = await screen.findByRole('button', { name: /try again/i })
    fireEvent.click(retry)
    expect(await screen.findByText('INV-001')).toBeInTheDocument()
  })
})
