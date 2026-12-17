/** Typed access to the design tokens for code that can't use CSS classes (Recharts). */
export const color = {
  bg: 'var(--color-bg)',
  card: 'var(--color-card)',
  ink: 'var(--color-ink)',
  mute: 'var(--color-mute)',
  line: 'var(--color-line)',
  teal: 'var(--color-teal)',
  tealBg: 'var(--color-teal-bg)',
  amber: 'var(--color-amber)',
  ok: 'var(--color-ok)',
  red: 'var(--color-red)',
} as const

/** Recharts takes numbers for these, so they can't come from CSS variables. */
export const chart = {
  fontSize: 12,
  labelAxisWidth: 96,
  valueAxisWidth: 40,
  barSize: 18,
  barRadius: 4,
  strokeWidth: 2.5,
  dotRadius: 3.5,
  areaOpacity: 0.12,
  margin: { top: 8, right: 28, bottom: 0, left: 0 },
} as const

/** dnd-kit activation thresholds. */
export const drag = {
  pointerDistance: 6,
  touchDelayMs: 200,
  touchTolerance: 8,
} as const
