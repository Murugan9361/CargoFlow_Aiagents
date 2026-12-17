export function Kpi({ label, value, note }: { label: string; value: string | number; note: string }) {
  return (
    <div className="card kpi">
      <small>{label}</small>
      <b>{value}</b>
      <em>{note}</em>
    </div>
  )
}
