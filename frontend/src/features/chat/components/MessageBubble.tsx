"use client";

import { Bot, User } from "lucide-react";

import type { ChatMessage } from "@/features/chat/domain/types";
import { cn } from "@/shared/lib/utils";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { ModificationProposalCard } from "./ModificationProposalCard";

export function MessageBubble({
  message,
  chatId,
}: {
  message: ChatMessage;
  chatId: string | null;
}) {
  const isUser = message.role === "user";

  return (
    <div className={cn("flex gap-3", isUser && "flex-row-reverse")}>
      <div
        className={cn(
          "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full shadow-2xs",
          isUser
            ? "bg-slate-200 text-slate-700"
            : "bg-emerald-100 text-emerald-700"
        )}
      >
        {isUser ? <User className="h-4 w-4" /> : <Bot className="h-4 w-4" />}
      </div>

      <div
        className={cn(
          "max-w-[88%] rounded-2xl px-4 py-3 text-sm leading-relaxed sm:max-w-[78%]",
          isUser
            ? "bg-emerald-600 text-white shadow-xs"
            : "border border-slate-200/80 bg-white text-slate-900 shadow-xs"
        )}
      >
        {isUser ? (
          <p className="whitespace-pre-wrap">{message.content}</p>
        ) : (
          <>
            <MarkdownRenderer content={message.content} />
            {message.action && message.action.requires_confirmation && (
              <ModificationProposalCard proposal={message.action} chatId={chatId} />
            )}
          </>
        )}
      </div>
    </div>
  );
}
