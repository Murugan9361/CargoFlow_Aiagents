import { useState } from 'react'
import { downloadContactsCsv, type ContactsTable as Table } from '../api/research'
import { safeLink } from '../components/Verification'

/** One value and a link to the page it was read from. Nothing is typed, completed or reformatted here. */
function Value({ value, source }: { value: string | null; source: string | null }) {
  if (!value) return <span className="mut">none</span>
  const href = safeLink(source)
  return (
    <>
      <span>{value}</span>{' '}
      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer">
          [Source]
        </a>
      ) : (
        <small className="mut">[no link]</small>
      )}
    </>
  )
}

/**
 * The contacts of the Verified rows, as stored: the email and the phone with a link to the page each was read from.
 * Written by the server from the database, so it is the same with the model off. The CSV with the evidence is for the
 * signed-in admin; each download is written to the audit log.
 */
export function ContactsTable({ table }: { table: Table }) {
  const [state, setState] = useState<'idle' | 'busy' | 'failed'>('idle')
  const [error, setError] = useState('')
  const download = () => {
    setState('busy')
    downloadContactsCsv(table.csv).then(
      () => setState('idle'),
      (e: unknown) => {
        setError(e instanceof Error ? e.message : 'The download failed.')
        setState('failed')
      },
    )
  }
  return (
    <div className="contactstable" role="group" aria-label="Contacts found">
      <div className="contactscroll">
        <table className="tb fit">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Organisation</th>
              <th scope="col">Email</th>
              <th scope="col">Phone</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {table.rows.map((row) => (
              <tr key={row.number}>
                <td>{row.number}</td>
                <td>{row.name}</td>
                <td>
                  <Value value={row.email} source={row.email_source} />
                </td>
                <td>
                  <Value value={row.phone} source={row.phone_source} />
                </td>
                <td>{row.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button type="button" className="chip" disabled={state === 'busy'} onClick={download}>
        {state === 'busy' ? 'Preparing...' : table.csv_label}
      </button>
      {state === 'failed' && (
        <p className="small tone-text-bad" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
