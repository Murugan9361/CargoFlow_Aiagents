/** Reads complete server-sent events from the text received so far. What is left over waits for more. */
export function parseEvents<T>(buffer: string): { events: { event: string; data: T }[]; rest: string } {
  const events: { event: string; data: T }[] = []
  const blocks = buffer.split('\n\n')
  const rest = blocks.pop() ?? ''
  for (const block of blocks) {
    let event = 'message'
    let data = ''
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) event = line.slice(6).trim()
      else if (line.startsWith('data:')) data += line.slice(5).trim()
    }
    try {
      events.push({ event, data: (data ? JSON.parse(data) : {}) as T })
    } catch {
      // A broken event is skipped; the next one still arrives.
    }
  }
  return { events, rest }
}
