"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  BookOpen,
  CalendarDays,
  Camera,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Compass,
  Download,
  Loader2,
  Plus,
  Sparkles,
  Trash2,
} from "lucide-react";

import { DiaryEntry } from "@/features/diary/components/DiaryEntry";
import {
  DiaryEntryFormModal,
  type DiaryEntryInitialDraft,
} from "@/features/diary/components/DiaryEntryFormModal";
import { DiaryPhotoGrid } from "@/features/diary/components/DiaryPhotoGrid";
import { DiaryStats } from "@/features/diary/components/DiaryStats";
import { DiaryVisitedMap } from "@/features/diary/components/DiaryVisitedMap";
import { TripStory } from "@/features/diary/components/TripStory";
import { diaryApi } from "@/features/diary/data/diaryApi";
import type { DiaryEntry as DiaryEntryType, DiaryTripOption } from "@/features/diary/domain/types";
import {
  useDeleteDiaryEntry,
  useDiaryEntries,
  useDiaryTrips,
  useGenerateTripStory,
  useRemoveDiaryTrip,
  useTripStory,
} from "@/features/diary/hooks/useDiary";

function formatDayHeading(dateStr: string, tripStartStr?: string): { dayLabel: string; formatted: string } {
  const parsed = new Date(`${dateStr}T00:00:00`);
  const formatted = Number.isNaN(parsed.getTime())
    ? dateStr
    : parsed.toLocaleDateString("en-US", {
        month: "long",
        day: "numeric",
        year: "numeric",
      });

  if (tripStartStr) {
    const startParsed = new Date(`${tripStartStr}T00:00:00`);
    if (!Number.isNaN(parsed.getTime()) && !Number.isNaN(startParsed.getTime())) {
      const diffDays = Math.round((parsed.getTime() - startParsed.getTime()) / (1000 * 60 * 60 * 24)) + 1;
      if (diffDays >= 1 && diffDays <= 60) {
        return { dayLabel: `Day ${diffDays}`, formatted };
      }
    }
  }
  return { dayLabel: "Journal Date", formatted };
}

function addDaysIso(startDateStr: string, dayOffset: number): string {
  const base = new Date(`${startDateStr}T00:00:00`);
  if (Number.isNaN(base.getTime())) return startDateStr;
  base.setDate(base.getDate() + dayOffset);
  return base.toISOString().slice(0, 10);
}

function mapActivityCategoryToDiary(raw?: string): string {
  const c = (raw || "").toLowerCase();
  if (c.includes("meal") || c.includes("food") || c.includes("restaurant")) return "Food";
  if (c.includes("religion") || c.includes("spiritual") || c.includes("temple")) return "Religious & Spiritual";
  if (c.includes("nature") || c.includes("beach") || c.includes("wildlife")) return "Nature";
  if (c.includes("adventure")) return "Adventure";
  if (c.includes("shop")) return "Shopping";
  return "Sightseeing";
}

export default function TravelDiaryPage() {
  const { data: trips = [], isLoading: isTripsLoading } = useDiaryTrips();
  const [selectedTripId, setSelectedTripId] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editingEntry, setEditingEntry] = useState<DiaryEntryType | null>(null);
  const [draftEntry, setDraftEntry] = useState<DiaryEntryInitialDraft | null>(null);

  const [entryToDelete, setEntryToDelete] = useState<DiaryEntryType | null>(null);
  const [tripToRemove, setTripToRemove] = useState<DiaryTripOption | null>(null);
  const [showItinerarySuggestions, setShowItinerarySuggestions] = useState(false);

  const [isExporting, setIsExporting] = useState(false);
  const [bannerMessage, setBannerMessage] = useState<{ type: "success" | "error"; text: string } | null>(null);

  // Auto-select first unique saved trip, and handle removed active trip cleanly
  useEffect(() => {
    if (trips.length === 0) {
      setSelectedTripId(null);
      return;
    }
    if (!selectedTripId || !trips.some((t) => t.id === selectedTripId)) {
      setSelectedTripId(trips[0]?.id ?? null);
    }
  }, [trips, selectedTripId]);

  const activeTrip = useMemo(
    () => trips.find((t) => t.id === selectedTripId) ?? null,
    [trips, selectedTripId]
  );

  const { data: entries = [], isLoading: isEntriesLoading } = useDiaryEntries(selectedTripId || "");
  const { data: story, isLoading: isStoryLoading } = useTripStory(selectedTripId || "");
  const generateStoryMutation = useGenerateTripStory(selectedTripId || "");
  const deleteEntryMutation = useDeleteDiaryEntry(selectedTripId || "");
  const removeTripMutation = useRemoveDiaryTrip();

  // Group entries chronologically by YYYY-MM-DD
  const groupedDays = useMemo(() => {
    const groups = new Map<string, DiaryEntryType[]>();
    entries.forEach((e) => {
      const key = e.date || "Undated";
      const list = groups.get(key) || [];
      list.push(e);
      groups.set(key, list);
    });
    return Array.from(groups.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [entries]);

  const completedActivityKeys = useMemo(() => {
    const keys = new Set<string>();
    entries.forEach((e) => {
      if (e.is_completed_activity || e.place_name || e.title) {
        if (e.title) keys.add(e.title.trim().toLowerCase());
        if (e.place_name) keys.add(e.place_name.trim().toLowerCase());
      }
    });
    return keys;
  }, [entries]);

  const allEntryPhotos = useMemo(
    () => entries.flatMap((e) => e.photos || []),
    [entries]
  );

  const handleOpenNewEntry = (draft?: DiaryEntryInitialDraft) => {
    setEditingEntry(null);
    setDraftEntry(draft ?? null);
    setModalOpen(true);
  };

  const handleOpenEditEntry = (entry: DiaryEntryType) => {
    setDraftEntry(null);
    setEditingEntry(entry);
    setModalOpen(true);
  };

  const handleConfirmDeleteEntry = async () => {
    if (!entryToDelete) return;
    const target = entryToDelete;
    setEntryToDelete(null);
    try {
      await deleteEntryMutation.mutateAsync(target.id);
      setBannerMessage({ type: "success", text: `Deleted "${target.title}".` });
    } catch (err) {
      setBannerMessage({
        type: "error",
        text: err instanceof Error ? err.message : "Could not delete entry.",
      });
    }
  };

  const handleConfirmRemoveTrip = async () => {
    if (!tripToRemove) return;
    const target = tripToRemove;
    setTripToRemove(null);
    try {
      await removeTripMutation.mutateAsync(target.id);
      setBannerMessage({
        type: "success",
        text: `Removed "${target.destination}" from Diary view. Your saved trip remains available in Trips.`,
      });
    } catch (err) {
      setBannerMessage({
        type: "error",
        text: err instanceof Error ? err.message : "Could not remove trip from Diary.",
      });
    }
  };

  const handleExportPdf = async () => {
    if (!activeTrip) return;
    setIsExporting(true);
    setBannerMessage(null);
    try {
      await diaryApi.exportPdf(activeTrip.id, activeTrip.destination);
      setBannerMessage({ type: "success", text: "PDF exported cleanly." });
    } catch (err) {
      setBannerMessage({
        type: "error",
        text: err instanceof Error ? err.message : "Could not export PDF.",
      });
    } finally {
      setIsExporting(false);
    }
  };

  const defaultEntryDate = activeTrip?.start_date || new Date().toISOString().slice(0, 10);

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 p-4 sm:p-6">
      {/* Page Header */}
      <header className="flex flex-col justify-between gap-4 border-b border-slate-200 pb-5 sm:flex-row sm:items-center">
        <div>
          <h1 className="flex items-center gap-2.5 text-2xl font-bold tracking-tight text-slate-900">
            <BookOpen className="h-6 w-6 text-emerald-600" />
            <span>Travel Diary &amp; Journal</span>
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            Capture your travel memories, experiences, and special moments.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={!activeTrip}
            onClick={() => handleOpenNewEntry()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-4 w-4" />
            <span>New Entry</span>
          </button>

          <button
            type="button"
            disabled={!activeTrip || isExporting}
            onClick={handleExportPdf}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs font-semibold text-slate-700 shadow-2xs transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isExporting ? (
              <Loader2 className="h-4 w-4 animate-spin text-emerald-600" />
            ) : (
              <Download className="h-4 w-4 text-emerald-600" />
            )}
            <span>{isExporting ? "Exporting..." : "Export PDF"}</span>
          </button>
        </div>
      </header>

      {/* Feedback Banner */}
      {bannerMessage && (
        <div
          className={`flex items-center justify-between rounded-xl border px-4 py-2.5 text-xs font-medium ${
            bannerMessage.type === "success"
              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
              : "border-rose-200 bg-rose-50 text-rose-700"
          }`}
        >
          <span>{bannerMessage.text}</span>
          <button
            type="button"
            onClick={() => setBannerMessage(null)}
            className="ml-3 text-[11px] font-bold hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Trip Selector Card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
        {isTripsLoading ? (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <Loader2 className="h-4 w-4 animate-spin text-emerald-600" />
            Loading your saved trips...
          </div>
        ) : trips.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-6 text-center">
            <AlertCircle className="h-9 w-9 text-slate-400" />
            <h2 className="mt-2.5 text-base font-bold text-slate-900">No saved trips yet</h2>
            <p className="mt-1 max-w-md text-xs text-slate-500">
              Save an itinerary in the AI Planner or Trips page to start writing your travel journal.
            </p>
            <Link
              href="/trip-planner"
              className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              <Compass className="h-4 w-4" />
              <span>Open AI Planner</span>
            </Link>
          </div>
        ) : (
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0 flex-1">
              <label
                htmlFor="diary-trip-select"
                className="mb-1.5 block text-[11px] font-bold uppercase tracking-wide text-slate-500"
              >
                Selected Saved Trip ({trips.length} available)
              </label>
              <select
                id="diary-trip-select"
                value={selectedTripId || ""}
                onChange={(e) => setSelectedTripId(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm font-semibold text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
              >
                {trips.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.destination} · {t.start_date} to {t.end_date} ({t.is_saved ? "Saved" : "Draft"})
                  </option>
                ))}
              </select>
            </div>

            {activeTrip && (
              <div className="flex items-end sm:pt-5">
                <button
                  type="button"
                  onClick={() => setTripToRemove(activeTrip)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-600 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>Remove from Diary</span>
                </button>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Main Diary Body */}
      {activeTrip && selectedTripId && (
        <>
          {/* Overview Stats */}
          <DiaryStats trip={activeTrip} entries={entries} />

          {/* Optional: Log from Saved Itinerary Activities */}
          {activeTrip.days && activeTrip.days.length > 0 && (
            <div className="rounded-2xl border border-slate-200 bg-white shadow-2xs">
              <button
                type="button"
                onClick={() => setShowItinerarySuggestions((p) => !p)}
                className="flex w-full items-center justify-between px-4 py-3 text-left"
              >
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-emerald-600" />
                  <span className="text-xs font-bold uppercase tracking-wide text-slate-800">
                    Log an Activity from Your Itinerary
                  </span>
                </div>
                {showItinerarySuggestions ? (
                  <ChevronUp className="h-4 w-4 text-slate-400" />
                ) : (
                  <ChevronDown className="h-4 w-4 text-slate-400" />
                )}
              </button>

              {showItinerarySuggestions && (
                <div className="space-y-3 border-t border-slate-100 p-4">
                  {activeTrip.days.map((day, dIdx) => {
                    const dayDate = addDaysIso(activeTrip.start_date, (day.day_number || dIdx + 1) - 1);
                    return (
                      <div key={day.day_number || dIdx}>
                        <p className="mb-1.5 text-xs font-bold text-slate-700">
                          Day {day.day_number} ({dayDate}) — {day.title || activeTrip.destination}
                        </p>
                        <div className="flex flex-wrap gap-1.5">
                          {(day.activities || []).map((act, aIdx) => {
                            const isLogged = completedActivityKeys.has(act.title.trim().toLowerCase());
                            return (
                              <button
                                key={act.id || aIdx}
                                type="button"
                                onClick={() =>
                                  handleOpenNewEntry({
                                    title: act.title,
                                    date: dayDate,
                                    time: act.time || "",
                                    place_name: act.title,
                                    category: mapActivityCategoryToDiary(act.display_category || act.category),
                                    description: act.description || "",
                                    is_completed_activity: true,
                                  })
                                }
                                className={
                                  isLogged
                                    ? "inline-flex items-center gap-1 rounded-full border border-emerald-300 bg-emerald-50 px-3 py-1 text-[11px] font-semibold text-emerald-800 transition hover:bg-emerald-100"
                                    : "inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800"
                                }
                              >
                                {isLogged ? (
                                  <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                                ) : (
                                  <Plus className="h-3 w-3 text-emerald-600" />
                                )}
                                <span>{act.title}</span>
                                {isLogged && (
                                  <span className="ml-0.5 text-[9px] uppercase tracking-wide text-emerald-700">
                                    Logged
                                  </span>
                                )}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* Daily Diary Timeline */}
          <section className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-bold text-slate-900">Daily Journal Timeline</h2>
              <button
                type="button"
                onClick={() => handleOpenNewEntry()}
                className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700 hover:underline"
              >
                <Plus className="h-3.5 w-3.5" />
                <span>Add Entry</span>
              </button>
            </div>

            {isEntriesLoading ? (
              <div className="space-y-3">
                {[1, 2].map((n) => (
                  <div key={n} className="h-44 animate-pulse rounded-2xl border border-slate-200 bg-white" />
                ))}
              </div>
            ) : groupedDays.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-600">
                  <BookOpen className="h-6 w-6" />
                </div>
                <h3 className="mt-3 text-base font-bold text-slate-900">
                  No diary entries yet for {activeTrip.destination}
                </h3>
                <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-500">
                  Start recording places you visited, personal reflections, meal favorites, and travel photos.
                </p>
                <button
                  type="button"
                  onClick={() => handleOpenNewEntry()}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700"
                >
                  <Plus className="h-4 w-4" />
                  <span>Create Your First Entry</span>
                </button>
              </div>
            ) : (
              <div className="space-y-6">
                {groupedDays.map(([dateKey, dayEntries]) => {
                  const { dayLabel, formatted } = formatDayHeading(dateKey, activeTrip.start_date);
                  return (
                    <div key={dateKey} className="relative pl-5 sm:pl-6">
                      {/* Vertical Timeline Rail */}
                      <div className="absolute bottom-0 left-2 top-2 w-0.5 bg-emerald-200" />
                      <div className="absolute left-0.5 top-1.5 h-3.5 w-3.5 rounded-full border-2 border-white bg-emerald-600 shadow-2xs" />

                      <div className="mb-3 flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-0.5 text-xs font-bold text-white">
                          <CalendarDays className="h-3.5 w-3.5" />
                          {dayLabel}
                        </span>
                        <span className="text-sm font-bold text-slate-900">{formatted}</span>
                        <span className="text-xs text-slate-400">
                          ({dayEntries.length} {dayEntries.length === 1 ? "entry" : "entries"})
                        </span>
                      </div>

                      <div className="space-y-3">
                        {dayEntries.map((entry) => (
                          <DiaryEntry
                            key={entry.id}
                            entry={entry}
                            onEdit={handleOpenEditEntry}
                            onDelete={setEntryToDelete}
                          />
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Trip Photo Gallery (all uploaded photos across entries) */}
          {!isEntriesLoading && allEntryPhotos.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
              <div className="mb-3 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Camera className="h-4 w-4 text-emerald-600" />
                  <h2 className="text-sm font-bold text-slate-900">Trip Photo Gallery</h2>
                  <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                    {allEntryPhotos.length} {allEntryPhotos.length === 1 ? "photo" : "photos"}
                  </span>
                </div>
              </div>
              <DiaryPhotoGrid photos={allEntryPhotos} />
            </section>
          )}

          {/* Visited Places Map (real coordinates or runtime geocoded entry places) */}
          {!isEntriesLoading && entries.length > 0 && (
            <DiaryVisitedMap entries={entries} destination={activeTrip.destination} />
          )}

          {/* Optional AI Trip Story (shown when entries exist) */}
          {!isEntriesLoading && entries.length > 0 && (
            <TripStory
              tripId={selectedTripId}
              story={story || null}
              onGenerate={() => generateStoryMutation.mutate()}
              isGenerating={generateStoryMutation.isPending || isStoryLoading}
            />
          )}
        </>
      )}

      {/* Create / Edit Entry Modal */}
      {selectedTripId && (
        <DiaryEntryFormModal
          open={modalOpen}
          tripId={selectedTripId}
          defaultDate={defaultEntryDate}
          entryToEdit={editingEntry}
          initialDraft={draftEntry}
          onClose={() => setModalOpen(false)}
          onSaved={(msg) => setBannerMessage({ type: "success", text: msg })}
        />
      )}

      {/* Delete Entry Confirmation Modal */}
      {entryToDelete && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]">
          <div className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-5 shadow-xl">
            <h3 className="text-sm font-bold text-slate-900">Delete diary entry?</h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
              Permanently delete{" "}
              <span className="font-semibold text-slate-900">&ldquo;{entryToDelete.title}&rdquo;</span>?
              This action cannot be undone.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setEntryToDelete(null)}
                className="rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmDeleteEntry}
                disabled={deleteEntryMutation.isPending}
                className="rounded-xl bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
              >
                {deleteEntryMutation.isPending ? "Deleting..." : "Delete Entry"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Remove Trip from Diary View Confirmation Modal */}
      {tripToRemove && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-4 backdrop-blur-[1px]">
          <div className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-5 shadow-xl">
            <h3 className="text-sm font-bold text-slate-900">Remove trip from Diary view?</h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
              This removes{" "}
              <span className="font-semibold text-slate-900">{tripToRemove.destination}</span> from
              the Travel Diary trip selector. Your saved trip itinerary will NOT be deleted from Saved Trips.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setTripToRemove(null)}
                className="rounded-xl border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmRemoveTrip}
                disabled={removeTripMutation.isPending}
                className="rounded-xl bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60"
              >
                {removeTripMutation.isPending ? "Removing..." : "Remove from Diary"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
