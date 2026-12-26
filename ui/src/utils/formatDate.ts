import { parseDateOnly } from '@/lib/utils'

export const formatDate = (date: string | Date): string => {
  const d = parseDateOnly(date)
  return d.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}