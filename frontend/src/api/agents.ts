export const AGENTS = [
  'research',
  'ad',
  'outreach',
  'whatsapp',
  'calling',
  'qualifier',
  'handoff',
  'nurture',
  'closing',
  'analytics',
].map((id) => ({
  id,
  service: `${id}-agent`,
  name: `${id === 'whatsapp' ? 'WhatsApp' : id[0]!.toUpperCase() + id.slice(1)} Agent`,
}))
