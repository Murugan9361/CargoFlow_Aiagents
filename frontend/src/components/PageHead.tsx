import { useEffect } from 'react'

export function PageHead({ title, subtitle }: { title: string; subtitle: string }) {
  useEffect(() => {
    document.title = `${title} · Cargoflow`
  }, [title])
  return (
    <div className="pagehead">
      <h2>{title}</h2>
      <small>{subtitle}</small>
    </div>
  )
}
