import { type ClassValue, clsx } from "clsx"
import { twMerge } from "tailwind-merge"
import { format, parseISO, isValid } from "date-fns";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatDateTime(dateString: string | Date | undefined): string {
  if (!dateString) return "N/A";

  let date: Date;
  if (typeof dateString === 'string') {
    // Handle date-only strings (YYYY-MM-DD) explicitly as UTC midnight to avoid TZ shifts
    const dateOnlyMatch = dateString.match(/^\d{4}-(\d{2})-(\d{2})$/);
    if (dateOnlyMatch) {
      const [y, m, d] = dateString.split('-').map((n) => parseInt(n, 10));
      date = new Date(Date.UTC(y, m - 1, d));
    } else {
      // If no explicit timezone in ISO string (no 'Z' and no +/- offset), treat it as UTC
      const hasExplicitTz = /[zZ]|[+\-]\d{2}:?\d{2}$/.test(dateString);
      const normalized = hasExplicitTz ? dateString : `${dateString}Z`;
      date = parseISO(normalized);
    }
  } else {
    date = dateString;
  }

  if (!isValid(date)) return "Invalid Date";

  // Format to UTC time string, e.g., Jul 11, 2025, 2:07 PM UTC
  const utcString = date.toLocaleString('en-US', { 
    timeZone: 'UTC',
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: true
  });
  
  return `${utcString} UTC`;
}

export function formatDate(dateString: string | Date | undefined): string {
  if (!dateString) return "N/A";

  let date: Date;
  if (typeof dateString === 'string') {
    // Handle date-only strings (YYYY-MM-DD) explicitly as UTC midnight to avoid TZ shifts
    const dateOnlyMatch = dateString.match(/^\d{4}-(\d{2})-(\d{2})$/);
    if (dateOnlyMatch) {
      const [y, m, d] = dateString.split('-').map((n) => parseInt(n, 10));
      date = new Date(Date.UTC(y, m - 1, d));
    } else {
      // If no explicit timezone in ISO string (no 'Z' and no +/- offset), treat it as UTC
      const hasExplicitTz = /[zZ]|[+\-]\d{2}:?\d{2}$/.test(dateString);
      const normalized = hasExplicitTz ? dateString : `${dateString}Z`;
      date = parseISO(normalized);
    }
  } else {
    date = dateString;
  }

  if (!isValid(date)) return "Invalid Date";

  // Format to UTC date string, e.g., Jul 11, 2025 UTC
  const utcString = date.toLocaleDateString('en-US', { 
    timeZone: 'UTC',
    year: 'numeric',
    month: 'short',
    day: '2-digit'
  });
  
  return `${utcString} UTC`;
}
/**
 * Parse a calendar date. `new Date('2026-12-01')` is UTC midnight, which shows
 * as Nov 30 west of UTC; a bare YYYY-MM-DD is read as local midnight instead.
 * So is midnight UTC, which is how the API sends some calendar dates.
 */
export function parseDateOnly(value: string | Date): Date {
  if (value instanceof Date) return value;
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T00:00:00(?:\.0+)?(?:Z|\+00:00)?)?$/.exec(value);
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date(value);
}

/** A date, today by default, in the user's time zone as YYYY-MM-DD (toISOString gives the UTC date). */
export function todayDateString(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
