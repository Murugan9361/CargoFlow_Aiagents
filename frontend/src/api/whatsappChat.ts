/** The chat box on the WhatsApp Agent page: read conversations and send messages. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { gateway } from './client'
import type { WhatsAppConversation } from './whatsapp'

export interface WhatsAppMessage {
  id: number
  direction: string
  sender: string
  text: string
}

export type WhatsAppChatDetail = WhatsAppConversation & { messages: WhatsAppMessage[] }

/** Either a lead writing in (mock mode), or a salesperson answering a conversation. */
export type Outgoing = { phone: string; text: string } | { conversationId: number; text: string }

const base = '/api/whatsapp'

export function useWhatsAppChat(selectedId: number | null) {
  const client = useQueryClient()
  const list = useQuery({
    queryKey: ['whatsapp-chat', 'list'],
    refetchInterval: 15_000,
    queryFn: () => gateway.pending<WhatsAppConversation[]>(`${base}/conversations?limit=50`),
  })
  const chat = useQuery({
    queryKey: ['whatsapp-chat', selectedId],
    enabled: selectedId !== null,
    refetchInterval: 5_000,
    queryFn: () => gateway.pending<WhatsAppChatDetail>(`${base}/conversations/${selectedId}`),
  })
  const send = useMutation({
    mutationFn: (m: Outgoing) =>
      'phone' in m
        ? gateway.send<WhatsAppChatDetail>('POST', `${base}/webhook/mock`, m)
        : gateway.send<WhatsAppChatDetail>('POST', `${base}/conversations/${m.conversationId}/reply`, {
            text: m.text,
          }),
    onSuccess: (conversation) => {
      client.setQueryData(['whatsapp-chat', conversation.id], conversation)
      void client.invalidateQueries({ queryKey: ['whatsapp-chat', 'list'] })
      void client.invalidateQueries({ queryKey: ['agent-dashboard', 'whatsapp'] })
      void client.invalidateQueries({ queryKey: ['whatsapp-stats'] })
    },
  })
  return { list, chat, send }
}
