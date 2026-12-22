"use client";

import { Bot, Check, Copy, RotateCcw, ThumbsDown, ThumbsUp, User } from "lucide-react";
import { useState } from "react";

import type { ChatMessage } from "@/features/chat/domain/types";
import { cn } from "@/shared/lib/utils";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { ModificationProposalCard } from "./ModificationProposalCard";

export function MessageBubble({
  message,
  chatId,
  canRegenerate = false,
  onRegenerate,
}: {
  message: ChatMessage;
  chatId: string | null;
  canRegenerate?: boolean;
  onRegenerate?: () => void;
}) {
  const isUser = message.role === "user";
  const [copied, setCopied] = useState(false);
  const [feedback, setFeedback] = useState<"up" | "down" | null>(null);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div className={cn("flex gap-3", isUser && "flex-row-reverse")}>
      <div
        className={cn(
          "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full shadow-2xs",
          isUser ? "bg-slate-200 text-slate-700" : "bg-emerald-100 text-emerald-700"
        )}
      >
        {isUser ? <User className="h-4 w-4" /> : <Bot className="h-4 w-4" />}
      </div>

      <div className="flex max-w-[88%] flex-col gap-1.5 sm:max-w-[78%]">
        <div
          className={cn(
            "rounded-2xl px-4 py-3 text-sm leading-relaxed",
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

        {!isUser && (
          <div className="flex items-center gap-2 px-1 text-[11px] text-slate-400">
            <button
              type="button"
              onClick={handleCopy}
              aria-label="Copy response"
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-slate-100 hover:text-slate-700"
            >
              {copied ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
              <span>{copied ? "Copied" : "Copy"}</span>
            </button>

            {canRegenerate && onRegenerate && (
              <button
                type="button"
                onClick={onRegenerate}
                aria-label="Regenerate response"
                className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-slate-100 hover:text-slate-700"
              >
                <RotateCcw className="h-3 w-3" />
                <span>Regenerate</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => setFeedback((prev) => (prev === "up" ? null : "up"))}
              aria-label="Helpful response"
              className={cn(
                "rounded-md p-1 hover:bg-slate-100",
                feedback === "up" ? "text-emerald-600" : "text-slate-400 hover:text-slate-700"
              )}
            >
              <ThumbsUp className="h-3 w-3" />
            </button>
            <button
              type="button"
              onClick={() => setFeedback((prev) => (prev === "down" ? null : "down"))}
              aria-label="Unhelpful response"
              className={cn(
                "rounded-md p-1 hover:bg-slate-100",
                feedback === "down" ? "text-rose-500" : "text-slate-400 hover:text-slate-700"
              )}
            >
              <ThumbsDown className="h-3 w-3" />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
