import { Component, type ErrorInfo, type ReactNode } from 'react'
import { redact } from '../lib/redact'
import { logRenderError, newErrorId, stackOf } from '../lib/reportError'

interface Props {
  children: ReactNode
  /** Shown in the message so you can tell which part broke. */
  label: string
  /** Changing this clears the error, so moving to another page, run or tab tries again. */
  resetKey?: string
  /** Called once when this boundary catches an error, so the rest of the page need not wait for what broke. */
  onError?: (error: Error) => void
}

interface State {
  error: Error | null
  /** Shown on the screen and written in the log next to the details. */
  id: string
  /** Where in the tree it broke. Known once React has reported the error. */
  stack: string
  key?: string
}

/**
 * One broken part shows a small card with its own "Try again" and the rest keeps working. A boundary hides no fault:
 * it logs the error, with an id that is also on the card. In a development build the card shows the full message
 * and the component stack; in a production build only a short message and the id. Keys and contact details are taken
 * out of everything it shows or logs.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, id: '', stack: '', key: this.props.resetKey }

  static getDerivedStateFromError(error: unknown): Partial<State> {
    return { error: error instanceof Error ? error : new Error(String(error)), id: newErrorId(), stack: '' }
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    return props.resetKey !== state.key ? { error: null, stack: '', key: props.resetKey } : null
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    this.setState({ stack: stackOf(info.componentStack) })
    logRenderError(this.state.id, this.props.label, error, info.componentStack)
    this.props.onError?.(error)
  }

  render() {
    const { error, id, stack } = this.state
    if (!error) return this.props.children
    const { label } = this.props
    return (
      <div className="card boundary" role="alert">
        <h3>{label} could not be shown</h3>
        {import.meta.env.DEV ? (
          <>
            <p className="mut">{redact(error.message)}</p>
            <pre className="boundary-stack">{`Error id ${id}\nComponent stack:\n${stack}`.trim()}</pre>
          </>
        ) : (
          <p className="mut">
            Something went wrong in this part. The rest of the page still works. Error id: <code>{id}</code>
          </p>
        )}
        <button className="btn" type="button" onClick={() => this.setState({ error: null, stack: '' })}>
          Try again
        </button>
      </div>
    )
  }
}
