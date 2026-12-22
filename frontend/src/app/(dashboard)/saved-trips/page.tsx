"use client";

import {
  Bookmark,
  Calendar,
  Compass,
  Copy,
  Download,
  MapPin,
  MapPinned,
  MessageCircle,
  Navigation,
  Search,
  Trash2,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import {
  deriveTripStatus,
  extractTripCoverImage,
  getTodayIsoLocal,
} from "@/features/dashboard/lib/dashboardHelpers";
import { ItineraryView } from "@/features/itinerary/components/ItineraryView";
import { tripApi } from "@/features/itinerary/data/tripApi";
import type { Trip } from "@/features/itinerary/domain/types";
import {
  useDeleteTrip,
  useDuplicateTrip,
  useSetTripSaved,
  useTrips,
} from "@/features/itinerary/hooks/useTrips";
import { Button } from "@/shared/components/ui/button";
import { PageHeader } from "@/shared/components/ui/page-header";

type FilterTab = "all" | "bookmarked" | "upcoming" | "ongoing" | "completed";
type SortOption = "recent" | "date" | "budget";

export default function SavedTripsPage() {
  const { data: allTrips = [], isLoading, isError, refetch } = useTrips(false);
  const deleteTrip = useDeleteTrip();
  const duplicateTrip = useDuplicateTrip();
  const setTripSaved = useSetTripSaved();

  const [filterTab, setFilterTab] = useState<FilterTab>("all");
  const [sortBy, setSortBy] = useState<SortOption>("recent");
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedTrip, setSelectedTrip] = useState<Trip | null>(null);
  const [confirmDeleteTrip, setConfirmDeleteTrip] = useState<Trip | null>(null);
  const [exportingPdf, setExportingPdf] = useState(false);

  const todayIso = getTodayIsoLocal();

  useEffect(() => {
    if (typeof window === "undefined" || allTrips.length === 0) return;
    const requestedId = new URLSearchParams(window.location.search).get("tripId");
    if (requestedId) {
      const match = allTrips.find((t) => t.id === requestedId);
      if (match) {
        setSelectedTrip(match);
        return;
      }
    }
    if (!selectedTrip && allTrips[0]) {
      setSelectedTrip(allTrips[0]);
    }
  }, [allTrips, selectedTrip]);

  const filteredTrips = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = allTrips.filter((t) => {
      const timelineStatus = deriveTripStatus(t, todayIso);
      if (filterTab === "bookmarked" && !t.isSaved) return false;
      if (filterTab === "upcoming" && timelineStatus !== "Upcoming") return false;
      if (filterTab === "ongoing" && timelineStatus !== "Active") return false;
      if (filterTab === "completed" && timelineStatus !== "Completed") return false;
      if (q && !t.destination.toLowerCase().includes(q) && !t.travelStyle.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });

    if (sortBy === "date") {
      return [...list].sort((a, b) => a.startDate.localeCompare(b.startDate));
    }
    if (sortBy === "budget") {
      return [...list].sort((a, b) => b.budget - a.budget);
    }
    return list;
  }, [allTrips, filterTab, searchQuery, sortBy, todayIso]);

  const activeSelected = useMemo(
    () => (selectedTrip ? allTrips.find((t) => t.id === selectedTrip.id) ?? selectedTrip : null),
    [allTrips, selectedTrip]
  );

  const handleExportPdf = async (trip: Trip) => {
    setExportingPdf(true);
    try {
      await tripApi.downloadPdf(trip.id, trip.destination);
    } finally {
      setExportingPdf(false);
    }
  };

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
      <PageHeader
        title="Saved & Generated Trips"
        subtitle="Filter, manage, export, or continue editing your AI itineraries."
        icon={<MapPinned className="h-6 w-6 text-brand-600" aria-hidden="true" />}
        actions={
          <Link href="/trip-planner">
            <Button size="sm" className="gap-1.5">
              <Compass className="h-4 w-4" aria-hidden="true" />
              Plan New Trip
            </Button>
          </Link>
        }
      />

      {/* Search, Filters & Sort */}
      <div className="mt-6 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap gap-1.5 rounded-xl border border-ink-100 bg-white p-1 dark:border-ink-700 dark:bg-ink-800">
          {(
            [
              { id: "all", label: "All" },
              { id: "bookmarked", label: "Bookmarked" },
              { id: "upcoming", label: "Upcoming" },
              { id: "ongoing", label: "Ongoing" },
              { id: "completed", label: "Completed" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setFilterTab(tab.id)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                filterTab === tab.id
                  ? "bg-brand-500 text-white"
                  : "text-ink-500 hover:text-ink-900 dark:text-ink-300"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 sm:w-56">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-400" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search destination…"
              className="h-9 w-full rounded-xl border border-ink-100 bg-white pl-9 pr-3 text-xs text-ink-900 outline-none focus:border-brand-500 dark:border-ink-700 dark:bg-ink-800 dark:text-white"
            />
          </div>

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as SortOption)}
            aria-label="Sort trips"
            className="h-9 rounded-xl border border-ink-100 bg-white px-3 text-xs font-medium text-ink-700 outline-none focus:border-brand-500 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-200"
          >
            <option value="recent">Sort: Recently created</option>
            <option value="date">Sort: Start date</option>
            <option value="budget">Sort: Budget (high to low)</option>
          </select>
        </div>
      </div>

      {isError && (
        <div className="mt-6 flex items-center justify-between rounded-2xl border border-sunset-500/30 bg-sunset-50 p-4 text-sm text-sunset-600">
          <span>Could not load your trips.</span>
          <Button variant="outline" size="sm" onClick={() => void refetch()}>
            Retry
          </Button>
        </div>
      )}

      <div className="mt-6 grid gap-8 lg:grid-cols-[340px_1fr]">
        {/* Left List */}
        <div className="flex flex-col gap-3">
          {isLoading && (
            <div className="space-y-3">
              {[1, 2, 3].map((i) => (
                <div
                  key={i}
                  className="h-28 animate-pulse rounded-2xl border border-ink-100 bg-white dark:border-ink-700 dark:bg-ink-800"
                />
              ))}
            </div>
          )}

          {!isLoading && filteredTrips.length === 0 && (
            <div className="rounded-2xl border border-dashed border-ink-200 bg-white p-6 text-center dark:border-ink-700 dark:bg-ink-800/60">
              <p className="text-sm font-medium text-ink-700 dark:text-ink-200">No matching trips</p>
              <p className="mt-1 text-xs text-ink-400">
                Try another filter or generate a new itinerary in the AI Trip Planner.
              </p>
            </div>
          )}

          {filteredTrips.map((trip) => {
            const cover = resolveBackendAssetUrl(extractTripCoverImage(trip));
            const activityCount = (trip.days ?? []).reduce(
              (acc, d) => acc + (d.activities?.length ?? 0),
              0
            );
            const isSelected = activeSelected?.id === trip.id;

            return (
              <div
                key={trip.id}
                onClick={() => setSelectedTrip(trip)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") setSelectedTrip(trip);
                }}
                className={`group cursor-pointer overflow-hidden rounded-2xl border transition-all ${
                  isSelected
                    ? "border-brand-500 bg-brand-50/40 shadow-md dark:bg-brand-900/20"
                    : "border-ink-100 bg-white hover:border-brand-300 dark:border-ink-700 dark:bg-ink-800"
                }`}
              >
                <div className="flex gap-3 p-3.5">
                  <div className="relative h-20 w-20 shrink-0 overflow-hidden rounded-xl bg-brand-900">
                    {cover ? (
                      <img src={cover} alt={trip.destination} loading="lazy" className="h-full w-full object-cover" />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-brand-300">
                        <MapPin className="h-5 w-5" />
                      </div>
                    )}
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <p className="truncate font-display text-sm font-semibold text-ink-900 dark:text-white">
                        {trip.destination}
                      </p>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setTripSaved.mutate({ tripId: trip.id, isSaved: !trip.isSaved });
                        }}
                        aria-label={trip.isSaved ? "Remove bookmark" : "Bookmark trip"}
                        className="shrink-0 rounded-md p-1 text-ink-400 hover:bg-brand-50 hover:text-brand-600"
                      >
                        <Bookmark
                          className={`h-4 w-4 ${trip.isSaved ? "fill-brand-500 text-brand-500" : ""}`}
                        />
                      </button>
                    </div>

                    <p className="mt-0.5 flex items-center gap-1 text-[11px] text-ink-400">
                      <Calendar className="h-3 w-3" />
                      {trip.startDate} — {trip.endDate}
                    </p>

                    <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-ink-500 dark:text-ink-300">
                      <span className="rounded-md bg-ink-50 px-1.5 py-0.5 font-medium dark:bg-ink-900">
                        {trip.days.length}d · {activityCount} stops
                      </span>
                      <span className="capitalize">{trip.travelStyle}</span>
                      <span className="font-semibold text-brand-700 dark:text-brand-300">
                        {trip.budget.toLocaleString()} {trip.currency}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Right Detail Panel */}
        <div>
          {activeSelected ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-ink-100 bg-white p-3.5 shadow-sm dark:border-ink-700 dark:bg-ink-800">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href={`/chat?tripId=${encodeURIComponent(activeSelected.id)}`}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-brand-500 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-600"
                  >
                    <MessageCircle className="h-3.5 w-3.5" />
                    Continue in AI Chat
                  </Link>
                  <Link
                    href={`/trip-planner?destination=${encodeURIComponent(activeSelected.destination)}`}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-ink-200 px-3 py-1.5 text-xs font-medium text-ink-700 hover:bg-ink-50 dark:border-ink-700 dark:text-ink-200"
                  >
                    <Compass className="h-3.5 w-3.5" />
                    Open in Planner
                  </Link>
                  <Link
                    href={`/navigation?destination=${encodeURIComponent(activeSelected.destination)}`}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-ink-200 px-3 py-1.5 text-xs font-medium text-ink-700 hover:bg-ink-50 dark:border-ink-700 dark:text-ink-200"
                  >
                    <Navigation className="h-3.5 w-3.5" />
                    Navigation
                  </Link>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={duplicateTrip.isPending}
                    onClick={() =>
                      duplicateTrip.mutate(activeSelected.id, {
                        onSuccess: (cloned) => setSelectedTrip(cloned),
                      })
                    }
                    className="inline-flex items-center gap-1 rounded-xl border border-ink-200 px-2.5 py-1.5 text-xs font-medium text-ink-700 hover:bg-ink-50 dark:border-ink-700 dark:text-ink-200"
                  >
                    <Copy className="h-3.5 w-3.5" />
                    Duplicate
                  </button>
                  <button
                    type="button"
                    disabled={exportingPdf}
                    onClick={() => void handleExportPdf(activeSelected)}
                    className="inline-flex items-center gap-1 rounded-xl border border-ink-200 px-2.5 py-1.5 text-xs font-medium text-ink-700 hover:bg-ink-50 dark:border-ink-700 dark:text-ink-200"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {exportingPdf ? "Exporting…" : "Export PDF"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteTrip(activeSelected)}
                    aria-label="Delete trip"
                    className="inline-flex items-center gap-1 rounded-xl border border-sunset-500/30 px-2.5 py-1.5 text-xs font-medium text-sunset-600 hover:bg-sunset-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              <ItineraryView trip={activeSelected} />
            </div>
          ) : (
            <div className="flex min-h-[300px] flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-ink-100 p-8 text-center text-sm text-ink-400 dark:border-ink-700">
              <MapPinned className="h-8 w-8" />
              Select a trip to view its full itinerary and actions.
            </div>
          )}
        </div>
      </div>

      {/* Delete confirmation modal */}
      {confirmDeleteTrip && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink-900/50 p-4 backdrop-blur-xs">
          <div className="w-full max-w-sm rounded-2xl border border-ink-100 bg-white p-6 shadow-xl dark:border-ink-700 dark:bg-ink-800">
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              Delete this trip?
            </h2>
            <p className="mt-2 text-sm text-ink-500 dark:text-ink-300">
              This will permanently remove your <strong>{confirmDeleteTrip.destination}</strong>{" "}
              itinerary. This action cannot be undone.
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => setConfirmDeleteTrip(null)}>
                Cancel
              </Button>
              <Button
                size="sm"
                className="bg-sunset-600 hover:bg-sunset-500"
                isLoading={deleteTrip.isPending}
                onClick={() => {
                  const id = confirmDeleteTrip.id;
                  setConfirmDeleteTrip(null);
                  deleteTrip.mutate(id, {
                    onSuccess: () => {
                      if (activeSelected?.id === id) setSelectedTrip(null);
                    },
                  });
                }}
              >
                Delete Trip
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
