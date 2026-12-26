import { renderHook, act } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import { useClientManagement } from '../useClientManagement'

const createClient = vi.hoisted(() => vi.fn())
const navigate = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', () => ({ clientApi: { createClient }, getErrorMessage: (e: Error) => e.message }))
vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }))
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }))

const existing = { id: 1, name: 'Client A' } as any
const setClients = vi.fn()
const setup = () => renderHook(() =>
  useClientManagement({ clients: [existing], setClients, tenantInfo: { default_currency: 'EUR' } })).result
const signIn = (user: string | null) => vi.mocked(localStorage.getItem).mockReturnValue(user)

describe('useClientManagement', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    signIn('{"id":1}')
  })

  it('creates a client in the organization currency and adds it to the list', async () => {
    const created = { id: 2, name: 'New Client' }
    createClient.mockResolvedValue(created)
    const result = setup()
    act(() => {
      result.current.setShowNewClientDialog(true)
      result.current.setNewClientForm({ ...result.current.newClientForm, name: 'New Client' })
    })

    await act(async () => { expect(await result.current.handleCreateClient()).toEqual(created) })

    expect(createClient).toHaveBeenCalledWith(expect.objectContaining({ name: 'New Client', preferred_currency: 'EUR' }))
    expect(setClients).toHaveBeenCalledWith([existing, created])
    expect(result.current.showNewClientDialog).toBe(false)
    expect(result.current.newClientForm.name).toBe('')
  })

  it('keeps the dialog open and says why when the server refuses', async () => {
    createClient.mockRejectedValue(new Error('Name already used'))
    const result = setup()
    act(() => result.current.setShowNewClientDialog(true))

    await act(async () => { await expect(result.current.handleCreateClient()).rejects.toThrow('Name already used') })

    expect(toast.error).toHaveBeenCalledWith('Name already used')
    expect(setClients).not.toHaveBeenCalled()
    expect(result.current.showNewClientDialog).toBe(true)
  })

  it('sends someone whose session ended to sign in', async () => {
    createClient.mockRejectedValue(new Error('Authentication failed'))
    const result = setup()

    await act(async () => { await expect(result.current.handleCreateClient()).rejects.toThrow() })

    expect(navigate).toHaveBeenCalledWith('/login')
  })

  it('does not call the server when signed out', async () => {
    signIn(null)
    const result = setup()

    await act(async () => { await result.current.handleCreateClient() })

    expect(createClient).not.toHaveBeenCalled()
  })

  it('finds the chosen client', () => {
    const chosen = vi.fn()
    const result = setup()

    act(() => { result.current.handleClientChange('1', chosen) })

    expect(chosen).toHaveBeenCalledWith(existing)
  })
})
