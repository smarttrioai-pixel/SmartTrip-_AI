"use client";

import { MapPinned, MessageCircle, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { ItineraryView } from "@/features/itinerary/components/ItineraryView";
import type { Trip } from "@/features/itinerary/domain/types";
import { useDeleteTrip, useTrips } from "@/features/itinerary/hooks/useTrips";

export default function SavedTripsPage() {
  const [filterMode, setFilterMode] = useState<"saved" | "all">("saved");
  const { data: savedTrips, isLoading: savedLoading } = useTrips(true);
  const { data: allTrips, isLoading: allLoading } = useTrips(false);
  const deleteTrip = useDeleteTrip();
  const [selectedTrip, setSelectedTrip] = useState<Trip | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const requestedId = new URLSearchParams(window.location.search).get("tripId");
    if (!requestedId) return;

    const matchSaved = savedTrips?.find((t) => t.id === requestedId);
    if (matchSaved) {
      setFilterMode("saved");
      setSelectedTrip(matchSaved);
      return;
    }
    const matchAll = allTrips?.find((t) => t.id === requestedId);
    if (matchAll) {
      setFilterMode("all");
      setSelectedTrip(matchAll);
    }
  }, [savedTrips, allTrips]);

  const trips = filterMode === "saved" ? savedTrips : allTrips;
  const isLoading = filterMode === "saved" ? savedLoading : allLoading;

  return (
    <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ink-900 dark:text-white">
            Saved Trips
          </h1>
          <p className="mt-1 text-sm text-ink-400">
            View, manage, and continue editing your AI-generated itineraries.
          </p>
        </div>

        <div className="inline-flex rounded-xl border border-ink-100 bg-white p-1 dark:border-ink-700 dark:bg-ink-800">
          <button
            type="button"
            onClick={() => setFilterMode("saved")}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              filterMode === "saved"
                ? "bg-brand-500 text-white"
                : "text-ink-500 hover:text-ink-900 dark:text-ink-300"
            }`}
          >
            Bookmarked ({savedTrips?.length ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setFilterMode("all")}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              filterMode === "all"
                ? "bg-brand-500 text-white"
                : "text-ink-500 hover:text-ink-900 dark:text-ink-300"
            }`}
          >
            All Trips ({allTrips?.length ?? 0})
          </button>
        </div>
      </div>

      <div className="mt-8 grid gap-8 lg:grid-cols-[300px_1fr]">
        <div className="flex flex-col gap-3">
          {isLoading && <p className="text-sm text-ink-400">Loading…</p>}
          {!isLoading && (trips?.length ?? 0) === 0 && (
            <p className="rounded-2xl border border-dashed border-ink-100 p-6 text-center text-sm text-ink-400 dark:border-ink-700">
              {filterMode === "saved"
                ? "No bookmarked trips yet. Switch to All Trips or bookmark one in the Trip Planner."
                : "No trips yet. Create one in the AI Trip Planner."}
            </p>
          )}
          {trips?.map((trip) => (
            <button
              key={trip.id}
              onClick={() => setSelectedTrip(trip)}
              className={`flex items-center justify-between gap-2 rounded-xl border p-4 text-left transition-colors ${
                selectedTrip?.id === trip.id
                  ? "border-brand-500 bg-brand-50 dark:bg-brand-900/20"
                  : "border-ink-100 bg-white hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-800 dark:hover:bg-ink-800/60"
              }`}
            >
              <div className="min-w-0">
                <p className="truncate font-medium text-ink-900 dark:text-white">
                  {trip.destination}
                </p>
                <p className="text-xs text-ink-400">
                  {trip.startDate} — {trip.endDate}
                </p>
              </div>
              <span
                role="button"
                tabIndex={0}
                onClick={(e) => {
                  e.stopPropagation();
                  deleteTrip.mutate(trip.id);
                  if (selectedTrip?.id === trip.id) setSelectedTrip(null);
                }}
                className="shrink-0 rounded-lg p-1.5 text-ink-400 hover:bg-sunset-50 hover:text-sunset-600"
                aria-label={`Delete trip to ${trip.destination}`}
              >
                <Trash2 className="h-4 w-4" />
              </span>
            </button>
          ))}
        </div>

        <div>
          {selectedTrip ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-ink-100 bg-white px-4 py-3 dark:border-ink-700 dark:bg-ink-800">
                <span className="text-xs font-medium text-ink-500 dark:text-ink-300">
                  Want to modify stops or adjust pacing?
                </span>
                <Link
                  href={`/chat?tripId=${encodeURIComponent(selectedTrip.id)}`}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-700 hover:bg-brand-100 dark:bg-brand-900/40 dark:text-brand-300"
                >
                  <MessageCircle className="h-3.5 w-3.5" aria-hidden="true" />
                  Continue editing in AI Chat
                </Link>
              </div>
              <ItineraryView trip={selectedTrip} />
            </div>
          ) : (
            <div className="flex min-h-[300px] flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-ink-100 p-8 text-center text-sm text-ink-400 dark:border-ink-700">
              <MapPinned className="h-8 w-8" />
              Select a trip to view its itinerary.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
