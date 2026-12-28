import { renderHook, waitFor, act } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import { useAttachmentManagement } from '../useAttachmentManagement'

const invoiceApi = vi.hoisted(() => ({
  uploadAttachment: vi.fn(), deleteAttachment: vi.fn(), previewAttachmentBlob: vi.fn(),
}))
vi.mock('@/lib/api', () => ({ invoiceApi, API_BASE_URL: '' }))
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))

const pdf = (name = 'test.pdf') => new File(['pdf'], name, { type: 'application/pdf' })
const invoice = { id: 7, attachments: [{ id: 1, filename: 'old.pdf' }, { id: 2, filename: 'keep.pdf' }] } as any

describe('useAttachmentManagement', () => {
  beforeEach(() => vi.clearAllMocks())

  it('starts empty for a new invoice', () => {
    const { result } = renderHook(() => useAttachmentManagement({}))

    expect(result.current.invoiceAttachments).toEqual([])
    expect(result.current.existingAttachments).toEqual([])
  })

  it('starts with the file a new invoice was created from', async () => {
    const file = pdf()
    const { result } = renderHook(() => useAttachmentManagement({ attachment: file }))

    await waitFor(() => expect(result.current.invoiceAttachments).toEqual([file]))
  })

  it('adds and removes files before saving', () => {
    const { result } = renderHook(() => useAttachmentManagement({}))

    act(() => result.current.addFiles([pdf('a.pdf'), pdf('b.pdf')]))
    act(() => result.current.removeNewFile(0))

    expect(result.current.invoiceAttachments.map((f) => f.name)).toEqual(['b.pdf'])
  })

  it('refuses files the server would reject, and keeps the rest', () => {
    const { result } = renderHook(() => useAttachmentManagement({}))
    const big = pdf('big.pdf')
    Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 })

    act(() => result.current.addFiles([pdf('ok.pdf'), new File(['x'], 'tool.exe'), big]))

    expect(result.current.invoiceAttachments.map((f) => f.name)).toEqual(['ok.pdf'])
    expect(toast.error).toHaveBeenCalledTimes(2)
    expect(toast.error).toHaveBeenCalledWith('big.pdf is larger than 10 MB')
  })

  it('uploads every file, and names the one that failed', async () => {
    invoiceApi.uploadAttachment.mockRejectedValueOnce(new Error('too big')).mockResolvedValueOnce({ id: 9 })
    const { result } = renderHook(() => useAttachmentManagement({}))
    act(() => result.current.addFiles([pdf('a.pdf'), pdf('b.pdf')]))

    let uploaded: unknown
    await act(async () => { uploaded = await result.current.uploadAttachments(7) })

    expect(uploaded).toEqual([{ id: 9 }])
    expect(toast.error).toHaveBeenCalledWith('Failed to upload a.pdf')
    expect(result.current.isUploading).toBe(false)
  })

  it('takes a saved file off the list only once the server has deleted it', async () => {
    invoiceApi.deleteAttachment.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({})
    const { result } = renderHook(() => useAttachmentManagement({ invoice, isEdit: true }))

    await act(async () => { await result.current.deleteAttachment(1) })
    expect(result.current.existingAttachments).toHaveLength(2)

    await act(async () => { await result.current.deleteAttachment(1) })
    expect(invoiceApi.deleteAttachment).toHaveBeenLastCalledWith(7, 1)
    expect(result.current.existingAttachments.map((a) => a.id)).toEqual([2])
  })
})
