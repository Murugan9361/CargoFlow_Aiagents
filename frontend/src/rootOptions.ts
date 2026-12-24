import type { RootOptions } from 'react-dom/client'
import { logRenderError, newErrorId } from './lib/reportError'

/**
 * How React reports errors, for the app and for the tests that render it.
 *
 * An error that a boundary catches is logged by that boundary, with the id on its card, so React's own copy of it
 * (which carries the raw message) is not written again. An error that no boundary catches is written here. Both
 * go through `redact`: no key and no contact detail reaches the log.
 */
export const rootOptions: RootOptions = {
  onCaughtError: () => {},
  onUncaughtError: (error, info) => logRenderError(newErrorId(), 'The app', error, info.componentStack),
}
