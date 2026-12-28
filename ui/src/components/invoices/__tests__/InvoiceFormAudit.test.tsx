import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render as renderBare } from '@testing-library/react'
import { Link, MemoryRouter, useLocation } from 'react-router-dom'
import { act, fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { InvoiceForm } from '@/components/invoices/InvoiceForm'
import { InvoiceCreationChoice } from '@/components/invoices/InvoiceCreationChoice'
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges'

const api = vi.hoisted(() => ({ create: vi.fn(), request: vi.fn() }))

vi.mock('@/lib/api', async (orig) => {
  const actual = await (orig() as Promise<any>)
  return {
    ...actual,
    apiRequest: api.request,
    clientApi: {
      ...actual.clientApi,
      getClients: () => Promise.resolve({ items: [{ id: 1, name: 'Client A', email: 'a@example.com', preferred_currency: 'USD' }] }),
    },
    discountRulesApi: { ...actual.discountRulesApi, getDiscountRules: () => Promise.resolve([]) },
    tenantApi: { ...actual.tenantApi, getTenantInfo: () => Promise.resolve({ default_currency: 'USD' }) },
    settingsApi: { ...actual.settingsApi, getSettings: () => Promise.resolve({}) },
    invoiceApi: { ...actual.invoiceApi, createInvoice: api.create },
  }
})
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }))
vi.mock('@/components/FeatureGate', () => ({ FeatureGate: ({ children }: any) => <>{children}</> }))

const items = [{ description: 'Work', quantity: 1, price: 10 }]
const loaded = () => screen.findByLabelText('Due Date')

beforeEach(() => vi.clearAllMocks())

describe('invoice form', () => {
  it('names every field and button, and help icons do not save the invoice', async () => {
    render(<InvoiceForm initialData={{ client: '1', items } as any} />)
    await loaded()

    expect(screen.getByLabelText('Item Description, line 1')).toHaveValue('Work')
    expect(screen.getByLabelText('Quantity, line 1')).toHaveValue(1)
    for (const button of screen.getAllByRole('button')) expect(button).toHaveAccessibleName()

    fireEvent.click(screen.getByRole('button', { name: 'Client Selection' }))
    await act(async () => {})
    expect(api.create).not.toHaveBeenCalled()
  })

  it('moves focus to the client when it is missing', async () => {
    render(<InvoiceForm initialData={{ items } as any} />)
    await loaded()

    fireEvent.submit(document.querySelector('form')!)

    expect(await screen.findByText('Client is required')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Client' })).toHaveFocus())
    expect(api.create).not.toHaveBeenCalled()
  })

  it('offers to add the client an imported PDF names', async () => {
    render(<InvoiceForm initialData={{ items } as any} openNewClientOnInit prefillNewClient={{ name: 'New Co', email: 'n@example.com' } as any} />)

    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    expect(document.querySelector('#new-client-name')).toHaveValue('New Co')
  })

  it('previews what is in the form, not what was saved', async () => {
    const previewRef = { current: null as any }
    render(<InvoiceForm initialData={{ client: '1', items } as any} previewRef={previewRef} />)
    await loaded()

    fireEvent.change(screen.getByLabelText('Price, line 1'), { target: { value: '75' } })
    fireEvent.change(screen.getByLabelText('Due Date'), { target: { value: '2026-05-06' } })

    expect(previewRef.current()).toMatchObject({
      amount: 75, client_id: 1, due_date: '2026-05-06', items: [{ description: 'Work', price: 75 }],
    })
  })
})

describe('PDF import', () => {
  it('hands on the matched client along with the invoice data', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const data = { invoice_data: { date: '2026-11-01' }, client_exists: true, existing_client: { id: 4, name: 'Known Co' } }
    api.request.mockResolvedValueOnce({ success: true, task_id: 't1' }).mockResolvedValueOnce({ status: 'completed', data })
    const onPdfImport = vi.fn()
    render(<InvoiceCreationChoice onManualCreate={vi.fn()} onPdfImport={onPdfImport} />)
    const file = new File(['pdf'], 'a.pdf', { type: 'application/pdf' })

    fireEvent.change(document.querySelector('#pdf-upload')!, { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /import from pdf/i }))
    await act(() => vi.advanceTimersByTimeAsync(3500))
    vi.useRealTimers()

    expect(onPdfImport).toHaveBeenCalledWith(data, file)
  })
})

describe('useUnsavedChanges', () => {
  // The test setup replaces window.history, so the route is read from the router.
  const Page = ({ dirty }: { dirty: boolean }) => {
    const { leave, unsavedDialog } = useUnsavedChanges(dirty)
    return (
      <>
        <output>{useLocation().pathname}</output>
        <Link to="/clients">Clients</Link>
        <button onClick={() => leave('/invoices')}>Cancel</button>
        {unsavedDialog}
      </>
    )
  }
  const show = (dirty: boolean) =>
    renderBare(<MemoryRouter initialEntries={['/invoices/new']}><Page dirty={dirty} /></MemoryRouter>)
  const route = () => document.querySelector('output')!.textContent

  it('asks before a link discards edits, and goes there once confirmed', async () => {
    show(true)

    fireEvent.click(screen.getByText('Clients'))
    expect(route()).toBe('/invoices/new')
    fireEvent.click(await screen.findByRole('button', { name: 'Discard changes' }))
    await waitFor(() => expect(route()).toBe('/clients'))
  })

  it('stays put when the user keeps editing', async () => {
    show(true)

    fireEvent.click(screen.getByText('Cancel'))
    fireEvent.click(await screen.findByRole('button', { name: 'Keep editing' }))
    await act(async () => {})
    expect(route()).toBe('/invoices/new')
  })

  it('does not ask when nothing changed', async () => {
    show(false)

    fireEvent.click(screen.getByText('Cancel'))
    await waitFor(() => expect(route()).toBe('/invoices'))
  })
})
