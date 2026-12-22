"use client";

import React from "react";
import { CheckCircle2, Clock, Edit3, MapPin, Smile, Star, Trash2 } from "lucide-react";

import type { DiaryEntry as DiaryEntryType } from "../domain/types";
import { DiaryPhotoGrid } from "./DiaryPhotoGrid";

interface DiaryEntryProps {
  entry: DiaryEntryType;
  onEdit: (entry: DiaryEntryType) => void;
  onDelete: (entry: DiaryEntryType) => void;
}

export function DiaryEntry({ entry, onEdit, onDelete }: DiaryEntryProps) {
  const displayPlace =
    entry.place_name || (entry.places_visited && entry.places_visited[0]) || null;
  const displayDescription =
    entry.description || (entry.notes && entry.notes.join("\n")) || "";

  return (
    <article className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs transition hover:border-emerald-200 sm:p-5">
      {/* Top Row: Time, Category, Actions */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {entry.time && (
            <span className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2 py-0.5 text-xs font-semibold text-emerald-800">
              <Clock className="h-3 w-3" />
              {entry.time}
            </span>
          )}
          <span className="rounded-lg bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
            {entry.category || "Other"}
          </span>
          {entry.mood && (
            <span className="inline-flex items-center gap-1 rounded-lg bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-700">
              <Smile className="h-3 w-3" />
              {entry.mood}
            </span>
          )}
          {entry.is_completed_activity && (
            <span className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">
              <CheckCircle2 className="h-3 w-3" />
              Completed
            </span>
          )}
          {entry.rating !== null && entry.rating !== undefined && (
            <span className="inline-flex items-center gap-1 rounded-lg bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-800">
              <Star className="h-3 w-3 fill-amber-400 text-amber-400" />
              {entry.rating}/5
            </span>
          )}
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => onEdit(entry)}
            aria-label={`Edit ${entry.title}`}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 transition hover:bg-slate-50 hover:text-emerald-700"
          >
            <Edit3 className="h-3.5 w-3.5" />
            <span>Edit</span>
          </button>
          <button
            type="button"
            onClick={() => onDelete(entry)}
            aria-label={`Delete ${entry.title}`}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700"
          >
            <Trash2 className="h-3.5 w-3.5" />
            <span>Delete</span>
          </button>
        </div>
      </div>

      {/* Entry Title & Place */}
      <h3 className="mt-2.5 text-base font-bold text-slate-900">{entry.title}</h3>
      {displayPlace && (
        <p className="mt-1 flex items-center gap-1 text-xs font-medium text-slate-500">
          <MapPin className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
          <span>{displayPlace}</span>
        </p>
      )}

      {/* Personal Description */}
      {displayDescription && (
        <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
          {displayDescription}
        </p>
      )}

      {/* Uploaded Photos */}
      {entry.photos && entry.photos.length > 0 && (
        <div className="mt-4">
          <DiaryPhotoGrid photos={entry.photos} />
        </div>
      )}

      {/* Legacy AI Story if present */}
      {entry.ai_story && (
        <div className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50/40 p-3 text-xs italic leading-relaxed text-slate-700">
          {entry.ai_story}
        </div>
      )}
    </article>
  );
}
