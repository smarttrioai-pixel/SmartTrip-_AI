import { apiClient } from "@/core/api/apiClient";
import type {
  ChatMessage,
  ChatMode,
  ChatSummary,
  ConfirmModificationPayload,
  ConfirmModificationResult,
  ModificationProposal,
  UpdateChatPayload,
} from "@/features/chat/domain/types";

interface SendMessageResponseDto {
  chat_id: string;
  reply: string;
  action?: ModificationProposal | null;
}

export const chatApi = {
  async sendMessage(
    message: string,
    chatId?: string,
    tripId?: string,
    mode: ChatMode = "general"
  ): Promise<{ chatId: string; reply: string; action?: ModificationProposal | null }> {
    const { data } = await apiClient.post<SendMessageResponseDto>("/chat/messages", {
      message,
      chat_id: chatId ?? null,
      trip_id: tripId ?? null,
      mode,
    });
    return {
      chatId: data.chat_id,
      reply: data.reply,
      action: data.action ?? null,
    };
  },

  async getHistory(chatId: string): Promise<ChatMessage[]> {
    const { data } = await apiClient.get<ChatMessage[]>(`/chat/${chatId}/messages`);
    return data;
  },

  async listChats(includeArchived: boolean = true): Promise<ChatSummary[]> {
    const { data } = await apiClient.get<ChatSummary[]>("/chat", {
      params: { include_archived: includeArchived },
    });
    return data;
  },

  async updateChat(chatId: string, payload: UpdateChatPayload): Promise<ChatSummary> {
    const { data } = await apiClient.patch<ChatSummary>(`/chat/${chatId}`, payload);
    return data;
  },

  async deleteChat(chatId: string): Promise<void> {
    await apiClient.delete(`/chat/${chatId}`);
  },

  async confirmModification(
    payload: ConfirmModificationPayload
  ): Promise<ConfirmModificationResult> {
    const { data } = await apiClient.post<ConfirmModificationResult>(
      "/chat/modifications/confirm",
      payload
    );
    return data;
  },
};
