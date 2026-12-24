/**
 * Finished ad pictures (text included), looked up by file name:
 * `<category-id>-<language>.jpg`, or `<category-id>--<product-slug>-<language>.jpg` for one product.
 */
const files = import.meta.glob<string>('./ads/*.jpg', { eager: true, query: '?url', import: 'default' })

/** The first ads were named by hand. */
const names: Record<string, string> = {
  'import-electronics': 'electronics-ad',
  'import-electronics--mobile-phone-parts': 'mobile-phone-parts',
  'import-electronics--laptops': 'laptops',
  'import-electronics--led-panels': 'led-panels',
  'import-electronics--semiconductors': 'semiconductors',
  'export-marine': 'marine-products',
  'export-marine--frozen-shrimp': 'frozen-shrimp',
}

declare const __USE_LIBRARY_PICTURES__: boolean

/** The 450 ready-made pictures are off unless USE_LIBRARY_PICTURES=true (infra/.env). */
const enabled = typeof __USE_LIBRARY_PICTURES__ !== 'undefined' && __USE_LIBRARY_PICTURES__

export function finishedAd(
  categoryId: string,
  product: string | null,
  language: 'english' | 'tamil' | 'hindi',
  on = enabled,
) {
  if (!on) return undefined
  const key = product ? `${categoryId}--${product.toLowerCase().replace(/[^a-z0-9]+/g, '-')}` : categoryId
  return files[`./ads/${names[key] ?? key}-${language}.jpg`]
}
