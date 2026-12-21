/** Opens the chat in the owner's own WhatsApp with the text typed in. The owner presses send there. */
export function WhatsAppLink({ phone, text }: { phone: string; text: string }) {
  // A hidden number is an id, not a phone number: WhatsApp cannot open it.
  if (!/^\d{11,15}$/.test(phone)) return null
  return (
    <a
      className="ghost lp-wa"
      href={`https://wa.me/${phone}?text=${encodeURIComponent(text)}`}
      target="_blank"
      rel="noreferrer"
    >
      Open in WhatsApp
    </a>
  )
}
