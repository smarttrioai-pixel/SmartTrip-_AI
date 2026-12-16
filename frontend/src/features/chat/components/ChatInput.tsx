"use client";

import React, { useState, type KeyboardEvent } from "react";
import { Loader2, Send, Sparkles } from "lucide-react";

import type { ChatMode } from "@/features/chat/domain/types";

interface ChatInputProps {
  mode: ChatMode;
  hasActiveTrip: boolean;
  onSend: (message: string) => void;
  isSending: boolean;
}

const QUICK_PROMPTS: Record<ChatMode, string[]> = {
  general: [
    "Plan a new trip",
    "Best destinations this season",
    "Budget travel tips",
    "Visa requirements",
  ],
  trip_assistant: [
    "Show complete itinerary",
    "Reduce my trip budget",
    "Find nearby restaurants",
    "Check opening hours",
    "Make Day 2 more relaxed",
  ],
  trip_modification: [
    "Add a new attraction",
    "Replace a restaurant",
    "Remove an activity",
    "Reorganize my itinerary",
  ],
};

export function ChatInput({
  mode,
  hasActiveTrip,
  onSend,
  isSending,
}: ChatInputProps) {
  const [value, setValue] = useState("");
  const prompts = QUICK_PROMPTS[mode];

  function submit() {
    const trimmed = value.trim();
    if (!trimmed || isSending) return;
    onSend(trimmed);
    setValue("");
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  const placeholder =
    mode === "trip_modification"
      ? hasActiveTrip
        ? "Describe a change to propose (e.g., Add Kailasagiri to Day 1 or Replace Day 1 lunch)..."
        : "Select a saved trip above to propose itinerary changes..."
      : mode === "trip_assistant"
      ? hasActiveTrip
        ? "Ask about your itinerary, opening hours, restaurants, or budget..."
        : "Select a saved trip above to ask questions about it..."
      : "Ask about destinations, itineraries, packing, visas, local customs...";

  return (
    <div className="shrink-0 border-t border-slate-200 bg-white px-3 py-3 sm:px-6">
      {/* Quick Prompts */}
      <div className="mb-2.5 flex items-center gap-1.5 overflow-x-auto pb-1">
        <Sparkles className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
        {prompts.map((prompt) => (
          <button
            key={prompt}
            type="button"
            disabled={isSending}
            onClick={() => onSend(prompt)}
            className="shrink-0 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800 disabled:opacity-50"
          >
            {prompt}
          </button>
        ))}
      </div>

      {/* Composer Box */}
      <div className="flex items-end gap-2 rounded-2xl border border-slate-200 bg-slate-50/70 p-2 transition focus-within:border-emerald-500 focus-within:bg-white focus-within:ring-2 focus-within:ring-emerald-500/15">
        <textarea
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={isSending}
          placeholder={placeholder}
          rows={1}
          className="max-h-32 min-h-[38px] flex-1 resize-none bg-transparent px-2.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:opacity-60"
        />
        <button
          type="button"
          onClick={submit}
          disabled={isSending || !value.trim()}
          aria-label="Send message"
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-xs transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isSending ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Send className="h-4 w-4" />
          )}
        </button>
      </div>
    </div>
  );
}
