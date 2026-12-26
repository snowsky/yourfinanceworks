import React from 'react'
import { describe, it, beforeEach, expect, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@/test/test-utils'
import Invoices from '@/pages/Invoices'
import appSource from '@/App.tsx?raw'

vi.mock('@/utils/auth', async (orig) => ({ ...(await orig<object>()), canPerformActions: () => true }))
vi.mock('@/hooks/usePermissions', async (orig) => ({
  ...(await orig<object>()),
  usePermissionChecker: () => ({ isLoading: false, isSuperuser: false, hasPermission: () => true, effectiveLevel: () => 'admin' }),
}))

const mockGetInvoices = vi.fn()
const mockCloneInvoice = vi.fn()
const mockUpdateInvoice = vi.fn()

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    invoiceApi: {
      ...actual.invoiceApi,
      getInvoices: (...args: any[]) => mockGetInvoices(...args),
      cloneInvoice: (...args: any[]) => mockCloneInvoice(...args),
      updateInvoice: (...args: any[]) => mockUpdateInvoice(...args),
    },
  }
})

// Capture navigation calls
const mockNavigate = vi.fn()
vi.mock('react-router-dom', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  }
})

describe('Invoices clone action', () => {
  beforeEach(() => {
    mockGetInvoices.mockReset()
    mockCloneInvoice.mockReset()
    mockUpdateInvoice.mockReset()
    mockNavigate.mockReset()
  })

  it('shows Clone button and clones an invoice, then navigates to edit page', async () => {
    mockGetInvoices.mockResolvedValue({ total: 1, items: [
      { id: 10, number: 'INV-0010', client_id: 1, client_name: 'Acme Co', created_at: new Date().toISOString(), due_date: new Date().toISOString(), amount: 100, currency: 'USD', paid_amount: 0, status: 'draft', notes: '', items: [], updated_at: new Date().toISOString(), is_recurring: false },
    ] })
    mockCloneInvoice.mockResolvedValueOnce({ id: 99, number: 'INV-0099', created_at: '2026-05-02T23:39:47Z' })
    mockUpdateInvoice.mockResolvedValueOnce({})

    render(<Invoices />)

    // Wait for invoice to render
    await waitFor(() => expect(screen.getByText('INV-0010')).toBeInTheDocument())

    fireEvent.click(screen.getByRole('button', { name: 'Card view' }))
    fireEvent.keyDown(await screen.findByRole('button', { name: /Actions for.*INV-0010/ }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Clone Invoice' }))

    await waitFor(() => {
      expect(mockCloneInvoice).toHaveBeenCalledWith(10)
      expect(mockUpdateInvoice).toHaveBeenCalledWith(99, { due_date: '2026-06-02' })
      expect(mockNavigate).toHaveBeenCalledWith('/invoices/edit/99')
    })
  })

  it('links "with inventory" to a page that exists', async () => {
    mockGetInvoices.mockResolvedValue({ total: 0, items: [] })
    render(<Invoices />)

    fireEvent.keyDown(await screen.findByRole('button', { name: 'More ways to create an invoice' }), { key: 'Enter' })

    const href = (await screen.findByRole('menuitem', { name: /Create with Inventory/i })).getAttribute('href')
    expect(appSource).toContain(`path="${href}"`)
  })
})
