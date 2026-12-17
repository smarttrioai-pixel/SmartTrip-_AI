"use client";

import { useEffect, useRef, useState } from "react";
import {
  Bookmark,
  BookmarkCheck,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Compass,
  MapPin,
  RotateCcw,
  Sparkles,
  Wallet,
} from "lucide-react";

import { ActivityCard } from "@/features/itinerary/components/ActivityCard";
import { AlternativePanel } from "@/features/itinerary/components/AlternativePanel";
import { ScifIntelligencePanel } from "@/features/itinerary/components/ScifIntelligencePanel";
import { toTrip, type TripDto } from "@/features/itinerary/data/tripApi";
import type {
  Activity,
  ActivityAlternative,
  ModifyItineraryResponse,
  Trip,
} from "@/features/itinerary/domain/types";
import { useFeedback } from "@/features/itinerary/hooks/useFeedback";
import {
  useAlternatives,
  useMoveActivity,
  useRemoveActivity,
  useReplaceActivity,
} from "@/features/itinerary/hooks/useItineraryActions";
import { useSetTripSaved } from "@/features/itinerary/hooks/useTrips";
import type { PlaceEnrichment } from "@/features/places/domain/types";
import { Button } from "@/shared/components/ui/button";

export interface PlannerItineraryPanelProps {
  trip: Trip | null;
  onTripUpdated: (trip: Trip) => void;
  isGenerating: boolean;
  generationError: string | null;
  activeDayIndex: number;
  onChangeDay: (idx: number) => void;
  selectedActivityKey: string | null;
  onSelectActivity: (key: string) => void;
  enrichedPlaces?: Record<number, PlaceEnrichment | undefined>;
  isEnriching?: boolean;
  onQuickPrompt: (prompt: string) => void;
  onRegenerate: () => void;
}

function ActiveTripContent({
  trip,
  onTripUpdated,
  activeDayIndex,
  onChangeDay,
  selectedActivityKey,
  onSelectActivity,
  enrichedPlaces,
  isEnriching = false,
  onRegenerate,
}: Omit<PlannerItineraryPanelProps, "trip" | "isGenerating" | "generationError" | "onQuickPrompt"> & {
  trip: Trip;
}) {
  const setSaved = useSetTripSaved();
  const [actionBanner, setActionBanner] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);
  const dailyBudgetHint =
    trip.budget > 0 && (trip.days?.length ?? 0) > 0
      ? Number((trip.budget / trip.days.length).toFixed(2))
      : null;
  const { submitFeedback, getFeedbackState } = useFeedback(trip.id, dailyBudgetHint);

  const [alternativesActivity, setAlternativesActivity] = useState<{
    activity: Activity;
    dayNumber: number;
  } | null>(null);
  const [alternatives, setAlternatives] = useState<ActivityAlternative[]>([]);

  const getAlternativesMutation = useAlternatives();
  const removeMutation = useRemoveActivity(trip.id);
  const moveMutation = useMoveActivity(trip.id);
  const replaceMutation = useReplaceActivity(trip.id);

  const cardRefs = useRef<Map<string, HTMLDivElement>>(new Map());

  useEffect(() => {
    if (!selectedActivityKey) return;
    const node = cardRefs.current.get(selectedActivityKey);
    node?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [selectedActivityKey]);

  const days = trip.days ?? [];
  const numDays = days.length;
  const safeDayIndex = Math.min(Math.max(0, activeDayIndex), Math.max(0, numDays - 1));
  const activeDay = days[safeDayIndex];

  let flatCursor = 0;
  const dayOffsets = days.map((d) => {
    const start = flatCursor;
    flatCursor += d.activities.length;
    return start;
  });

  const applyUpdatedTrip = (res: ModifyItineraryResponse) => {
    if (res.updated_trip) {
      onTripUpdated(toTrip(res.updated_trip as unknown as TripDto));
    }
  };

  const handleGetAlternatives = (activity: Activity, dayNumber: number) => {
    if (!activity.id) return;
    setAlternativesActivity({ activity, dayNumber });
    getAlternativesMutation.mutate(
      { tripId: trip.id, activityId: activity.id, dayNumber },
      { onSuccess: (res) => setAlternatives(res.alternatives) }
    );
  };

  const handleRemove = (activityId: string, dayNumber: number) => {
    removeMutation.mutate(
      { activityId, dayNumber },
      {
        onSuccess: (res) => {
          applyUpdatedTrip(res);
          setActionBanner({ type: "success", text: res.message });
        },
        onError: (err) => setActionBanner({ type: "error", text: err.message }),
      }
    );
  };

  const handleMove = (activityId: string, fromDay: number, toDay: number, newTime: string) => {
    moveMutation.mutate(
      {
        activityId,
        payload: { activity_id: activityId, from_day: fromDay, to_day: toDay, new_time: newTime },
      },
      {
        onSuccess: (res) => {
          applyUpdatedTrip(res);
          setActionBanner({
            type: res.conflict ? "error" : "success",
            text: res.conflict || res.message,
          });
        },
        onError: (err) => setActionBanner({ type: "error", text: err.message }),
      }
    );
  };

  const handleReplace = (alt: ActivityAlternative) => {
    if (!alternativesActivity?.activity?.id) return;
    replaceMutation.mutate(
      {
        activityId: alternativesActivity.activity.id,
        payload: {
          activity_id: alternativesActivity.activity.id,
          day_number: alternativesActivity.dayNumber,
          place_id: alt.place_id,
          alternative_title: alt.title,
        },
      },
      {
        onSuccess: (res) => {
          applyUpdatedTrip(res);
          setAlternativesActivity(null);
          setAlternatives([]);
          setActionBanner({
            type: res.conflict ? "error" : "success",
            text: res.conflict || res.message,
          });
        },
        onError: (err) => setActionBanner({ type: "error", text: err.message }),
      }
    );
  };

  return (
    <div className="flex h-full flex-col overflow-hidden bg-ink-50/50 dark:bg-ink-900">
      {/* Sticky trip summary header */}
      <div className="shrink-0 border-b border-ink-100 bg-white px-4 py-3.5 dark:border-ink-700 dark:bg-ink-900">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="truncate font-display text-lg font-semibold text-ink-900 dark:text-white">
              {trip.destination}
            </h2>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-500 dark:text-ink-400">
              <span className="inline-flex items-center gap-1">
                <Calendar className="h-3 w-3 shrink-0" />
                {trip.startDate} – {trip.endDate}
              </span>
              <span className="inline-flex items-center gap-1">
                <MapPin className="h-3 w-3 shrink-0" />
                {numDays} day{numDays !== 1 ? "s" : ""}
              </span>
              <span className="rounded-md bg-ink-100 px-1.5 py-0.5 capitalize font-medium text-ink-700 dark:bg-ink-800 dark:text-ink-200">
                {trip.travelStyle}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={onRegenerate}
              title="Regenerate trip"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-ink-100 bg-white text-ink-500 hover:bg-ink-50 hover:text-ink-900 dark:border-ink-700 dark:bg-ink-800 dark:hover:text-white"
              aria-label="Regenerate trip"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
            <Button
              variant={trip.isSaved ? "primary" : "outline"}
              size="sm"
              isLoading={setSaved.isPending}
              onClick={() =>
                setSaved.mutate(
                  { tripId: trip.id, isSaved: !trip.isSaved },
                  {
                    onSuccess: () =>
                      onTripUpdated({ ...trip, isSaved: !trip.isSaved }),
                  }
                )
              }
            >
              {trip.isSaved ? (
                <BookmarkCheck className="h-3.5 w-3.5" />
              ) : (
                <Bookmark className="h-3.5 w-3.5" />
              )}
              <span className="hidden sm:inline">{trip.isSaved ? "Saved" : "Save"}</span>
            </Button>
          </div>
        </div>

        {/* Budget strip */}
        <div
          className="mt-2 flex items-center gap-1.5 text-xs font-medium text-brand-700 dark:text-brand-400"
          title={trip.costEstimateNote ?? undefined}
        >
          <Wallet className="h-3.5 w-3.5 shrink-0" />
          {trip.costEstimateStatus === "unavailable" ||
          !(
            typeof trip.estimatedTotalCost === "number" &&
            Number.isFinite(trip.estimatedTotalCost) &&
            trip.estimatedTotalCost > 0
          )
            ? "Cost estimate unavailable"
            : `${
                trip.costEstimateStatus === "approximate" ? "Approx. est." : "Est."
              } ${trip.estimatedTotalCost.toLocaleString()} ${trip.currency}`}
          <span className="font-normal text-ink-400">
            (budget {(trip.budget ?? 0).toLocaleString()} {trip.currency})
          </span>
        </div>

        {/* Day selector tabs */}
        {numDays > 0 && (
          <div className="mt-3 flex items-center gap-1.5">
            {numDays > 1 && (
              <button
                type="button"
                onClick={() => onChangeDay(Math.max(0, safeDayIndex - 1))}
                disabled={safeDayIndex === 0}
                aria-label="Previous day"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-ink-100 bg-white text-ink-500 hover:bg-ink-50 disabled:opacity-30 dark:border-ink-700 dark:bg-ink-800"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
            )}
            <div className="flex flex-1 gap-1.5 overflow-x-auto pb-0.5">
              {days.map((day, idx) => (
                <button
                  key={day.dayNumber}
                  type="button"
                  onClick={() => onChangeDay(idx)}
                  className={`shrink-0 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors whitespace-nowrap ${
                    idx === safeDayIndex
                      ? "bg-brand-600 text-white shadow-sm"
                      : "border border-ink-100 bg-white text-ink-600 hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-300"
                  }`}
                >
                  Day {day.dayNumber}
                </button>
              ))}
            </div>
            {numDays > 1 && (
              <button
                type="button"
                onClick={() => onChangeDay(Math.min(numDays - 1, safeDayIndex + 1))}
                disabled={safeDayIndex === numDays - 1}
                aria-label="Next day"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-ink-100 bg-white text-ink-500 hover:bg-ink-50 disabled:opacity-30 dark:border-ink-700 dark:bg-ink-800"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        )}
      </div>

      {/* Scrollable day timeline */}
      <div className="flex-1 overflow-y-auto px-4 py-4 space-y-3">
        {actionBanner && (
          <div
            role="status"
            className={`flex items-center justify-between rounded-xl px-3.5 py-2 text-xs ${
              actionBanner.type === "error"
                ? "border border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950/30 dark:text-red-300"
                : "border border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/30 dark:text-emerald-300"
            }`}
          >
            <span>{actionBanner.text}</span>
            <button
              type="button"
              onClick={() => setActionBanner(null)}
              className="ml-3 underline opacity-80 hover:opacity-100"
            >
              Dismiss
            </button>
          </div>
        )}

        <ScifIntelligencePanel cognitiveTrace={trip.cognitiveTrace} />

        {activeDay && (
          <div className="space-y-3">
            <div className="flex items-baseline justify-between gap-2 px-0.5">
              <h3 className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                Day {activeDay.dayNumber} – {activeDay.title}
              </h3>
              <span className="shrink-0 text-[11px] text-ink-400">
                {activeDay.activities.length} stop{activeDay.activities.length !== 1 ? "s" : ""}
              </span>
            </div>

            {activeDay.activities.map((activity, i) => {
              const key = activity.id
                ? `${activeDay.dayNumber}:${activity.id}`
                : `${activeDay.dayNumber}:idx-${i}`;
              const flatIdx = (dayOffsets[safeDayIndex] ?? 0) + i;
              const rawExt = enrichedPlaces?.[flatIdx];
              const hasGoogleInline =
                activity.placeEnrichment?.found === true &&
                activity.placeEnrichment?.source === "google";
              return (
                <div
                  key={key}
                  ref={(el) => {
                    if (el) cardRefs.current.set(key, el);
                    else cardRefs.current.delete(key);
                  }}
                >
                  <ActivityCard
                    activity={activity}
                    externalEnrichment={hasGoogleInline ? undefined : rawExt}
                    isEnrichmentLoading={isEnriching}
                    currency={trip.currency}
                    destination={trip.destination}
                    feedbackState={getFeedbackState(activity.title)}
                    onFeedback={submitFeedback}
                    dayNumber={activeDay.dayNumber}
                    onGetAlternatives={handleGetAlternatives}
                    onRemove={handleRemove}
                    onMove={handleMove}
                    orderNumber={i + 1}
                    isSelected={selectedActivityKey === key}
                    onSelect={() => onSelectActivity(key)}
                    compact
                  />
                </div>
              );
            })}
          </div>
        )}
      </div>

      <AlternativePanel
        isOpen={alternativesActivity !== null}
        activityTitle={alternativesActivity?.activity.title ?? ""}
        alternatives={alternatives}
        isLoading={getAlternativesMutation.isPending}
        onReplace={handleReplace}
        onClose={() => setAlternativesActivity(null)}
      />
    </div>
  );
}

export function PlannerItineraryPanel(props: PlannerItineraryPanelProps) {
  const { trip, isGenerating, generationError, onQuickPrompt } = props;

  if (trip) {
    return <ActiveTripContent {...props} trip={trip} />;
  }

  return (
    <section
      aria-label="Itinerary Panel"
      className="flex h-full flex-col overflow-y-auto border-r border-ink-100 bg-ink-50/50 p-5 dark:border-ink-700 dark:bg-ink-900"
    >
      {generationError && !isGenerating && (
        <div
          role="alert"
          className="mb-4 rounded-2xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
        >
          {generationError}
        </div>
      )}

      <div className="my-auto mx-auto max-w-md space-y-5 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-50 text-brand-600 dark:bg-brand-900/30 dark:text-brand-400">
          {isGenerating ? (
            <Sparkles className="h-6 w-6 animate-pulse" />
          ) : (
            <Compass className="h-6 w-6" />
          )}
        </div>

        <div>
          <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
            {isGenerating ? "Building your verified itinerary…" : "Your interactive itinerary"}
          </h2>
          <p className="mt-1.5 text-xs leading-relaxed text-ink-500 dark:text-ink-400">
            {isGenerating
              ? "SCIF & ReMAP are verifying attractions via Google Places, checking opening hours, and optimizing travel routes."
              : "Chat with SmartTrip AI on the left or pick a template below. Real-world verified attractions, meal slots, and numbered pins will appear here and on the map."}
          </p>
        </div>

        {!isGenerating && (
          <div className="grid gap-2 text-left">
            {[
              {
                title: "Visakhapatnam · 3 Days · Budget & Relaxed",
                prompt: "Plan a 3-day budget-friendly trip to Vizag at a relaxed pace.",
              },
              {
                title: "Hyderabad · 3 Days · Heritage & Dining",
                prompt: "Plan a 3-day cultural heritage and local food trip to Hyderabad.",
              },
              {
                title: "Tirupati · 2 Days · Spiritual & Scenic",
                prompt: "Plan a 2-day spiritual and nature trip to Tirupati.",
              },
            ].map((tpl) => (
              <button
                key={tpl.title}
                type="button"
                onClick={() => onQuickPrompt(tpl.prompt)}
                className="flex items-center justify-between rounded-xl border border-ink-100 bg-white px-3.5 py-2.5 text-xs font-medium text-ink-800 shadow-xs transition-colors hover:border-brand-400 hover:bg-brand-50/40 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-100"
              >
                <span>{tpl.title}</span>
                <Sparkles className="h-3.5 w-3.5 text-brand-600 shrink-0" />
              </button>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
