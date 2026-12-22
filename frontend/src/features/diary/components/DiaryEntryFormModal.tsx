"use client";

import React, { useEffect, useRef, useState } from "react";
import { Calendar, Clock, ImagePlus, Loader2, MapPin, Star, Tag, X } from "lucide-react";

import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import {
  DIARY_CATEGORIES,
  DIARY_MOODS,
  type DiaryEntry,
  type DiaryPhoto,
} from "@/features/diary/domain/types";
import { useCreateDiaryEntry, useUpdateDiaryEntry, useUploadDiaryPhotos } from "@/features/diary/hooks/useDiary";
import { cn } from "@/shared/lib/utils";

interface PendingPhoto {
  id: string;
  file: File;
  previewUrl: string;
}

export interface DiaryEntryInitialDraft {
  title?: string;
  date?: string;
  time?: string;
  place_name?: string;
  category?: string;
  description?: string;
  mood?: string;
  lat?: number | null;
  lon?: number | null;
  is_completed_activity?: boolean;
}

interface DiaryEntryFormModalProps {
  open: boolean;
  tripId: string;
  defaultDate: string;
  entryToEdit?: DiaryEntry | null;
  initialDraft?: DiaryEntryInitialDraft | null;
  onClose: () => void;
  onSaved?: (msg: string) => void;
}

function normalizeTimeForInput(raw?: string): string {
  if (!raw) return "";
  const trimmed = raw.trim();
  if (/^\d{2}:\d{2}$/.test(trimmed)) return trimmed;
  const m = trimmed.match(/^(\d{1,2}):(\d{2})\s*(AM|PM)$/i);
  if (!m) return "";
  let hr = parseInt(m[1] ?? "0", 10);
  const mn = m[2] ?? "00";
  const mer = (m[3] ?? "").toUpperCase();
  if (mer === "PM" && hr < 12) hr += 12;
  if (mer === "AM" && hr === 12) hr = 0;
  return `${String(hr).padStart(2, "0")}:${mn}`;
}

export function DiaryEntryFormModal({
  open,
  tripId,
  defaultDate,
  entryToEdit,
  initialDraft,
  onClose,
  onSaved,
}: DiaryEntryFormModalProps) {
  const isEditing = Boolean(entryToEdit);

  const [title, setTitle] = useState("");
  const [date, setDate] = useState(defaultDate);
  const [time, setTime] = useState("");
  const [placeName, setPlaceName] = useState("");
  const [category, setCategory] = useState<string>("Sightseeing");
  const [description, setDescription] = useState("");
  const [rating, setRating] = useState<number | null>(null);
  const [mood, setMood] = useState<string | null>(null);
  const [lat, setLat] = useState<number | null>(null);
  const [lon, setLon] = useState<number | null>(null);
  const [isCompletedActivity, setIsCompletedActivity] = useState<boolean>(false);
  const [existingPhotos, setExistingPhotos] = useState<DiaryPhoto[]>([]);
  const [pendingPhotos, setPendingPhotos] = useState<PendingPhoto[]>([]);
  const [formError, setFormError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const createMutation = useCreateDiaryEntry(tripId);
  const updateMutation = useUpdateDiaryEntry(tripId);
  const uploadMutation = useUploadDiaryPhotos(tripId);

  useEffect(() => {
    if (!open) return;
    setFormError(null);

    if (entryToEdit) {
      setTitle(entryToEdit.title || "");
      setDate(entryToEdit.date || defaultDate);
      setTime(normalizeTimeForInput(entryToEdit.time) || entryToEdit.time || "");
      setPlaceName(entryToEdit.place_name || "");
      setCategory(
        DIARY_CATEGORIES.includes(entryToEdit.category as (typeof DIARY_CATEGORIES)[number])
          ? entryToEdit.category
          : "Other"
      );
      setDescription(entryToEdit.description || "");
      setRating(entryToEdit.rating ?? null);
      setMood(entryToEdit.mood ?? null);
      setLat(entryToEdit.lat ?? null);
      setLon(entryToEdit.lon ?? null);
      setIsCompletedActivity(Boolean(entryToEdit.is_completed_activity));
      setExistingPhotos(entryToEdit.photos || []);
    } else if (initialDraft) {
      setTitle(initialDraft.title || "");
      setDate(initialDraft.date || defaultDate);
      setTime(normalizeTimeForInput(initialDraft.time));
      setPlaceName(initialDraft.place_name || "");
      setCategory(
        initialDraft.category && DIARY_CATEGORIES.includes(initialDraft.category as (typeof DIARY_CATEGORIES)[number])
          ? initialDraft.category
          : "Sightseeing"
      );
      setDescription(initialDraft.description || "");
      setRating(null);
      setMood(initialDraft.mood ?? null);
      setLat(initialDraft.lat ?? null);
      setLon(initialDraft.lon ?? null);
      setIsCompletedActivity(Boolean(initialDraft.is_completed_activity));
      setExistingPhotos([]);
    } else {
      setTitle("");
      setDate(defaultDate);
      setTime("");
      setPlaceName("");
      setCategory("Sightseeing");
      setDescription("");
      setRating(null);
      setMood(null);
      setLat(null);
      setLon(null);
      setIsCompletedActivity(false);
      setExistingPhotos([]);
    }

    setPendingPhotos((prev) => {
      prev.forEach((p) => URL.revokeObjectURL(p.previewUrl));
      return [];
    });
  }, [open, entryToEdit, initialDraft, defaultDate]);

  useEffect(() => {
    return () => {
      pendingPhotos.forEach((p) => URL.revokeObjectURL(p.previewUrl));
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (!open) return null;

  const isBusy =
    uploadMutation.isPending || createMutation.isPending || updateMutation.isPending;

  const handleFilePick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    if (files.length === 0) return;

    const accepted: PendingPhoto[] = [];
    for (const file of files) {
      if (!file.type.startsWith("image/")) {
        setFormError(`"${file.name}" is not a supported image format.`);
        continue;
      }
      if (file.size > 8 * 1024 * 1024) {
        setFormError(`"${file.name}" exceeds the 8 MB limit.`);
        continue;
      }
      accepted.push({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        file,
        previewUrl: URL.createObjectURL(file),
      });
    }

    setPendingPhotos((prev) => [...prev, ...accepted].slice(0, 10));
    e.target.value = "";
  };

  const removePendingPhoto = (id: string) => {
    setPendingPhotos((prev) => {
      const target = prev.find((p) => p.id === id);
      if (target) URL.revokeObjectURL(target.previewUrl);
      return prev.filter((p) => p.id !== id);
    });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!title.trim()) {
      setFormError("Please enter a title for your diary entry.");
      return;
    }
    if (!date.trim()) {
      setFormError("Please select the travel date.");
      return;
    }

    try {
      let uploadedRecords: DiaryPhoto[] = [];
      if (pendingPhotos.length > 0) {
        uploadedRecords = await uploadMutation.mutateAsync(pendingPhotos.map((p) => p.file));
      }

      const finalPhotos = [...existingPhotos, ...uploadedRecords];

      if (entryToEdit) {
        await updateMutation.mutateAsync({
          entryId: entryToEdit.id,
          updates: {
            title: title.trim(),
            date,
            time: time.trim(),
            place_name: placeName.trim() || null,
            category,
            description: description.trim(),
            photos: finalPhotos,
            rating,
            clear_rating: rating === null,
            mood,
            lat,
            lon,
            is_completed_activity: isCompletedActivity,
          },
        });
        onSaved?.("Diary entry updated.");
      } else {
        await createMutation.mutateAsync({
          title: title.trim(),
          date,
          time: time.trim(),
          place_name: placeName.trim() || null,
          category,
          description: description.trim(),
          photos: finalPhotos,
          rating,
          mood,
          lat,
          lon,
          is_completed_activity: isCompletedActivity,
        });
        onSaved?.("Diary entry saved.");
      }

      pendingPhotos.forEach((p) => URL.revokeObjectURL(p.previewUrl));
      setPendingPhotos([]);
      onClose();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Could not save diary entry.");
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 p-3 backdrop-blur-[1px] sm:p-4">
      <div className="flex max-h-[92vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
        {/* Modal Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div>
            <h2 className="text-base font-bold text-slate-900">
              {isEditing ? "Edit Diary Entry" : "New Travel Diary Entry"}
            </h2>
            <p className="text-xs text-slate-500">
              Record a place, personal note, rating, and travel photos.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isBusy}
            aria-label="Close modal"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form Body */}
        <form onSubmit={handleSubmit} className="flex-1 space-y-4 overflow-y-auto p-5">
          {formError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-700">
              {formError}
            </div>
          )}

          {/* Title */}
          <div>
            <label className="mb-1 block text-xs font-semibold text-slate-700">
              Entry Title <span className="text-rose-500">*</span>
            </label>
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g., Sunset walk along Rushikonda Beach"
              className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2 text-sm text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
            />
          </div>

          {/* Date & Time */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 flex items-center gap-1 text-xs font-semibold text-slate-700">
                <Calendar className="h-3.5 w-3.5 text-emerald-600" />
                <span>Travel Date</span>
                <span className="text-rose-500">*</span>
              </label>
              <input
                type="date"
                value={date}
                onChange={(e) => setDate(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2 text-sm text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1 flex items-center gap-1 text-xs font-semibold text-slate-700">
                <Clock className="h-3.5 w-3.5 text-emerald-600" />
                <span>Time</span>
              </label>
              <input
                type="time"
                value={time}
                onChange={(e) => setTime(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2 text-sm text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
              />
            </div>
          </div>

          {/* Place & Category */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 flex items-center gap-1 text-xs font-semibold text-slate-700">
                <MapPin className="h-3.5 w-3.5 text-emerald-600" />
                <span>Place Name (optional)</span>
              </label>
              <input
                type="text"
                value={placeName}
                onChange={(e) => setPlaceName(e.target.value)}
                placeholder="e.g., Simhachalam Temple"
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2 text-sm text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1 flex items-center gap-1 text-xs font-semibold text-slate-700">
                <Tag className="h-3.5 w-3.5 text-emerald-600" />
                <span>Activity Category</span>
              </label>
              <select
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2 text-sm text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
              >
                {DIARY_CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Description */}
          <div>
            <label className="mb-1 block text-xs font-semibold text-slate-700">
              Description / Personal Notes
            </label>
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={4}
              placeholder="Write what happened, highlights, food you tried, or memorable moments..."
              className="w-full resize-none rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-900 focus:border-emerald-500 focus:bg-white focus:outline-none"
            />
          </div>

          {/* Optional Rating */}
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-700">Rating (optional)</span>
              {rating !== null && (
                <button
                  type="button"
                  onClick={() => setRating(null)}
                  className="text-[11px] font-medium text-slate-500 hover:text-slate-800"
                >
                  Clear rating
                </button>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {[1, 2, 3, 4, 5].map((star) => (
                <button
                  key={star}
                  type="button"
                  onClick={() => setRating(star)}
                  aria-label={`Rate ${star} stars`}
                  className="rounded-lg p-1 transition hover:bg-amber-50"
                >
                  <Star
                    className={cn(
                      "h-6 w-6 transition",
                      rating !== null && star <= rating
                        ? "fill-amber-400 text-amber-400"
                        : "text-slate-300"
                    )}
                  />
                </button>
              ))}
              {rating !== null && (
                <span className="ml-2 text-xs font-semibold text-slate-600">{rating}/5</span>
              )}
            </div>
          </div>

          {/* Mood & Completed Activity Tag */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700">Mood (optional)</span>
                {mood && (
                  <button
                    type="button"
                    onClick={() => setMood(null)}
                    className="text-[11px] font-medium text-slate-500 hover:text-slate-800"
                  >
                    Clear
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {DIARY_MOODS.map((option) => (
                  <button
                    key={option}
                    type="button"
                    onClick={() => setMood((prev) => (prev === option ? null : option))}
                    className={cn(
                      "rounded-full border px-2.5 py-1 text-[11px] font-medium transition",
                      mood === option
                        ? "border-indigo-300 bg-indigo-50 text-indigo-700"
                        : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                    )}
                  >
                    {option}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-end">
              <label className="flex w-full cursor-pointer items-center gap-2 rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2.5 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={isCompletedActivity}
                  onChange={(e) => setIsCompletedActivity(e.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
                />
                <span>Mark planned itinerary activity as completed</span>
              </label>
            </div>
          </div>

          {/* Photos */}
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-700">Photos</span>
              <span className="text-[11px] text-slate-400">JPEG, PNG, WebP, GIF (max 8 MB)</span>
            </div>

            <div className="grid grid-cols-3 gap-2.5 sm:grid-cols-4">
              {existingPhotos.map((photo, idx) => {
                const resolved = resolveBackendAssetUrl(photo.url);
                return (
                  <div
                    key={`existing-${idx}`}
                    className="group relative aspect-square overflow-hidden rounded-xl border border-slate-200 bg-slate-100"
                  >
                    {resolved && (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={resolved} alt="Diary photo" className="h-full w-full object-cover" />
                    )}
                    <button
                      type="button"
                      onClick={() =>
                        setExistingPhotos((prev) => prev.filter((_, i) => i !== idx))
                      }
                      aria-label="Remove photo"
                      className="absolute right-1.5 top-1.5 rounded-full bg-slate-900/75 p-1 text-white transition hover:bg-rose-600"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                );
              })}

              {pendingPhotos.map((p) => (
                <div
                  key={p.id}
                  className="group relative aspect-square overflow-hidden rounded-xl border border-emerald-300 bg-slate-100"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={p.previewUrl} alt="Upload preview" className="h-full w-full object-cover" />
                  <span className="absolute bottom-1 left-1 rounded bg-emerald-600/90 px-1.5 py-0.5 text-[9px] font-semibold text-white">
                    New
                  </span>
                  <button
                    type="button"
                    onClick={() => removePendingPhoto(p.id)}
                    aria-label="Remove pending photo"
                    className="absolute right-1.5 top-1.5 rounded-full bg-slate-900/75 p-1 text-white transition hover:bg-rose-600"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}

              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="flex aspect-square flex-col items-center justify-center gap-1.5 rounded-xl border-2 border-dashed border-slate-200 text-slate-500 transition hover:border-emerald-500 hover:bg-emerald-50/50 hover:text-emerald-700"
              >
                <ImagePlus className="h-5 w-5" />
                <span className="text-[11px] font-semibold">Add Photos</span>
              </button>
            </div>

            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="image/jpeg,image/png,image/webp,image/gif"
              onChange={handleFilePick}
              className="hidden"
            />
          </div>

          {/* Actions */}
          <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-4">
            <button
              type="button"
              onClick={onClose}
              disabled={isBusy}
              className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isBusy}
              className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700 disabled:opacity-60"
            >
              {isBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <span>{isEditing ? "Save Changes" : "Save Entry"}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
