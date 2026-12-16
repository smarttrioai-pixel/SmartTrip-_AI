"use client";

import React, { useEffect } from "react";
import Link from "next/link";
import {
  BookmarkCheck,
  Calendar,
  Compass,
  ExternalLink,
  MapPin,
  Sparkles,
  Wallet,
  X,
} from "lucide-react";
import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import type { Trip } from "@/features/itinerary/domain/types";

interface TripDetailsDrawerProps {
  open: boolean;
  trip: Trip | null;
  onClose: () => void;
  onQuickPrompt: (prompt: string) => void;
}

export function TripDetailsDrawer({
  open,
  trip,
  onClose,
  onQuickPrompt,
}: TripDetailsDrawerProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open || !trip) return null;

  const firstImageRaw = trip.days
    .flatMap((d) => d.activities)
    .find((a) => a.placeEnrichment?.imageUrl)?.placeEnrichment?.imageUrl;
  const heroImageUrl = resolveBackendAssetUrl(firstImageRaw);

  const numDays = trip.days.length;
  const displayCost =
    trip.estimatedTotalCost !== undefined && trip.estimatedTotalCost !== null
      ? `${trip.currency} ${Math.round(trip.estimatedTotalCost).toLocaleString()}`
      : `${trip.currency} ${Math.round(trip.budget).toLocaleString()}`;

  const quickActions = [
    { label: "Full Day-by-Day Summary", prompt: "Show my complete itinerary with timings." },
    { label: "Check Opening Hours", prompt: "Which places have limited opening hours or could be closed during my travel dates?" },
    { label: "Reduce Budget", prompt: "Suggest ways to reduce my trip budget while keeping key highlights." },
  ];

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      {/* Backdrop */}
      <div
        onClick={onClose}
        className="fixed inset-0 bg-slate-900/35 backdrop-blur-[1px] transition-opacity"
        aria-hidden="true"
      />

      {/* Drawer / Sheet */}
      <aside className="relative z-10 flex h-full w-full flex-col border-l border-slate-200 bg-white shadow-2xl sm:w-[390px]">
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
          <div className="flex items-center gap-2">
            <Compass className="h-4 w-4 text-emerald-600" />
            <h2 className="text-sm font-bold text-slate-900">Trip Details</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close trip details"
            className="rounded-lg p-1.5 text-slate-500 transition hover:bg-slate-100 hover:text-slate-900"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          {/* Hero Image / Header */}
          <div className="overflow-hidden rounded-2xl border border-slate-200 bg-slate-50">
            {heroImageUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={heroImageUrl}
                alt={trip.destination}
                className="h-36 w-full object-cover"
              />
            ) : (
              <div className="flex h-24 items-center justify-center bg-gradient-to-br from-emerald-50 to-teal-50 text-emerald-700">
                <MapPin className="h-7 w-7" />
              </div>
            )}

            <div className="p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-base font-bold text-slate-900">{trip.destination}</h3>
                  <p className="mt-0.5 text-xs capitalize text-slate-500">
                    {trip.travelStyle} travel style
                  </p>
                </div>
                {trip.isSaved && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                    <BookmarkCheck className="h-3 w-3" />
                    Saved
                  </span>
                )}
              </div>

              <div className="mt-3 grid grid-cols-2 gap-2 text-xs">
                <div className="flex items-center gap-1.5 rounded-xl bg-white px-2.5 py-2 text-slate-700 shadow-2xs">
                  <Calendar className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                  <span className="truncate">
                    {trip.startDate} → {trip.endDate}
                  </span>
                </div>
                <div className="flex items-center gap-1.5 rounded-xl bg-white px-2.5 py-2 text-slate-700 shadow-2xs">
                  <Compass className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                  <span>
                    {numDays} {numDays === 1 ? "Day" : "Days"}
                  </span>
                </div>
                <div className="col-span-2 flex items-center justify-between rounded-xl bg-white px-2.5 py-2 text-slate-700 shadow-2xs">
                  <span className="inline-flex items-center gap-1.5">
                    <Wallet className="h-3.5 w-3.5 text-emerald-600" />
                    <span>Estimated Cost</span>
                  </span>
                  <span className="font-bold text-slate-900">
                    {displayCost}
                    {trip.costEstimateStatus === "approximate" ? " (approx.)" : ""}
                  </span>
                </div>
              </div>
            </div>
          </div>

          <Link
            href={`/trip-planner?tripId=${encodeURIComponent(trip.id)}`}
            className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700"
          >
            <span>View Full Trip in Planner</span>
            <ExternalLink className="h-3.5 w-3.5" />
          </Link>

          {/* Quick Actions */}
          <div className="space-y-2">
            <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Quick Actions
            </p>
            <div className="space-y-1.5">
              {quickActions.map((qa) => (
                <button
                  key={qa.label}
                  type="button"
                  onClick={() => {
                    onQuickPrompt(qa.prompt);
                    onClose();
                  }}
                  className="flex w-full items-center gap-2 rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-2 text-left text-xs font-medium text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50/60 hover:text-emerald-900"
                >
                  <Sparkles className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                  <span>{qa.label}</span>
                </button>
              ))}
            </div>
          </div>

          {/* Day-wise Snapshot */}
          <div className="space-y-2">
            <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
              Itinerary Overview ({numDays} days)
            </p>
            <div className="space-y-2">
              {trip.days.map((day) => (
                <div
                  key={day.dayNumber}
                  className="rounded-xl border border-slate-200 bg-white p-3"
                >
                  <p className="text-xs font-bold text-slate-900">
                    Day {day.dayNumber}: {day.title || trip.destination}
                  </p>
                  <ul className="mt-1.5 space-y-1 text-[11px] text-slate-600">
                    {day.activities.map((act, idx) => (
                      <li key={act.id || idx} className="flex items-center justify-between gap-2">
                        <span className="truncate">
                          <span className="font-semibold text-emerald-700">{act.time}</span> · {act.title}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        </div>
      </aside>
    </div>
  );
}
