import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import Invoices from '@/pages/Invoices'

const api = vi.hoisted(() => ({ getInvoices: vi.fn(), reReview: vi.fn(), deleteInvoice: vi.fn() }))
const access = vi.hoisted(() => ({ canWrite: true }))
vi.mock('@/lib/api', async (original) => {
  const actual = await original<typeof import('@/lib/api')>()
  return { ...actual, invoiceApi: { ...actual.invoiceApi, ...api } }
})
vi.mock('@/utils/auth', async (original) => ({ ...await original<typeof import('@/utils/auth')>(), canPerformActions: () => access.canWrite }))
vi.mock('@/hooks/usePermissions', async (original) => ({
  ...await original<object>(),
  usePermissionChecker: () => ({ isLoading: false, isSuperuser: false, hasPermission: () => access.canWrite, effectiveLevel: () => null }),
}))

const invoice = (over: object = {}) => ({
  id: 1, number: 'INV-001', client_name: 'Example', amount: 100, paid_amount: 25, currency: 'USD', status: 'pending',
  created_at: '2026-12-30T00:00:00+00:00', due_date: '2027-01-30T00:00:00', labels: ['retainer'], ...over,
})
const row = async (number = 'INV-001') => (await screen.findByRole('link', { name: number }, { timeout: 5000 })).closest('tr') as HTMLElement

describe('invoice list', () => {
  beforeEach(() => {
    // The shared setup stubs localStorage out; column choices need a working one.
    const stored = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => { stored.set(key, value) },
      removeItem: (key: string) => { stored.delete(key) },
    })
    access.canWrite = true
    api.getInvoices.mockReset().mockResolvedValue({ items: [invoice()], total: 1, pending_review_total: 7 })
    api.reReview.mockReset().mockResolvedValue({})
  })

  afterEach(() => vi.unstubAllGlobals())

  it('shows due and invoice dates as the days that were entered', async () => {
    render(<Invoices />)
    const cells = within(await row())
    expect(cells.getByText('Jan 30, 2027')).toBeInTheDocument()
    expect(cells.getByText('Dec 30, 2026')).toBeInTheDocument()
  })

  it('lets a viewer open an invoice but offers no write controls', async () => {
    access.canWrite = false
    render(<Invoices />)
    const cells = within(await row())
    expect(cells.getByRole('link', { name: 'INV-001' })).toHaveAttribute('href', '/invoices/view/1')
    expect(cells.queryByRole('checkbox')).toBeNull()
    expect(cells.queryByRole('textbox')).toBeNull()
    expect(cells.queryByRole('button')).toBeNull()
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument()
  })

  it('counts reviews across every page, using the server total', async () => {
    render(<Invoices />)
    await row()
    expect(screen.getByText('Review: 7')).toBeInTheDocument()
  })

  it('shows no outstanding balance on a cancelled invoice', async () => {
    api.getInvoices.mockResolvedValue({ items: [invoice({ status: 'cancelled' })], total: 1 })
    render(<Invoices />)
    const cells = within(await row())
    expect(cells.getByText('$100.00')).toBeInTheDocument()
    expect(cells.queryByText('$75.00')).toBeNull()
  })

  it('goes back to the last page when the current one no longer exists', async () => {
    let total = 51
    api.getInvoices.mockImplementation(async (_s, _l, skip) => ({ items: skip >= total ? [] : [invoice({ number: `AT-${skip}` })], total }))
    render(<Invoices />)
    await row('AT-0')
    fireEvent.click(screen.getByRole('button', { name: 'Go to page 2' }))
    await row('AT-50')
    total = 50
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    await row('AT-0')
    expect(screen.getByRole('button', { name: 'Go to page 1' })).toHaveAttribute('aria-current', 'page')
  })

  it('says when selected invoices are not in the list', async () => {
    api.getInvoices.mockImplementation(async (_s, _l, _k, _p, search) => ({ items: [search ? invoice({ id: 2, number: 'INV-002' }) : invoice()], total: 1 }))
    render(<Invoices />)
    fireEvent.click(within(await row()).getByRole('checkbox'))
    expect(screen.getByText('1 invoice selected')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('textbox', { name: /search/i }), { target: { value: '002' } })
    await row('INV-002')
    expect(screen.getByText('1 is not shown in the current list')).toBeInTheDocument()
  })

  it('keeps the invoices whose review did not start selected', async () => {
    api.getInvoices.mockResolvedValue({ items: [invoice(), invoice({ id: 2, number: 'INV-002' })], total: 2 })
    api.reReview.mockImplementation(async (id: number) => { if (id === 2) throw new Error('no') })
    render(<Invoices />)
    fireEvent.click(within(await row()).getByRole('checkbox'))
    fireEvent.click(within(await row('INV-002')).getByRole('checkbox'))
    const bar = screen.getByText('2 invoices selected').closest('.dashboard-highlight-item') as HTMLElement
    fireEvent.click(within(bar).getByRole('button', { name: 'Run review' }))
    expect(await screen.findByText('1 invoice selected')).toBeInTheDocument()
    expect(within(await row('INV-002')).getByRole('checkbox')).toBeChecked()
  })

  it('drops a deleted invoice from the selection', async () => {
    api.deleteInvoice.mockResolvedValue({})
    render(<Invoices />)
    fireEvent.click(within(await row()).getByRole('checkbox'))
    fireEvent.keyDown(screen.getByRole('button', { name: /Actions for.*INV-001/ }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }))
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /delete/i }))
    await waitFor(() => expect(screen.queryByText('1 invoice selected')).toBeNull())
    expect(api.deleteInvoice).toHaveBeenCalledWith(1)
  })

  it('does not flag columns that are hidden by default', async () => {
    render(<Invoices />)
    await row()
    expect(screen.getByRole('button', { name: 'Columns' })).toHaveTextContent(/^Columns$/)
  })

  it('sorts through the API and exposes the direction', async () => {
    render(<Invoices />)
    await row()
    fireEvent.click(screen.getByRole('button', { name: 'Due Date' }))
    await waitFor(() => expect(api.getInvoices).toHaveBeenLastCalledWith(undefined, undefined, 0, 50, undefined, { by: 'due_date', dir: 'desc' }))
    await waitFor(() => expect(screen.getByRole('columnheader', { name: 'Due Date' })).toHaveAttribute('aria-sort', 'descending'))
  })

  it('gives people who never changed columns the new defaults, and keeps real choices', async () => {
    const key = 'invoice-app-columns-invoices'
    localStorage.setItem(key, JSON.stringify({ id: true, labels: true, statement: true }))
    const first = render(<Invoices />)
    await row()
    expect(screen.queryByRole('columnheader', { name: 'ID' })).toBeNull()
    first.unmount()

    localStorage.setItem(key, JSON.stringify({ id: true, labels: false }))
    render(<Invoices />)
    await row()
    expect(screen.getByRole('columnheader', { name: 'ID' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Labels' })).toBeNull()
  })
})
