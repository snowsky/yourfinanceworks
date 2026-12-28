import { describe, expect, it } from 'vitest';
import { parseDateOnly, todayDateString } from '../utils';
import { isInvalidExpenseAmount } from '../../constants/expenses';

describe('parseDateOnly', () => {
  it('reads YYYY-MM-DD as that calendar day in local time', () => {
    const d = parseDateOnly('2026-12-01');
    expect([d.getFullYear(), d.getMonth(), d.getDate()]).toEqual([2026, 11, 1]);
  });

  it.each(['2026-12-28T00:00:00Z', '2026-12-28T00:00:00+00:00', '2026-12-28T00:00:00'])('reads %s, how the API sends a calendar date, as that day', (value) => {
    const d = parseDateOnly(value);
    expect([d.getFullYear(), d.getMonth(), d.getDate()]).toEqual([2026, 11, 28]);
  });

  it('leaves full timestamps to Date', () => {
    expect(parseDateOnly('2026-12-01T10:00:00Z').toISOString()).toBe('2026-12-01T10:00:00.000Z');
  });
});

describe('todayDateString', () => {
  it('uses the local calendar day, not the UTC one', () => {
    // 11:30pm local on Dec 1 is still Dec 1 here, whatever the UTC date is.
    expect(todayDateString(new Date(2026, 11, 1, 23, 30))).toBe('2026-12-01');
    expect(todayDateString(new Date(2026, 0, 5, 0, 5))).toBe('2026-01-05');
  });
});

describe('isInvalidExpenseAmount', () => {
  it('flags negative and non-numeric amounts only', () => {
    expect(isInvalidExpenseAmount(-1)).toBe(true);
    expect(isInvalidExpenseAmount(Number.NaN)).toBe(true);
    expect(isInvalidExpenseAmount('abc')).toBe(true);
    expect(isInvalidExpenseAmount(0)).toBe(false);
    expect(isInvalidExpenseAmount(12.5)).toBe(false);
    expect(isInvalidExpenseAmount(undefined)).toBe(false);
    expect(isInvalidExpenseAmount('')).toBe(false);
  });
});
