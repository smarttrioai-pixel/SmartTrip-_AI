"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { ApiError } from "@/core/api/apiClient";
import { chatApi } from "@/features/chat/data/chatApi";
import type {
  ChatMode,
  ChatSummary,
  ConfirmModificationPayload,
  ConfirmModificationResult,
  ModificationProposal,
  UpdateChatPayload,
} from "@/features/chat/domain/types";

export function useChatList(includeArchived = true) {
  return useQuery({
    queryKey: ["chats", { includeArchived }],
    queryFn: () => chatApi.listChats(includeArchived),
    staleTime: 60 * 1000,
  });
}

export function useChatHistory(chatId: string | null) {
  return useQuery({
    queryKey: ["chats", chatId, "messages"],
    queryFn: () => chatApi.getHistory(chatId as string),
    enabled: Boolean(chatId),
  });
}

export function useSendMessage() {
  const queryClient = useQueryClient();

  return useMutation<
    { chatId: string; reply: string; action?: ModificationProposal | null },
    ApiError,
    { message: string; chatId: string | null; tripId?: string | null; mode?: ChatMode }
  >({
    mutationFn: ({ message, chatId, tripId, mode = "general" }) =>
      chatApi.sendMessage(message, chatId ?? undefined, tripId ?? undefined, mode),
    onSuccess: (res, variables) => {
      queryClient.invalidateQueries({ queryKey: ["chats"] });
      const targetId = variables.chatId || res.chatId;
      if (targetId) {
        queryClient.invalidateQueries({ queryKey: ["chats", targetId, "messages"] });
      }
    },
  });
}

export function useUpdateChat() {
  const queryClient = useQueryClient();

  return useMutation<
    ChatSummary,
    ApiError,
    { chatId: string; payload: UpdateChatPayload }
  >({
    mutationFn: ({ chatId, payload }) => chatApi.updateChat(chatId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["chats"] });
    },
  });
}

export function useDeleteChat() {
  const queryClient = useQueryClient();

  return useMutation<void, ApiError, string>({
    mutationFn: (chatId) => chatApi.deleteChat(chatId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["chats"] });
    },
  });
}

export function useConfirmModification() {
  const queryClient = useQueryClient();

  return useMutation<ConfirmModificationResult, ApiError, ConfirmModificationPayload>({
    mutationFn: (payload) => chatApi.confirmModification(payload),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ["trips"] });
      if (vars.chat_id) {
        queryClient.invalidateQueries({ queryKey: ["chats", vars.chat_id, "messages"] });
      }
    },
  });
}
