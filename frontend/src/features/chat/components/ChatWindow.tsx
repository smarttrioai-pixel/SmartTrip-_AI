"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Bot,
  ChevronDown,
  Compass,
  Info,
  MapPinned,
  MessageSquare,
  PanelLeft,
  Sliders,
  Sparkles,
  X,
} from "lucide-react";

import type { ChatMessage, ChatMode } from "@/features/chat/domain/types";
import { useChatHistory, useSendMessage, useUpdateChat } from "@/features/chat/hooks/useChat";
import { useTrips } from "@/features/itinerary/hooks/useTrips";
import type { Trip } from "@/features/itinerary/domain/types";
import { cn } from "@/shared/lib/utils";
import { ChatInput } from "./ChatInput";
import { MessageBubble } from "./MessageBubble";
import { TripDetailsDrawer } from "./TripDetailsDrawer";

interface ChatWindowProps {
  activeChatId: string | null;
  selectedTripId: string | null;
  chatMode: ChatMode;
  onChangeTripId: (tripId: string | null) => void;
  onChangeMode: (mode: ChatMode) => void;
  onChatCreated: (chatId: string) => void;
  onOpenMobileHistory: () => void;
}

const MODE_TABS: Array<{ id: ChatMode; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "general", label: "General Chat", icon: MessageSquare },
  { id: "trip_assistant", label: "Saved Trip Assistant", icon: Compass },
  { id: "trip_modification", label: "Trip Modification", icon: Sliders },
];

export function ChatWindow({
  activeChatId,
  selectedTripId,
  chatMode,
  onChangeTripId,
  onChangeMode,
  onChatCreated,
  onOpenMobileHistory,
}: ChatWindowProps) {
  const { data: history, isLoading: historyLoading } = useChatHistory(activeChatId);
  const { data: savedTrips = [], isLoading: tripsLoading } = useTrips(false);
  const sendMessage = useSendMessage();
  const updateChat = useUpdateChat();

  const [optimisticMessages, setOptimisticMessages] = useState<ChatMessage[]>([]);
  const [tripMenuOpen, setTripMenuOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const scrollRef = useRef<HTMLDivElement>(null);
  const tripMenuRef = useRef<HTMLDivElement>(null);
  const scrollPositionsRef = useRef<Record<string, number>>({});
  const prevChatIdRef = useRef<string | null>(null);

  const activeTrip: Trip | null = useMemo(
    () => savedTrips.find((t) => t.id === selectedTripId) ?? null,
    [savedTrips, selectedTripId]
  );

  // Close trip selector dropdown on outside click
  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (tripMenuRef.current && !tripMenuRef.current.contains(e.target as Node)) {
        setTripMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  // Save & restore scroll positions across conversations; clear optimistic buffer
  useEffect(() => {
    const el = scrollRef.current;
    if (el && prevChatIdRef.current) {
      scrollPositionsRef.current[prevChatIdRef.current] = el.scrollTop;
    }
    prevChatIdRef.current = activeChatId;
    setOptimisticMessages([]);

    if (el && activeChatId && scrollPositionsRef.current[activeChatId] !== undefined) {
      requestAnimationFrame(() => {
        if (scrollRef.current) {
          scrollRef.current.scrollTop = scrollPositionsRef.current[activeChatId] ?? 0;
        }
      });
    }
  }, [activeChatId]);

  const messages: ChatMessage[] = useMemo(
    () => [...(history ?? []), ...optimisticMessages],
    [history, optimisticMessages]
  );

  // Auto-scroll to bottom on new outgoing/incoming messages
  useEffect(() => {
    if (optimisticMessages.length > 0 && scrollRef.current) {
      scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
    }
  }, [optimisticMessages.length]);

  const handleSelectTrip = async (trip: Trip | null) => {
    setTripMenuOpen(false);
    const nextTripId = trip?.id ?? null;
    onChangeTripId(nextTripId);
    if (nextTripId && chatMode === "general") {
      onChangeMode("trip_assistant");
    } else if (!nextTripId && chatMode !== "general") {
      onChangeMode("general");
    }

    if (activeChatId) {
      await updateChat.mutateAsync({
        chatId: activeChatId,
        payload: nextTripId
          ? {
              trip_id: nextTripId,
              trip_title: trip ? `${trip.destination} – ${trip.days.length} Days` : null,
              mode: chatMode === "general" ? "trip_assistant" : chatMode,
            }
          : { clear_trip: true, mode: "general" },
      });
    }
  };

  const handleSelectMode = async (mode: ChatMode) => {
    onChangeMode(mode);
    if (activeChatId) {
      await updateChat.mutateAsync({
        chatId: activeChatId,
        payload: { mode },
      });
    }
  };

  function handleSend(content: string) {
    if (sendMessage.isPending) return;
    setOptimisticMessages((prev) => [...prev, { role: "user", content }]);
    sendMessage.mutate(
      {
        message: content,
        chatId: activeChatId,
        tripId: selectedTripId,
        mode: chatMode,
      },
      {
        onSuccess: ({ chatId, reply, action }) => {
          setOptimisticMessages((prev) => [
            ...prev,
            { role: "assistant", content: reply, action: action ?? null },
          ]);
          if (!activeChatId) onChatCreated(chatId);
        },
      }
    );
  }

  return (
    <div className="relative flex h-full min-w-0 flex-col bg-slate-50/40">
      {/* Compact Header: History toggle + Mode Tabs + Trip Selector + Trip Details Button */}
      <header className="shrink-0 border-b border-slate-200 bg-white px-3 py-2.5 sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onOpenMobileHistory}
              aria-label="Toggle chat history"
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <PanelLeft className="h-4 w-4" />
              <span className="hidden sm:inline">History</span>
            </button>

            {/* 3 Compact Mode Tabs */}
            <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100/70 p-0.5">
              {MODE_TABS.map((tab) => {
                const Icon = tab.icon;
                const active = chatMode === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => handleSelectMode(tab.id)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] font-semibold transition sm:text-xs",
                      active
                        ? "bg-white text-emerald-700 shadow-2xs"
                        : "text-slate-600 hover:text-slate-900"
                    )}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">{tab.label}</span>
                    <span className="sm:hidden">
                      {tab.id === "general" ? "General" : tab.id === "trip_assistant" ? "Saved" : "Modify"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {/* Compact Saved Trip Context Selector */}
            <div ref={tripMenuRef} className="relative">
              <button
                type="button"
                onClick={() => setTripMenuOpen((prev) => !prev)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-semibold transition",
                  activeTrip
                    ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                    : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                )}
              >
                <MapPinned className="h-3.5 w-3.5 text-emerald-600" />
                <span className="max-w-[140px] truncate">
                  {activeTrip
                    ? `${activeTrip.destination} (${activeTrip.days.length}d)`
                    : "Select Saved Trip"}
                </span>
                <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
              </button>

              {tripMenuOpen && (
                <div className="absolute right-0 top-full z-40 mt-1.5 w-72 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl">
                  <div className="border-b border-slate-100 px-3 py-2 text-[11px] font-bold uppercase tracking-wide text-slate-500">
                    Trip Context
                  </div>
                  <div className="max-h-72 overflow-y-auto p-1.5">
                    <button
                      type="button"
                      onClick={() => handleSelectTrip(null)}
                      className={cn(
                        "flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-left text-xs transition",
                        !activeTrip
                          ? "bg-emerald-50 font-semibold text-emerald-800"
                          : "text-slate-700 hover:bg-slate-50"
                      )}
                    >
                      <span>General Chat (No trip selected)</span>
                    </button>

                    <div className="my-1 border-t border-slate-100 px-2.5 pt-1.5 text-[10px] font-bold uppercase tracking-wide text-slate-400">
                      My Saved Trips
                    </div>

                    {tripsLoading ? (
                      <p className="px-3 py-2 text-xs text-slate-400">Loading saved trips...</p>
                    ) : savedTrips.length === 0 ? (
                      <p className="px-3 py-2 text-xs text-slate-400">
                        No saved trips yet. Save an itinerary from AI Planner to chat about it.
                      </p>
                    ) : (
                      savedTrips.map((trip) => (
                        <button
                          key={trip.id}
                          type="button"
                          onClick={() => handleSelectTrip(trip)}
                          className={cn(
                            "mt-0.5 flex w-full flex-col rounded-xl px-2.5 py-2 text-left transition",
                            selectedTripId === trip.id
                              ? "bg-emerald-50 text-emerald-900"
                              : "hover:bg-slate-50"
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-xs font-bold text-slate-900">
                              {trip.destination}
                            </span>
                            <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                              {trip.days.length}d
                            </span>
                          </div>
                          <div className="mt-0.5 flex items-center justify-between text-[11px] text-slate-500">
                            <span>
                              {trip.startDate} → {trip.endDate}
                            </span>
                            <span className="font-medium text-emerald-700">
                              {trip.currency} {Math.round(trip.budget).toLocaleString()}
                            </span>
                          </div>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Optional Trip Details Drawer Toggle */}
            {activeTrip && (
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800"
              >
                <Info className="h-3.5 w-3.5 text-emerald-600" />
                <span className="hidden sm:inline">Trip Details</span>
              </button>
            )}
          </div>
        </div>

        {/* Compact Active Trip Context Banner */}
        {activeTrip && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/60 px-3 py-1.5 text-xs">
            <div className="flex items-center gap-1.5 text-emerald-900">
              <Sparkles className="h-3.5 w-3.5 text-emerald-600" />
              <span>
                Chatting about:{" "}
                <strong className="font-semibold">
                  {activeTrip.destination} – {activeTrip.days.length}{" "}
                  {activeTrip.days.length === 1 ? "Day" : "Days"}
                </strong>
              </span>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setTripMenuOpen(true)}
                className="font-semibold text-emerald-700 hover:underline"
              >
                Change Trip
              </button>
              <button
                type="button"
                onClick={() => handleSelectTrip(null)}
                className="inline-flex items-center gap-0.5 text-slate-500 hover:text-slate-800"
              >
                <X className="h-3 w-3" />
                <span>Clear Context</span>
              </button>
            </div>
          </div>
        )}
      </header>

      {/* Main Conversation Stream */}
      <div ref={scrollRef} className="flex-1 space-y-4 overflow-y-auto px-3 py-5 sm:px-6">
        {historyLoading && activeChatId && (
          <div className="mx-auto max-w-3xl space-y-3">
            {[1, 2, 3].map((n) => (
              <div key={n} className="h-16 animate-pulse rounded-2xl bg-white shadow-2xs" />
            ))}
          </div>
        )}

        {messages.length === 0 && !historyLoading && (
          <div className="mx-auto flex h-full max-w-xl flex-col items-center justify-center gap-4 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-100 text-emerald-700 shadow-2xs">
              <Bot className="h-6 w-6" />
            </div>
            <div>
              <h2 className="text-base font-bold text-slate-900">
                {chatMode === "trip_modification"
                  ? "Modify Your Saved Itinerary"
                  : chatMode === "trip_assistant" && activeTrip
                  ? `Ask about your ${activeTrip.destination} trip`
                  : "SmartTrip AI Travel Assistant"}
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-500">
                {chatMode === "trip_modification"
                  ? activeTrip
                    ? "Propose adding attractions, replacing restaurants, or shifting days. Nothing overwrites your saved trip until you confirm."
                    : "Choose a saved trip above to propose verified itinerary updates."
                  : activeTrip
                  ? "Ask about schedules, restaurants, opening hours, or budget details directly from your saved itinerary."
                  : "Plan trips, check packing lists, visas, seasonal destinations, or pick a saved trip above."}
              </p>
            </div>
          </div>
        )}

        <div className="mx-auto max-w-4xl space-y-4">
          {messages.map((message, i) => {
            const isLastAssistant =
              message.role === "assistant" && i === messages.length - 1;
            const prevUserMsg = [...messages]
              .slice(0, i)
              .reverse()
              .find((m) => m.role === "user");
            return (
              <MessageBubble
                key={`${activeChatId ?? "new"}-${i}`}
                message={message}
                chatId={activeChatId}
                canRegenerate={isLastAssistant && Boolean(prevUserMsg) && !sendMessage.isPending}
                onRegenerate={
                  prevUserMsg ? () => handleSend(prevUserMsg.content) : undefined
                }
              />
            );
          })}

          {sendMessage.isPending && (
            <div className="flex items-center gap-2 px-2 text-xs text-slate-500">
              <span className="h-2 w-2 animate-bounce rounded-full bg-emerald-500 [animation-delay:-0.3s]" />
              <span className="h-2 w-2 animate-bounce rounded-full bg-emerald-500 [animation-delay:-0.15s]" />
              <span className="h-2 w-2 animate-bounce rounded-full bg-emerald-500" />
              <span>Thinking with ReMAP &amp; SCIF...</span>
            </div>
          )}

          {sendMessage.isError && (
            <div
              role="alert"
              className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-700"
            >
              {sendMessage.error.message}
            </div>
          )}
        </div>
      </div>

      {/* Sticky Bottom Composer + Quick Prompts */}
      <ChatInput
        mode={chatMode}
        hasActiveTrip={Boolean(activeTrip)}
        onSend={handleSend}
        isSending={sendMessage.isPending}
      />

      {/* Optional Slide-Over Trip Details Drawer (hidden by default) */}
      <TripDetailsDrawer
        open={drawerOpen}
        trip={activeTrip}
        onClose={() => setDrawerOpen(false)}
        onQuickPrompt={(prompt) => handleSend(prompt)}
      />
    </div>
  );
}
