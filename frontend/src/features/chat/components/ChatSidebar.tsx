"use client";

import React, { useMemo, useState } from "react";
import {
  Archive,
  ArchiveRestore,
  Check,
  Edit3,
  MapPinned,
  MessageSquarePlus,
  MoreVertical,
  Pin,
  PinOff,
  Search,
  Trash2,
  X,
} from "lucide-react";

import type { ChatSummary } from "@/features/chat/domain/types";
import { useChatList, useDeleteChat, useUpdateChat } from "@/features/chat/hooks/useChat";
import { cn } from "@/shared/lib/utils";

type HistoryFilter = "all" | "general" | "trips";

function formatLastActivity(iso?: string | null): string {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "";
  const diffMin = Math.floor((Date.now() - dt.getTime()) / 60000);
  if (diffMin < 1) return "Just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 7) return `${diffDay}d ago`;
  return dt.toLocaleDateString();
}

export function ChatSidebar({
  activeChatId,
  onSelectChat,
  onNewChat,
  mobileOpen = false,
  onCloseMobile,
  desktopCollapsed = false,
}: {
  activeChatId: string | null;
  onSelectChat: (chat: ChatSummary) => void;
  onNewChat: () => void;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
  desktopCollapsed?: boolean;
}) {
  const { data: chats = [], isLoading } = useChatList(true);
  const updateChat = useUpdateChat();
  const deleteChat = useDeleteChat();

  const [searchQuery, setSearchQuery] = useState("");
  const [filter, setFilter] = useState<HistoryFilter>("all");
  const [showArchived, setShowArchived] = useState(false);

  const [menuOpenId, setMenuOpenId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [confirmDeleteChat, setConfirmDeleteChat] = useState<ChatSummary | null>(null);

  const filteredChats = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return chats.filter((c) => {
      const isArch = Boolean(c.archived);
      if (showArchived ? !isArch : isArch) return false;
      if (filter === "general" && c.trip_id) return false;
      if (filter === "trips" && !c.trip_id) return false;
      if (!q) return true;
      return (
        c.title.toLowerCase().includes(q) ||
        (c.trip_title || "").toLowerCase().includes(q)
      );
    });
  }, [chats, searchQuery, filter, showArchived]);

  const handleRenameSubmit = async (chatId: string) => {
    const trimmed = renameValue.trim();
    setRenamingId(null);
    if (!trimmed) return;
    await updateChat.mutateAsync({ chatId, payload: { title: trimmed } });
  };

  const handleConfirmDelete = async () => {
    if (!confirmDeleteChat) return;
    const deletedId = confirmDeleteChat.id;
    setConfirmDeleteChat(null);
    await deleteChat.mutateAsync(deletedId);
    if (activeChatId === deletedId) {
      onNewChat();
    }
  };

  const sidebarContent = (
    <div className="flex h-full w-full flex-col bg-white">
      {/* Top Action + Search */}
      <div className="space-y-2.5 border-b border-slate-200 p-3.5">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              onNewChat();
              onCloseMobile?.();
            }}
            className="flex flex-1 items-center justify-center gap-2 rounded-xl bg-emerald-600 px-3 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700"
          >
            <MessageSquarePlus className="h-4 w-4" />
            <span>New Chat</span>
          </button>
          {onCloseMobile && (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="Close history"
              className="rounded-xl border border-slate-200 p-2 text-slate-500 hover:bg-slate-100 lg:hidden"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>

        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search conversations..."
            className="w-full rounded-xl border border-slate-200 bg-slate-50/70 py-1.5 pl-8 pr-2.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:bg-white focus:outline-none"
          />
        </div>

        <div className="flex items-center gap-1">
          {(
            [
              { id: "all", label: "All" },
              { id: "general", label: "General" },
              { id: "trips", label: "Saved Trips" },
            ] as const
          ).map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => setFilter(f.id)}
              className={cn(
                "flex-1 rounded-lg px-2 py-1 text-[11px] font-semibold transition",
                filter === f.id
                  ? "bg-emerald-50 text-emerald-700"
                  : "text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {/* Conversation List */}
      <div className="flex-1 space-y-1 overflow-y-auto p-2">
        {isLoading && (
          <div className="space-y-2 p-2">
            {[1, 2, 3].map((n) => (
              <div key={n} className="h-12 animate-pulse rounded-xl bg-slate-100" />
            ))}
          </div>
        )}

        {!isLoading && filteredChats.length === 0 && (
          <p className="px-3 py-6 text-center text-xs text-slate-400">
            {showArchived
              ? "No archived conversations."
              : searchQuery
              ? "No conversations match your search."
              : "No conversations yet. Start a new chat above."}
          </p>
        )}

        {filteredChats.map((chat) => {
          const isActive = chat.id === activeChatId;
          const isRenaming = renamingId === chat.id;
          return (
            <div
              key={chat.id}
              className={cn(
                "group relative rounded-xl border px-2.5 py-2 transition",
                isActive
                  ? "border-emerald-200 bg-emerald-50/70"
                  : "border-transparent hover:border-slate-200 hover:bg-slate-50"
              )}
            >
              {isRenaming ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    handleRenameSubmit(chat.id);
                  }}
                  className="flex items-center gap-1"
                >
                  <input
                    autoFocus
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") setRenamingId(null);
                    }}
                    className="min-w-0 flex-1 rounded-lg border border-emerald-400 bg-white px-2 py-1 text-xs text-slate-900 focus:outline-none"
                  />
                  <button
                    type="submit"
                    className="rounded-md bg-emerald-600 p-1 text-white hover:bg-emerald-700"
                  >
                    <Check className="h-3 w-3" />
                  </button>
                </form>
              ) : (
                <div className="flex items-start gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      onSelectChat(chat);
                      setMenuOpenId(null);
                      onCloseMobile?.();
                    }}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="flex items-center gap-1">
                      {chat.pinned && (
                        <Pin className="h-3 w-3 shrink-0 text-emerald-600" />
                      )}
                      <p
                        className={cn(
                          "truncate text-xs font-semibold",
                          isActive ? "text-emerald-900" : "text-slate-800"
                        )}
                      >
                        {chat.title}
                      </p>
                    </div>

                    <div className="mt-1 flex items-center gap-1.5 text-[10px] text-slate-500">
                      {chat.trip_title && (
                        <span className="inline-flex max-w-[130px] items-center gap-1 truncate rounded bg-emerald-100/70 px-1.5 py-0.5 font-medium text-emerald-800">
                          <MapPinned className="h-2.5 w-2.5 shrink-0" />
                          <span className="truncate">{chat.trip_title}</span>
                        </span>
                      )}
                      {chat.updated_at && (
                        <span className="ml-auto shrink-0">
                          {formatLastActivity(chat.updated_at)}
                        </span>
                      )}
                    </div>
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      setMenuOpenId((prev) => (prev === chat.id ? null : chat.id))
                    }
                    aria-label="Conversation options"
                    className="rounded-lg p-1 text-slate-400 opacity-70 transition hover:bg-slate-200/70 hover:text-slate-800 group-hover:opacity-100"
                  >
                    <MoreVertical className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}

              {/* Three-Dot Context Menu */}
              {menuOpenId === chat.id && (
                <div className="absolute right-2 top-9 z-30 w-40 rounded-xl border border-slate-200 bg-white p-1 shadow-lg">
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpenId(null);
                      setRenamingId(chat.id);
                      setRenameValue(chat.title);
                    }}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-100"
                  >
                    <Edit3 className="h-3.5 w-3.5" />
                    <span>Rename</span>
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      setMenuOpenId(null);
                      await updateChat.mutateAsync({
                        chatId: chat.id,
                        payload: { pinned: !chat.pinned },
                      });
                    }}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-100"
                  >
                    {chat.pinned ? (
                      <>
                        <PinOff className="h-3.5 w-3.5" />
                        <span>Unpin</span>
                      </>
                    ) : (
                      <>
                        <Pin className="h-3.5 w-3.5" />
                        <span>Pin</span>
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      setMenuOpenId(null);
                      await updateChat.mutateAsync({
                        chatId: chat.id,
                        payload: { archived: !chat.archived },
                      });
                    }}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-slate-700 hover:bg-slate-100"
                  >
                    {chat.archived ? (
                      <>
                        <ArchiveRestore className="h-3.5 w-3.5" />
                        <span>Unarchive</span>
                      </>
                    ) : (
                      <>
                        <Archive className="h-3.5 w-3.5" />
                        <span>Archive</span>
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpenId(null);
                      setConfirmDeleteChat(chat);
                    }}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs text-rose-600 hover:bg-rose-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>Delete</span>
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Archived Footer Toggle */}
      <div className="border-t border-slate-200 px-3 py-2">
        <button
          type="button"
          onClick={() => setShowArchived((prev) => !prev)}
          className="flex w-full items-center justify-between rounded-lg px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-100"
        >
          <span className="inline-flex items-center gap-1.5">
            <Archive className="h-3.5 w-3.5 text-slate-400" />
            <span>{showArchived ? "Back to Active Chats" : "Archived Chats"}</span>
          </span>
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
            {chats.filter((c) => Boolean(c.archived)).length}
          </span>
        </button>
      </div>

      {/* Delete Confirmation Modal */}
      {confirmDeleteChat && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-[1px]">
          <div className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-5 shadow-xl">
            <h3 className="text-sm font-bold text-slate-900">Delete conversation?</h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
              This will permanently delete{" "}
              <span className="font-semibold text-slate-900">
                &ldquo;{confirmDeleteChat.title}&rdquo;
              </span>{" "}
              and its messages. Any linked saved trip will remain untouched.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmDeleteChat(null)}
                className="rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmDelete}
                disabled={deleteChat.isPending}
                className="rounded-xl bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
              >
                {deleteChat.isPending ? "Deleting..." : "Delete Chat"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );

  return (
    <>
      {/* Desktop / Wide Tablet Collapsible History Rail */}
      <aside
        className={cn(
          "hidden h-full shrink-0 border-r border-slate-200 bg-white transition-all duration-200 md:block",
          desktopCollapsed ? "md:w-0 md:overflow-hidden md:border-r-0" : "md:w-64 xl:w-72"
        )}
      >
        {sidebarContent}
      </aside>

      {/* Mobile Slide-over History Panel */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex md:hidden">
          <div
            onClick={onCloseMobile}
            className="fixed inset-0 bg-slate-900/35 backdrop-blur-[1px]"
          />
          <aside className="relative z-10 h-full w-80 max-w-[85vw] border-r border-slate-200 bg-white shadow-2xl">
            {sidebarContent}
          </aside>
        </div>
      )}
    </>
  );
}
