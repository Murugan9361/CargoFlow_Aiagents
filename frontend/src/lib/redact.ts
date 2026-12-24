/**
 * Takes out of a piece of text what must never reach a log or the screen: an API key or token, a sign-in header,
 * a secret in a web address, an email address and a phone number. An error message is built from whatever the
 * code was holding when it failed, so it can carry any of them. Everything shown or logged about an error goes
 * through here first.
 */

const RULES: [RegExp, string | ((match: string) => string)][] = [
  // Sign-in headers and what follows them.
  [/\bBearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer [hidden]'],
  [/\bAuthorization\s*[:=]\s*\S+(?:\s+\S+)?/gi, 'Authorization: [hidden]'],
  // A secret in a web address or a form: ?key=…, &token=…, api_key=…
  [/((?:^|[?&;,(\s])(?:api[_-]?key|key|token|access[_-]?token|secret|password|passwd|pwd|auth)=)[^&\s"']+/gi, '$1[hidden]'],
  // The usual shapes of a key: sk-…, or-v1-…, a JWT, a long run of letters and digits.
  [/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*/g, '[hidden]'],
  [/\b(?:sk|or|pk|rk|xai|gsk)[-_][A-Za-z0-9_-]{12,}/gi, '[hidden]'],
  [/\b[A-Za-z0-9_-]{32,}\b/g, '[hidden]'],
  // Contact data.
  [/[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g, '[email]'],
  [/\+?\d[\d\s().-]{7,}\d/g, (m) => (m.replace(/\D/g, '').length >= 9 ? '[phone]' : m)],
]

export function redact(text: string | null | undefined): string {
  let out = text ?? ''
  for (const [pattern, to] of RULES) out = out.replace(pattern, to as string)
  return out
}
