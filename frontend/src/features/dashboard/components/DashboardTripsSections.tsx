"use client";

import {
  ArrowRight,
  Calendar,
  Compass,
  MapPin,
  MessageCircle,
  Users,
  Wallet,
} from "lucide-react";
import Link from "next/link";

import {
  deriveTripStatus,
  extractTripCoverImage,
  extractTripTravelers,
  getTodayIsoLocal,
  type TripTimelineStatus,
} from "@/features/dashboard/lib/dashboardHelpers";
import type { Trip } from "@/features/itinerary/domain/types";
import { Button } from "@/shared/components/ui/button";

const STATUS_BADGE_CLASSES: Record<TripTimelineStatus, string> = {
  Active: "bg-brand-500 text-white",
  Upcoming: "bg-sky-50 text-sky-700 dark:bg-sky-900/40 dark:text-sky-300",
  Completed: "bg-ink-100 text-ink-600 dark:bg-ink-700 dark:text-ink-300",
};

export function DashboardTripsSections({
  trips,
  isLoading,
  isError,
  onRetry,
}: {
  trips?: Trip[];
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  const todayIso = getTodayIsoLocal();
  const recentTrips = (trips ?? []).slice(0, 3);
  const upcomingTrips = (trips ?? [])
    .filter((t) => deriveTripStatus(t, todayIso) !== "Completed")
    .sort((a, b) => a.startDate.localeCompare(b.startDate))
    .slice(0, 4);

  return (
    <div className="space-y-8">
      {/* Continue Your Trips */}
      <section aria-label="Continue your trips">
        <div className="mb-3 flex items-center justify-between">
          <div>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              Continue Your Trips
            </h2>
            <p className="text-xs text-ink-400">
              Open an itinerary to review stops or refine plans with AI Chat.
            </p>
          </div>
          <Link
            href="/saved-trips"
            className="text-xs font-semibold text-brand-600 hover:underline dark:text-brand-300"
          >
            View all trips →
          </Link>
        </div>

        {isLoading && (
          <div className="grid gap-4 md:grid-cols-3">
            {[1, 2, 3].map((idx) => (
              <div
                key={idx}
                className="h-64 animate-pulse rounded-2xl border border-ink-100 bg-white dark:border-ink-700 dark:bg-ink-800"
              />
            ))}
          </div>
        )}

        {!isLoading && isError && (
          <div className="flex flex-col items-center justify-between gap-3 rounded-2xl border border-ink-100 bg-white p-6 text-center dark:border-ink-700 dark:bg-ink-800 sm:flex-row sm:text-left">
            <div>
              <p className="text-sm font-medium text-ink-900 dark:text-white">
                Could not load your trips right now
              </p>
              <p className="mt-0.5 text-xs text-ink-400">
                Your session is active. Retry loading your Firestore trips.
              </p>
            </div>
            <Button variant="outline" size="sm" onClick={onRetry}>
              Retry
            </Button>
          </div>
        )}

        {!isLoading && !isError && recentTrips.length === 0 && (
          <div className="rounded-2xl border border-dashed border-ink-200 bg-white p-8 text-center dark:border-ink-700 dark:bg-ink-800/60">
            <Compass className="mx-auto mb-3 h-9 w-9 text-brand-500" aria-hidden="true" />
            <p className="font-display text-base font-semibold text-ink-900 dark:text-white">
              No trips planned yet
            </p>
            <p className="mx-auto mt-1 max-w-md text-xs text-ink-400">
              Start in the AI Trip Planner to generate a personalized itinerary with verified places
              and maps.
            </p>
            <Link href="/trip-planner" className="mt-4 inline-block">
              <Button size="sm" className="gap-1.5">
                <Compass className="h-4 w-4" aria-hidden="true" />
                Plan Your First Trip
              </Button>
            </Link>
          </div>
        )}

        {!isLoading && !isError && recentTrips.length > 0 && (
          <div className="grid gap-4 md:grid-cols-3">
            {recentTrips.map((trip) => {
              const status = deriveTripStatus(trip, todayIso);
              const coverUrl = extractTripCoverImage(trip);
              const travelers = extractTripTravelers(trip);
              const hasCost =
                trip.costEstimateStatus !== "unavailable" &&
                typeof trip.estimatedTotalCost === "number" &&
                Number.isFinite(trip.estimatedTotalCost) &&
                trip.estimatedTotalCost > 0;

              return (
                <article
                  key={trip.id}
                  className="group flex flex-col overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-card transition-all hover:-translate-y-0.5 hover:shadow-lg dark:border-ink-700 dark:bg-ink-800/80"
                >
                  <div className="relative h-36 w-full overflow-hidden bg-gradient-to-br from-brand-900 via-brand-700 to-brand-500">
                    {coverUrl ? (
                      <img
                        src={coverUrl}
                        alt={`${trip.destination} highlight`}
                        loading="lazy"
                        className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-105"
                      />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-white/80">
                        <MapPin className="h-8 w-8" aria-hidden="true" />
                      </div>
                    )}
                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-ink-900/70 via-transparent to-transparent" />
                    <span
                      className={`absolute right-3 top-3 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${STATUS_BADGE_CLASSES[status]}`}
                    >
                      {status}
                    </span>
                    <p className="absolute bottom-3 left-3 right-3 truncate font-display text-lg font-bold text-white">
                      {trip.destination}
                    </p>
                  </div>

                  <div className="flex flex-1 flex-col justify-between p-4">
                    <div className="space-y-2 text-xs text-ink-500 dark:text-ink-300">
                      <p className="flex items-center gap-1.5">
                        <Calendar className="h-3.5 w-3.5 text-brand-500" aria-hidden="true" />
                        <span>
                          {trip.startDate} — {trip.endDate}
                        </span>
                      </p>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                        <span className="flex items-center gap-1 font-medium text-ink-700 dark:text-ink-200">
                          <Wallet className="h-3.5 w-3.5 text-brand-500" aria-hidden="true" />
                          {hasCost
                            ? `${trip.costEstimateStatus === "approximate" ? "Approx. " : ""}${trip.estimatedTotalCost.toLocaleString()} ${trip.currency}`
                            : "Estimate unavailable"}
                        </span>
                        {travelers !== null && (
                          <span className="flex items-center gap-1">
                            <Users className="h-3.5 w-3.5 text-ink-400" aria-hidden="true" />
                            {travelers} traveler{travelers !== 1 ? "s" : ""}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="mt-4 flex items-center gap-2 border-t border-ink-100 pt-3 dark:border-ink-700">
                      <Link
                        href={`/saved-trips?tripId=${encodeURIComponent(trip.id)}`}
                        className="inline-flex flex-1 items-center justify-center gap-1 rounded-xl bg-brand-50 px-3 py-2 text-xs font-semibold text-brand-700 transition-colors hover:bg-brand-500 hover:text-white dark:bg-brand-900/40 dark:text-brand-300"
                      >
                        Open itinerary
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Link>
                      <Link
                        href={`/chat?tripId=${encodeURIComponent(trip.id)}`}
                        title="Continue editing in AI Chat"
                        className="inline-flex items-center justify-center rounded-xl border border-ink-100 px-3 py-2 text-xs font-medium text-ink-600 transition-colors hover:bg-ink-50 dark:border-ink-700 dark:text-ink-300 dark:hover:bg-ink-700"
                      >
                        <MessageCircle className="h-3.5 w-3.5" aria-hidden="true" />
                      </Link>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Upcoming Trips */}
      <section aria-label="Upcoming trips">
        <div className="mb-3 flex items-center justify-between">
          <div>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              Upcoming Trips
            </h2>
            <p className="text-xs text-ink-400">
              Active and future schedules sorted by departure date.
            </p>
          </div>
        </div>

        {isLoading ? (
          <div className="h-24 animate-pulse rounded-2xl border border-ink-100 bg-white dark:border-ink-700 dark:bg-ink-800" />
        ) : upcomingTrips.length === 0 ? (
          <div className="rounded-2xl border border-ink-100 bg-white p-6 text-center dark:border-ink-700 dark:bg-ink-800/70">
            <p className="text-sm font-medium text-ink-700 dark:text-ink-200">
              No upcoming trips scheduled
            </p>
            <p className="mt-1 text-xs text-ink-400">
              Completed trips are excluded here. Plan a future getaway whenever you&rsquo;re ready.
            </p>
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {upcomingTrips.map((trip) => {
              const status = deriveTripStatus(trip, todayIso);
              const coverUrl = extractTripCoverImage(trip);
              return (
                <Link
                  key={trip.id}
                  href={`/saved-trips?tripId=${encodeURIComponent(trip.id)}`}
                  className="flex items-center gap-4 rounded-2xl border border-ink-100 bg-white p-3.5 shadow-card transition-all hover:border-brand-300 hover:shadow-md dark:border-ink-700 dark:bg-ink-800/80"
                >
                  <div className="relative h-16 w-20 shrink-0 overflow-hidden rounded-xl bg-brand-900">
                    {coverUrl ? (
                      <img
                        src={coverUrl}
                        alt={trip.destination}
                        loading="lazy"
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-brand-300">
                        <MapPin className="h-5 w-5" aria-hidden="true" />
                      </div>
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <p className="truncate font-display text-sm font-semibold text-ink-900 dark:text-white">
                        {trip.destination}
                      </p>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${STATUS_BADGE_CLASSES[status]}`}
                      >
                        {status}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-ink-400">
                      {trip.startDate} — {trip.endDate}
                    </p>
                    <p className="mt-1 text-[11px] font-medium text-brand-600 dark:text-brand-300">
                      Open trip details →
                    </p>
                  </div>
                </Link>
              );
            })}
          </div>
        )}
      </section>

      {/* Recently Explored Destinations & Recent Activities (only shown when real records exist) */}
      {!isLoading && !isError && (trips?.length ?? 0) > 0 && (() => {
        const distinctDestinations = Array.from(
          new Map(
            (trips ?? []).map((t) => [t.destination.trim().toLowerCase(), t])
          ).values()
        ).slice(0, 6);

        const recentActivities = (trips ?? [])
          .flatMap((t) =>
            (t.days ?? []).flatMap((d) =>
              (d.activities ?? []).map((a, idx) => ({
                key: `${t.id}-${d.dayNumber}-${idx}`,
                title: a.title,
                category: a.displayCategory || a.category || "Activity",
                destination: t.destination,
                dayNumber: d.dayNumber,
                time: a.time,
                tripId: t.id,
              }))
            )
          )
          .slice(0, 4);

        if (distinctDestinations.length === 0 && recentActivities.length === 0) return null;

        return (
          <div className="grid gap-6 lg:grid-cols-12">
            {distinctDestinations.length > 0 && (
              <section
                aria-label="Recently explored destinations"
                className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-800/80 lg:col-span-5"
              >
                <h2 className="font-display text-base font-semibold text-ink-900 dark:text-white">
                  Recently Explored Destinations
                </h2>
                <p className="mt-0.5 text-xs text-ink-400">
                  From your saved and generated trips
                </p>
                <div className="mt-4 flex flex-wrap gap-2">
                  {distinctDestinations.map((t) => (
                    <Link
                      key={t.id}
                      href={`/trip-planner?destination=${encodeURIComponent(t.destination)}`}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-ink-100 bg-ink-50/70 px-3 py-1.5 text-xs font-medium text-ink-800 transition-colors hover:border-brand-300 hover:bg-brand-50 hover:text-brand-700 dark:border-ink-700 dark:bg-ink-900 dark:text-ink-200"
                    >
                      <MapPin className="h-3.5 w-3.5 text-brand-500" aria-hidden="true" />
                      <span>{t.destination}</span>
                    </Link>
                  ))}
                </div>
              </section>
            )}

            {recentActivities.length > 0 && (
              <section
                aria-label="Recent itinerary activities"
                className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-800/80 lg:col-span-7"
              >
                <h2 className="font-display text-base font-semibold text-ink-900 dark:text-white">
                  Recent Activities
                </h2>
                <p className="mt-0.5 text-xs text-ink-400">
                  Latest scheduled stops across your itineraries
                </p>
                <div className="mt-4 grid gap-2 sm:grid-cols-2">
                  {recentActivities.map((act) => (
                    <Link
                      key={act.key}
                      href={`/saved-trips?tripId=${encodeURIComponent(act.tripId)}`}
                      className="flex flex-col justify-between rounded-xl border border-ink-100 bg-ink-50/50 px-3.5 py-2.5 transition-colors hover:border-brand-300 dark:border-ink-700 dark:bg-ink-900/50"
                    >
                      <p className="truncate text-xs font-semibold text-ink-900 dark:text-white">
                        {act.title}
                      </p>
                      <p className="mt-1 truncate text-[11px] text-ink-400">
                        {act.destination} · Day {act.dayNumber}
                        {act.time ? ` · ${act.time}` : ""}
                      </p>
                    </Link>
                  ))}
                </div>
              </section>
            )}
          </div>
        );
      })()}
    </div>
  );
}
