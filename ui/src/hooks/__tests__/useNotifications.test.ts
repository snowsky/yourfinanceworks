import { renderHook, act } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useNotifications } from '../useNotifications'

vi.mock('sonner', () => ({
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}))

describe('useNotifications', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('initializes with empty notifications', () => {
    const { result } = renderHook(() => useNotifications())
    expect(result.current.notifications).toEqual([])
  })

  it('adds the newest notification first, unread', () => {
    const { result } = renderHook(() => useNotifications())

    act(() => { result.current.addNotification('success', 'First', 'one') })
    act(() => { result.current.addNotification('error', 'Second', 'two', '/expenses') })

    expect(result.current.notifications).toMatchObject([
      { type: 'error', title: 'Second', message: 'two', actionUrl: '/expenses', read: false },
      { type: 'success', title: 'First', message: 'one', read: false },
    ])
  })

  it('marks only the chosen one as read, even when several arrive at once', () => {
    const { result } = renderHook(() => useNotifications())
    let first = ''
    act(() => {
      first = result.current.addNotification('error', 'First', 'one')
      result.current.addNotification('error', 'Second', 'two')
    })

    act(() => { result.current.markAsRead(first) })

    expect(result.current.notifications.map((n) => [n.title, n.read])).toEqual([['Second', false], ['First', true]])
  })

  it('keeps the latest 50', () => {
    const { result } = renderHook(() => useNotifications())

    act(() => { for (let i = 1; i <= 51; i++) result.current.addNotification('success', `n${i}`, '') })

    expect(result.current.notifications).toHaveLength(50)
    expect(result.current.notifications[0].title).toBe('n51')
  })

  it('clears all notifications', () => {
    const { result } = renderHook(() => useNotifications())
    act(() => { result.current.addNotification('success', 'Test', '') })

    act(() => { result.current.clearAll() })

    expect(result.current.notifications).toEqual([])
  })
})
