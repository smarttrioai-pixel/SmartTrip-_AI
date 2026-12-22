"use client";

import { useEffect, useState } from "react";

import { ChatSidebar } from "@/features/chat/components/ChatSidebar";
import { ChatWindow } from "@/features/chat/components/ChatWindow";
import type { ChatMode, ChatSummary } from "@/features/chat/domain/types";

export default function ChatPage() {
  const [activeChatId, setActiveChatId] = useState<string | null>(null);
  const [selectedTripId, setSelectedTripId] = useState<string | null>(null);
  const [chatMode, setChatMode] = useState<ChatMode>("general");
  const [mobileHistoryOpen, setMobileHistoryOpen] = useState(false);
  const [desktopHistoryCollapsed, setDesktopHistoryCollapsed] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const tripParam = params.get("tripId")?.trim();
    const modeParam = params.get("mode")?.trim();
    if (tripParam) {
      setSelectedTripId(tripParam);
      setChatMode(
        modeParam === "trip_modification" ? "trip_modification" : "trip_assistant"
      );
    }
  }, []);

  const handleSelectChat = (chat: ChatSummary) => {
    setActiveChatId(chat.id);
    setSelectedTripId(chat.trip_id ?? null);
    setChatMode(chat.mode || (chat.trip_id ? "trip_assistant" : "general"));
  };

  const handleNewChat = () => {
    setActiveChatId(null);
  };

  const handleToggleHistory = () => {
    if (typeof window !== "undefined" && window.innerWidth < 768) {
      setMobileHistoryOpen((prev) => !prev);
    } else {
      setDesktopHistoryCollapsed((prev) => !prev);
    }
  };

  return (
    <div className="flex h-full w-full overflow-hidden bg-slate-50">
      <ChatSidebar
        activeChatId={activeChatId}
        onSelectChat={handleSelectChat}
        onNewChat={handleNewChat}
        mobileOpen={mobileHistoryOpen}
        onCloseMobile={() => setMobileHistoryOpen(false)}
        desktopCollapsed={desktopHistoryCollapsed}
      />
      <div className="min-w-0 flex-1 overflow-hidden">
        <ChatWindow
          activeChatId={activeChatId}
          selectedTripId={selectedTripId}
          chatMode={chatMode}
          onChangeTripId={setSelectedTripId}
          onChangeMode={setChatMode}
          onChatCreated={setActiveChatId}
          onOpenMobileHistory={handleToggleHistory}
        />
      </div>
    </div>
  );
}
