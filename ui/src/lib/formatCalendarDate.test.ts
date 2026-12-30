import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatCalendarDate } from './utils'

describe('formatCalendarDate', () => {
  afterEach(() => vi.unstubAllEnvs())

  it.each(['Europe/Berlin', 'UTC', 'America/New_York', 'Asia/Tokyo'])('keeps the entered day in a %s browser', (tz) => {
    vi.stubEnv('TZ', tz)
    for (const company of ['UTC', 'America/New_York', 'Asia/Tokyo']) {
      expect(formatCalendarDate('2027-01-30T00:00:00', 'en', company)).toBe('Jan 30, 2027')
      expect(formatCalendarDate('2027-01-30T00:00:00+00:00', 'en', company)).toBe('Jan 30, 2027')
      expect(formatCalendarDate('2027-01-30', 'en', company)).toBe('Jan 30, 2027')
    }
  })

  it('shows a real timestamp as its day in the company time zone', () => {
    expect(formatCalendarDate('2026-12-31T02:30:00+00:00', 'en', 'America/New_York')).toBe('Dec 30, 2026')
  })

  it('formats for the language and handles missing values', () => {
    expect(formatCalendarDate('2027-01-30', 'de')).toBe('30. Jan. 2027')
    expect(formatCalendarDate(undefined)).toBe('—')
    expect(formatCalendarDate('not a date')).toBe('—')
  })
})
