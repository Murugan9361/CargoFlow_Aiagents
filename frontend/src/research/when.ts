import { formatIST, istDate } from '../lib/time'

/** "22 Dec 2026": the day a page was read, on the owner's clock. Empty when there is no usable time. */
export function dayOf(iso: string | null | undefined): string {
  if (!iso) return ''
  const at = new Date(iso)
  return Number.isNaN(at.getTime()) ? '' : istDate(at)
}

/** "22 Dec 2026, 4:52 pm IST", whatever the browser's own time zone is. */
export const stampOf = (iso: string) => formatIST(iso)

/** "4:52 pm IST": the time alone. */
export const timeOf = (iso: string) => /\d{1,2}:\d{2}.*$/.exec(formatIST(iso))?.[0] ?? formatIST(iso)
