import { beforeEach, describe, expect, it, vi } from 'vitest'
// Not '@/test/test-utils': it replaces the feature context with one where everything is licensed.
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { toast } from 'sonner'
import { FeatureGate } from '@/components/FeatureGate'
import { InvoiceCreationChoice } from '@/components/invoices/InvoiceCreationChoice'

const state = vi.hoisted(() => ({ enabled: false, expired: true, refetch: vi.fn(), request: vi.fn() }))

vi.mock('@/contexts/FeatureContext', () => ({
  useFeatures: () => ({
    isFeatureEnabled: () => state.enabled,
    isFeatureExpired: () => state.expired,
    loading: false,
    licenseStatus: null,
    error: null,
    refetch: state.refetch,
  }),
}))
vi.mock('@/lib/api', async (orig) => ({ ...(await (orig() as Promise<any>)), apiRequest: state.request }))
vi.mock('react-i18next', async () => {
  const { mockT } = await import('@/test/mockT')
  return { useTranslation: () => ({ t: mockT }), initReactI18next: { type: '3rdParty', init: () => {} } }
})
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }))

const show = (onManualCreate = vi.fn()) => {
  render(<InvoiceCreationChoice onManualCreate={onManualCreate} onPdfImport={vi.fn()} onInventoryCreate={vi.fn()} />, { wrapper: MemoryRouter })
  return onManualCreate
}

beforeEach(() => {
  vi.clearAllMocks()
  state.enabled = false
  state.expired = true
})

describe('invoice PDF import and the license', () => {
  it('locks the import card when the license has expired, without adding a banner to the cards', () => {
    show()

    expect(screen.getByRole('heading', { name: 'Import from PDF' })).toBeInTheDocument()
    expect(document.querySelector('#pdf-upload')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByRole('link', { name: 'Renew License' })).toHaveAttribute('href', '/settings?tab=license')
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(3)
  })

  it('hides the import card when the feature was never licensed', () => {
    state.expired = false
    show()

    expect(screen.queryByRole('heading', { name: 'Import from PDF' })).toBeNull()
  })

  const importPdf = () => {
    fireEvent.change(document.querySelector('#pdf-upload')!, {
      target: { files: [new File(['pdf'], 'a.pdf', { type: 'application/pdf' })] },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Import from PDF' }))
  }

  it('names the license when the server refuses the import, and stays on the page', async () => {
    state.enabled = true
    state.request.mockRejectedValue(Object.assign(new Error('needs a license'), { status: 402 }))
    const onManualCreate = show()
    importPdf()

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(expect.stringMatching(/license/i)))
    expect(onManualCreate).not.toHaveBeenCalled()
    expect(state.refetch).toHaveBeenCalled()
  })

  it('still falls back to the manual form when reading the PDF fails', async () => {
    state.enabled = true
    state.request.mockRejectedValue(Object.assign(new Error('boom'), { status: 500 }))
    const onManualCreate = show()
    importPdf()

    await waitFor(() => expect(onManualCreate).toHaveBeenCalled())
  })

  it('keeps the banner and content for gates that do not supply an expired state', () => {
    render(<FeatureGate feature="reporting"><p>Report</p></FeatureGate>, { wrapper: MemoryRouter })

    expect(screen.getByRole('alert')).toHaveTextContent('License Expired')
    expect(screen.queryByRole('heading')).toBeNull()
    expect(screen.getByText('Report')).toBeInTheDocument()
  })
})
