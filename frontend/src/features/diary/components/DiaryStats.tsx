import React from "react";
import { BookText, CalendarDays, Image as ImageIcon, MapPin } from "lucide-react";
import type { DiaryEntry, DiaryTripOption } from "../domain/types";

interface DiaryStatsProps {
  trip: DiaryTripOption;
  entries: DiaryEntry[];
}

export function DiaryStats({ trip, entries }: DiaryStatsProps) {
  const entryCount = entries.length;

  const uniquePlaces = new Set<string>();
  let totalPhotos = 0;
  entries.forEach((e) => {
    if (e.place_name && e.place_name.trim()) {
      uniquePlaces.add(e.place_name.trim().toLowerCase());
    }
    e.places_visited?.forEach((p) => {
      if (p && p.trim()) uniquePlaces.add(p.trim().toLowerCase());
    });
    totalPhotos += e.photos?.length || 0;
  });

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-emerald-700">
          <CalendarDays className="h-3.5 w-3.5" />
          <span>Destination &amp; Dates</span>
        </div>
        <p className="mt-1.5 truncate text-sm font-bold text-slate-900">{trip.destination}</p>
        <p className="mt-0.5 text-xs text-slate-500">
          {trip.start_date} → {trip.end_date}
        </p>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-500">
          <BookText className="h-3.5 w-3.5 text-emerald-600" />
          <span>Diary Entries</span>
        </div>
        <p className="mt-1.5 text-2xl font-bold text-slate-900">{entryCount}</p>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-500">
          <MapPin className="h-3.5 w-3.5 text-emerald-600" />
          <span>Places Visited</span>
        </div>
        <p className="mt-1.5 text-2xl font-bold text-slate-900">{uniquePlaces.size}</p>
      </div>

      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
        <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wide text-slate-500">
          <ImageIcon className="h-3.5 w-3.5 text-emerald-600" />
          <span>Photos Uploaded</span>
        </div>
        <p className="mt-1.5 text-2xl font-bold text-slate-900">{totalPhotos}</p>
      </div>
    </div>
  );
}
