const VIEWS = [
  ['chat', 'Chat', 'M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5z'],
  ['dashboard', 'Dashboard', 'M4 4h7v7H4zM13 4h7v4h-7zM13 11h7v9h-7zM4 14h7v6H4z'],
  ['history', 'Search History', 'M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2'],
] as const

export type View = (typeof VIEWS)[number][0]

export function ViewTabs({ view, onSelect }: { view: View; onSelect: (view: View) => void }) {
  return (
    <nav className="viewtabs" aria-label="Research Agent views">
      {VIEWS.map(([key, name, icon]) => (
        <button
          key={key}
          type="button"
          className={view === key ? 'on' : undefined}
          aria-current={view === key ? 'page' : undefined}
          onClick={() => onSelect(key)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d={icon} />
          </svg>
          {name}
        </button>
      ))}
    </nav>
  )
}
