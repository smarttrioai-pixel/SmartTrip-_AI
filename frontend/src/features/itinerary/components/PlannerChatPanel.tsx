"use client";

import { useEffect, useRef, useState } from "react";
import {
  Send,
  Sparkles,
  SlidersHorizontal,
  RotateCcw,
  Plus,
  Loader2,
  Bot,
  User as UserIcon,
  ChevronDown,
  ChevronUp,
} from "lucide-react";

import type { GenerateItineraryPayload, Trip } from "@/features/itinerary/domain/types";
import { TRAVEL_STYLES, CURRENCIES, COMMON_INTERESTS } from "@/features/profile/domain/types";
import { ScifGenerationProgress } from "@/features/itinerary/components/ScifGenerationProgress";
import { buildDefaultDates } from "@/features/itinerary/lib/parseTripPrompt";
import { Button } from "@/shared/components/ui/button";

export interface PlannerConversationItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  followUpSuggestions?: string[];
}

export interface PlannerChatPanelProps {
  activeTrip: Trip | null;
  messages: PlannerConversationItem[];
  isGenerating: boolean;
  generationComplete: boolean;
  generationError: string | null;
  isChatBusy: boolean;
  draftConfig: GenerateItineraryPayload & { numTravelers: number; accommodationPreference: string };
  onUpdateDraftConfig: (
    next: GenerateItineraryPayload & { numTravelers: number; accommodationPreference: string }
  ) => void;
  onSendMessage: (message: string) => void;
  onGenerateFromConfig: (config: GenerateItineraryPayload) => void;
  onRegenerate: () => void;
  onNewTrip: () => void;
}

const STARTER_PROMPTS = [
  "Plan a 3-day budget-friendly trip to Vizag at a relaxed pace.",
  "Plan a 3-day heritage and food trip to Hyderabad.",
  "Plan a 2-day spiritual and nature trip to Tirupati.",
];

const FOLLOWUP_MODIFICATION_PROMPTS = [
  "Add Kailasagiri to Day 1",
  "Make Day 2 more relaxed",
  "Replace dinner with a local restaurant",
  "Include more historical places",
];

export function PlannerChatPanel({
  activeTrip,
  messages,
  isGenerating,
  generationComplete,
  generationError,
  isChatBusy,
  draftConfig,
  onUpdateDraftConfig,
  onSendMessage,
  onGenerateFromConfig,
  onRegenerate,
  onNewTrip,
}: PlannerChatPanelProps) {
  const [input, setInput] = useState("");
  const [showConfig, setShowConfig] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, isGenerating, isChatBusy]);

  const busy = isGenerating || isChatBusy;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || busy) return;
    setInput("");
    onSendMessage(trimmed);
  };

  const handleApplyConfig = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draftConfig.destination.trim() || busy) return;
    setShowConfig(false);
    onGenerateFromConfig(draftConfig);
  };

  const toggleInterest = (interest: string) => {
    const exists = draftConfig.interests.includes(interest);
    const next = exists
      ? draftConfig.interests.filter((x) => x !== interest)
      : [...draftConfig.interests, interest];
    onUpdateDraftConfig({ ...draftConfig, interests: next });
  };

  const durationDays = (() => {
    const s = new Date(draftConfig.startDate);
    const e = new Date(draftConfig.endDate);
    const diff = Math.round((e.getTime() - s.getTime()) / (1000 * 60 * 60 * 24)) + 1;
    return Number.isFinite(diff) && diff > 0 ? diff : 3;
  })();

  return (
    <section
      aria-label="AI Travel Chat"
      className="flex h-full flex-col border-r border-ink-100 bg-white dark:border-ink-700 dark:bg-ink-900"
    >
      {/* Top workspace bar */}
      <div className="flex items-center justify-between gap-2 border-b border-ink-100 px-4 py-3 dark:border-ink-700">
        <div className="flex items-center gap-2 min-w-0">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-brand-50 text-brand-600 dark:bg-brand-900/30 dark:text-brand-400">
            <Sparkles className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <h1 className="truncate font-display text-sm font-semibold text-ink-900 dark:text-white">
              AI Travel Assistant
            </h1>
            <p className="truncate text-[11px] text-ink-400">
              {activeTrip
                ? `${activeTrip.destination} · ${activeTrip.days.length}d`
                : "Conversational SCIF & ReMAP planner"}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => setShowConfig((v) => !v)}
            className="inline-flex items-center gap-1 rounded-lg border border-ink-100 bg-ink-50 px-2.5 py-1.5 text-xs font-medium text-ink-700 hover:bg-ink-100 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-200 dark:hover:bg-ink-700"
            title="Configure trip preferences"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Trip setup</span>
            {showConfig ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </button>

          {activeTrip && (
            <>
              <button
                type="button"
                onClick={onRegenerate}
                disabled={busy}
                title="Regenerate itinerary with current preferences"
                className="rounded-lg border border-ink-100 p-1.5 text-ink-500 hover:bg-ink-50 hover:text-ink-900 disabled:opacity-40 dark:border-ink-700 dark:hover:bg-ink-800 dark:hover:text-white"
                aria-label="Regenerate itinerary"
              >
                <RotateCcw className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={onNewTrip}
                disabled={busy}
                title="Start a new trip conversation"
                className="rounded-lg border border-ink-100 p-1.5 text-ink-500 hover:bg-ink-50 hover:text-ink-900 disabled:opacity-40 dark:border-ink-700 dark:hover:bg-ink-800 dark:hover:text-white"
                aria-label="New trip"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </>
          )}
        </div>
      </div>

      {/* Compact Trip Parameters Drawer (replaces giant static form) */}
      {showConfig && (
        <form
          onSubmit={handleApplyConfig}
          className="border-b border-ink-100 bg-ink-50/70 p-3.5 text-xs dark:border-ink-700 dark:bg-ink-800/50 space-y-2.5 max-h-[55%] overflow-y-auto"
        >
          <div className="flex items-center justify-between">
            <span className="font-semibold text-ink-900 dark:text-white">
              Trip Parameters ({durationDays} day{durationDays !== 1 ? "s" : ""})
            </span>
            <button
              type="button"
              onClick={() => {
                const defs = buildDefaultDates(3);
                onUpdateDraftConfig({ ...draftConfig, ...defs });
              }}
              className="text-[11px] text-brand-600 hover:underline"
            >
              Reset 3d dates
            </button>
          </div>

          <input
            type="text"
            value={draftConfig.destination}
            onChange={(e) =>
              onUpdateDraftConfig({ ...draftConfig, destination: e.target.value })
            }
            placeholder="Destination (e.g. Visakhapatnam, Kyoto)"
            className="w-full rounded-lg border border-ink-100 bg-white px-2.5 py-1.5 text-xs text-ink-900 focus:border-brand-500 focus:outline-none dark:border-ink-700 dark:bg-ink-900 dark:text-white"
            required
          />

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Start date</label>
              <input
                type="date"
                value={draftConfig.startDate}
                onChange={(e) => {
                  const nextStart = e.target.value;
                  onUpdateDraftConfig({
                    ...draftConfig,
                    startDate: nextStart,
                    endDate:
                      draftConfig.endDate && draftConfig.endDate < nextStart
                        ? nextStart
                        : draftConfig.endDate,
                  });
                }}
                className="w-full rounded-lg border border-ink-100 bg-white px-2 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              />
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">End date</label>
              <input
                type="date"
                min={draftConfig.startDate}
                value={draftConfig.endDate}
                onChange={(e) =>
                  onUpdateDraftConfig({ ...draftConfig, endDate: e.target.value })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-2 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              />
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Budget</label>
              <input
                type="number"
                min={100}
                value={draftConfig.budget}
                onChange={(e) =>
                  onUpdateDraftConfig({
                    ...draftConfig,
                    budget: Number(e.target.value) || 0,
                  })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-2 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              />
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Currency</label>
              <select
                value={draftConfig.currency}
                onChange={(e) =>
                  onUpdateDraftConfig({ ...draftConfig, currency: e.target.value })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-1.5 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              >
                {CURRENCIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Travelers</label>
              <input
                type="number"
                min={1}
                max={20}
                value={draftConfig.numTravelers}
                onChange={(e) =>
                  onUpdateDraftConfig({
                    ...draftConfig,
                    numTravelers: Math.max(1, Number(e.target.value) || 1),
                  })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-2 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              />
            </div>
          </div>

          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Style</label>
              <select
                value={draftConfig.travelStyle}
                onChange={(e) =>
                  onUpdateDraftConfig({ ...draftConfig, travelStyle: e.target.value })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-1.5 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              >
                {TRAVEL_STYLES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Transport</label>
              <select
                value={draftConfig.transport}
                onChange={(e) =>
                  onUpdateDraftConfig({ ...draftConfig, transport: e.target.value })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-1.5 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              >
                <option value="any">Any</option>
                <option value="flight">Flight</option>
                <option value="train">Train</option>
                <option value="car">Car</option>
                <option value="bus">Bus</option>
              </select>
            </div>
            <div>
              <label className="mb-0.5 block text-[10px] text-ink-400">Stay</label>
              <select
                value={draftConfig.accommodationPreference}
                onChange={(e) =>
                  onUpdateDraftConfig({
                    ...draftConfig,
                    accommodationPreference: e.target.value,
                  })
                }
                className="w-full rounded-lg border border-ink-100 bg-white px-1.5 py-1 text-xs dark:border-ink-700 dark:bg-ink-900 dark:text-white"
              >
                <option value="hotel">Hotel</option>
                <option value="hostel">Hostel</option>
                <option value="resort">Resort</option>
                <option value="boutique">Boutique</option>
              </select>
            </div>
          </div>

          <div>
            <label className="mb-1 block text-[10px] text-ink-400">Interests</label>
            <div className="flex flex-wrap gap-1">
              {COMMON_INTERESTS.slice(0, 8).map((item) => {
                const active = draftConfig.interests.includes(item);
                return (
                  <button
                    key={item}
                    type="button"
                    onClick={() => toggleInterest(item)}
                    className={`rounded-full px-2 py-0.5 text-[11px] capitalize transition-colors ${
                      active
                        ? "bg-brand-600 text-white"
                        : "bg-white border border-ink-100 text-ink-600 hover:bg-ink-100 dark:border-ink-700 dark:bg-ink-900 dark:text-ink-300"
                    }`}
                  >
                    {item}
                  </button>
                );
              })}
            </div>
          </div>

          <Button
            type="submit"
            size="sm"
            isLoading={busy}
            disabled={!draftConfig.destination.trim() || busy}
            className="w-full"
          >
            {activeTrip ? "Apply & Regenerate Itinerary" : "Generate Itinerary"}
          </Button>
        </form>
      )}

      {/* Conversational messages list */}
      <div className="flex-1 overflow-y-auto px-4 py-4 space-y-4">
        {messages.length === 0 && !isGenerating && (
          <div className="space-y-4">
            <div className="flex items-start gap-2.5">
              <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand-600 text-white">
                <Bot className="h-3.5 w-3.5" />
              </div>
              <div className="rounded-2xl rounded-tl-sm bg-ink-50 px-3.5 py-2.5 text-sm text-ink-700 dark:bg-ink-800 dark:text-ink-200 leading-relaxed">
                <p className="font-medium text-ink-900 dark:text-white mb-1">
                  Where would you like to explore next?
                </p>
                <p className="text-xs text-ink-500 dark:text-ink-400">
                  Describe your destination, days, budget, or pace — I’ll verify real places via
                  Google Places, check opening hours, and build your map-synced schedule.
                </p>
              </div>
            </div>

            <div className="space-y-1.5">
              <p className="text-[11px] font-medium uppercase tracking-wider text-ink-400 px-1">
                Try asking
              </p>
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  disabled={busy}
                  onClick={() => onSendMessage(prompt)}
                  className="block w-full rounded-xl border border-ink-100 bg-white px-3 py-2 text-left text-xs text-ink-700 transition-colors hover:border-brand-300 hover:bg-brand-50/50 dark:border-ink-700 dark:bg-ink-800/60 dark:text-ink-200 dark:hover:border-brand-700"
                >
                  “{prompt}”
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((msg) => (
          <div
            key={msg.id}
            className={`flex items-start gap-2.5 ${
              msg.role === "user" ? "flex-row-reverse" : ""
            }`}
          >
            <div
              className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${
                msg.role === "user"
                  ? "bg-ink-900 text-white dark:bg-white dark:text-ink-900"
                  : "bg-brand-600 text-white"
              }`}
            >
              {msg.role === "user" ? (
                <UserIcon className="h-3.5 w-3.5" />
              ) : (
                <Bot className="h-3.5 w-3.5" />
              )}
            </div>
            <div className="max-w-[85%] space-y-2">
              <div
                className={`rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed whitespace-pre-wrap ${
                  msg.role === "user"
                    ? "rounded-tr-sm bg-brand-600 text-white"
                    : "rounded-tl-sm bg-ink-50 text-ink-800 dark:bg-ink-800 dark:text-ink-200"
                }`}
              >
                {msg.content}
              </div>

              {msg.followUpSuggestions && msg.followUpSuggestions.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {msg.followUpSuggestions.map((s) => (
                    <button
                      key={s}
                      type="button"
                      disabled={busy}
                      onClick={() => onSendMessage(s)}
                      className="rounded-full border border-ink-100 bg-white px-2.5 py-1 text-[11px] font-medium text-ink-600 hover:border-brand-400 hover:text-brand-700 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-300"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        ))}

        {/* Live SCIF generation status inside chat */}
        {isGenerating && (
          <ScifGenerationProgress
            isVisible={isGenerating}
            isComplete={generationComplete}
            error={generationError}
          />
        )}

        {isChatBusy && !isGenerating && (
          <div className="flex items-center gap-2 text-xs text-ink-400 px-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-brand-600" />
            <span>Updating itinerary & checking constraints…</span>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {/* Quick follow-up chips when trip is active */}
      {activeTrip && !busy && (
        <div className="border-t border-ink-100 px-3 pt-2 pb-1 dark:border-ink-700">
          <div className="flex gap-1.5 overflow-x-auto pb-1">
            {FOLLOWUP_MODIFICATION_PROMPTS.map((chip) => (
              <button
                key={chip}
                type="button"
                onClick={() => onSendMessage(chip)}
                className="shrink-0 rounded-full border border-ink-100 bg-ink-50 px-2.5 py-1 text-[11px] font-medium text-ink-600 hover:border-brand-400 hover:bg-brand-50 hover:text-brand-700 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-300"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Message composer */}
      <form
        onSubmit={handleSubmit}
        className="border-t border-ink-100 p-3 dark:border-ink-700"
      >
        <div className="flex items-end gap-2 rounded-2xl border border-ink-100 bg-ink-50/70 p-2 focus-within:border-brand-500 focus-within:bg-white dark:border-ink-700 dark:bg-ink-800 dark:focus-within:bg-ink-900">
          <textarea
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSubmit(e);
              }
            }}
            placeholder={
              activeTrip
                ? 'Modify trip: "Add Kailasagiri", "Make Day 2 relaxed", or ask a question…'
                : 'Plan a trip: "3-day budget trip to Vizag at a relaxed pace"'
            }
            disabled={busy}
            className="flex-1 resize-none bg-transparent px-2 py-1 text-sm text-ink-900 placeholder:text-ink-400 focus:outline-none dark:text-white"
          />
          <button
            type="submit"
            disabled={!input.trim() || busy}
            aria-label="Send message"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand-600 text-white shadow-sm transition-colors hover:bg-brand-700 disabled:opacity-40"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
          </button>
        </div>
      </form>
    </section>
  );
}
