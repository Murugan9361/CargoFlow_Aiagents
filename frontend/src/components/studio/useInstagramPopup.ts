import { useEffect, useRef, useState } from 'react'
import {
  redirect,
  useInstagramLogin,
  useInstagramRefresh,
  useInstagramStatus,
  type InstagramAccount,
} from '../../api/connect'

const POPUP = 'popup=yes,width=620,height=760'
const WAIT_MS = 10 * 60 * 1000 // how long a login may take, the same as the server allows

/** The address (scheme, host, port) of a web address, or null if it is not one. */
function originOf(address: string): string | null {
  try {
    return new URL(address).origin
  } catch {
    return null
  }
}

/**
 * The Instagram login in a popup window, for the Connect page and for the chat.
 * The admin types their own details into Meta's page: this app never sees them, only the result.
 */
export function useInstagramPopup({
  enabled = true,
  onConnected,
  onFailed,
}: {
  /** False in the demo login, where nothing can be connected. */
  enabled?: boolean
  /** Called once when a login started here has worked. */
  onConnected?: (account: InstagramAccount) => void
  /** Called with a message the admin can read when a login started here did not work. */
  onFailed?: (message: string) => void
} = {}) {
  const [waiting, setWaiting] = useState(false) // the Meta login is open in a popup window
  const [error, setError] = useState<string | null>(null)
  const popup = useRef<Window | null>(null)
  /** The saved login as it was when this one began, so that a login of the same account still shows as new. */
  const before = useRef<string | null>(null)
  const status = useInstagramStatus(enabled, waiting)
  const login = useInstagramLogin()
  const refresh = useInstagramRefresh()
  const callbacks = useRef({ onConnected, onFailed })
  callbacks.current = { onConnected, onFailed }
  const { refetch } = status
  const account = status.data?.connected ? status.data.account : null
  const origin = status.data ? originOf(status.data.redirect_uri) : null

  const stop = () => {
    setWaiting(false)
    try {
      popup.current?.close()
    } catch {
      // a window that is already gone cannot be closed again
    }
    popup.current = null
  }

  const fail = (message: string) => {
    stop()
    setError(message)
    callbacks.current.onFailed?.(message)
  }

  // Logged in: stop waiting, close the popup (it closes itself, too, when it can) and say so once.
  useEffect(() => {
    if (!waiting || !account || account.connected_at === before.current) return
    stop()
    void refresh()
    callbacks.current.onConnected?.(account)
  }, [waiting, account])

  // The popup reports how the login went. Only a message from the address Meta sends the admin back to counts.
  useEffect(() => {
    if (!waiting || !origin) return
    const onMessage = (event: MessageEvent) => {
      const message = event.data as { type?: string; ok?: boolean; message?: string } | null
      if (event.origin !== origin || message?.type !== 'cargoflow:instagram-login') return
      if (message.ok) void refetch()
      else fail(message.message ?? 'The Instagram login failed')
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [waiting, origin, refetch])

  useEffect(() => {
    if (!waiting) return
    const timer = setTimeout(stop, WAIT_MS)
    return () => clearTimeout(timer)
  }, [waiting])

  function logIn() {
    setError(null)
    before.current = status.data?.account?.connected_at ?? null
    // The window opens now, while the click still counts for the browser, and is pointed at Meta once we have the address.
    const win = window.open('about:blank', 'instagram-login', POPUP)
    login.mutate(win !== null, {
      onSuccess: ({ url }) => {
        if (win === null) return redirect.to(url) // popups are blocked: the login takes over the page instead
        popup.current = win
        win.location.href = url
        setWaiting(true)
      },
      onError: (failure) => {
        win?.close()
        fail(failure.message)
      },
    })
  }

  return {
    status,
    /** The login is open in a popup and the app is waiting for it. */
    waiting,
    /** The address is being asked for. */
    starting: login.isPending,
    error,
    clearError: () => setError(null),
    logIn,
    cancel: stop,
  }
}
