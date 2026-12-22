"use client";

import {
  AlertCircle,
  Bot,
  ChevronLeft,
  ChevronRight,
  Compass,
  Info,
  MapPin,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import { useCurrentUser } from "@/features/authentication/hooks/useAuth";
import { exploreApi, type TellMeMoreResult } from "@/features/explore/data/exploreApi";
import { useTrips } from "@/features/itinerary/hooks/useTrips";
import { CameraIdentifyPanel } from "@/features/tour-guide/components/CameraIdentifyPanel";
import { DayTimeline } from "@/features/tour-guide/components/DayTimeline";
import { GuideChatBubbles } from "@/features/tour-guide/components/GuideChatBubbles";
import { GuideInputBar } from "@/features/tour-guide/components/GuideInputBar";
import { TourGuideAvatar } from "@/features/tour-guide/components/TourGuideAvatar";
import { TripIntelligenceCard } from "@/features/tour-guide/components/TripIntelligenceCard";
import { useTourGuide } from "@/features/tour-guide/hooks/useTourGuide";
import { formatTripDuration } from "@/features/tour-guide/lib/buildGuideScript";
import { Button } from "@/shared/components/ui/button";

export default function TourGuidePage() {
  const { data: user } = useCurrentUser();
  const { data: allTrips, isLoading: tripsLoading } = useTrips(false);
  const [selectedTripId, setSelectedTripId] = useState<string | null>(null);
  const [isAsking, setIsAsking] = useState(false);
  const [isTypingQuestion, setIsTypingQuestion] = useState(false);
  const [tellMeMoreLoading, setTellMeMoreLoading] = useState(false);
  const [tellMeMoreData, setTellMeMoreData] = useState<TellMeMoreResult | null>(null);

  useEffect(() => {
    const firstTrip = allTrips?.[0];
    if (firstTrip && !selectedTripId) {
      setSelectedTripId(firstTrip.id);
    }
  }, [allTrips, selectedTripId]);

  const activeTrip = allTrips?.find((t) => t.id === selectedTripId);
  const firstName = user?.fullName?.split(" ")[0] ?? "Explorer";
  const guide = useTourGuide(activeTrip, firstName);

  useEffect(() => {
    setTellMeMoreData(null);
  }, [activeTrip?.id, guide.dayIndex, guide.activityIndex]);

  useEffect(() => {
    if (activeTrip) {
      guide.greet();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTrip?.id]);

  const handleAsk = async (question: string) => {
    setIsAsking(true);
    try {
      await guide.askAboutCurrentContext(question, async (landmark, q) => {
        const { answer } = await exploreApi.askQuestion(landmark, q);
        return answer;
      });
    } finally {
      setIsAsking(false);
    }
  };

  const handleTellMeMore = async () => {
    const placeName = guide.currentActivity?.title ?? activeTrip?.destination;
    if (!placeName) return;
    setTellMeMoreLoading(true);
    try {
      const res = await exploreApi.tellMeMore({
        placeName,
        destination: activeTrip?.destination ?? "",
        locationHint: guide.currentActivity?.location ?? "",
        category: guide.currentActivity?.category ?? "",
      });
      setTellMeMoreData(res);
      guide.appendGuideNote(res.ai_narrative);
    } finally {
      setTellMeMoreLoading(false);
    }
  };

  const currentPhoto =
    resolveBackendAssetUrl(guide.currentActivity?.placeEnrichment?.imageUrl) ??
    resolveBackendAssetUrl(tellMeMoreData?.verified_place?.image_url);

  return (
    <div className="mx-auto flex min-h-screen w-full max-w-[1400px] flex-col gap-4 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-col justify-between gap-3 border-b border-ink-100 pb-4 dark:border-ink-800 sm:flex-row sm:items-center">
        <div>
          <h1 className="flex items-center gap-2 font-display text-xl font-bold text-ink-900 dark:text-white sm:text-2xl">
            <Bot className="h-6 w-6 text-brand-600" />
            AI Tour Guide
          </h1>
          {activeTrip ? (
            <p className="mt-0.5 text-sm text-ink-500">
              {activeTrip.destination} · {formatTripDuration(activeTrip)} · {activeTrip.startDate}
            </p>
          ) : (
            <p className="text-sm text-ink-500">Select a trip to start your guided tour</p>
          )}
        </div>

        {allTrips && allTrips.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {allTrips.slice(0, 6).map((trip) => (
              <button
                key={trip.id}
                type="button"
                onClick={() => setSelectedTripId(trip.id)}
                className={`rounded-xl border px-3 py-1.5 text-sm font-medium transition-colors ${
                  selectedTripId === trip.id
                    ? "border-brand-500 bg-brand-50 text-brand-700 dark:bg-brand-900/40 dark:text-brand-300"
                    : "border-ink-200 bg-white text-ink-600 hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900"
                }`}
              >
                {trip.destination}
              </button>
            ))}
          </div>
        )}
      </div>

      {tripsLoading && <p className="text-sm text-ink-400">Loading your trips…</p>}

      {!tripsLoading && (!allTrips || allTrips.length === 0) && (
        <div className="rounded-2xl border border-dashed border-ink-200 p-10 text-center dark:border-ink-700">
          <AlertCircle className="mx-auto mb-3 h-10 w-10 text-ink-300" />
          <h2 className="text-lg font-semibold text-ink-900 dark:text-white">No trips available yet</h2>
          <p className="mx-auto mt-1 max-w-md text-sm text-ink-500">
            Generate a trip in the AI Trip Planner first, then your AI guide can walk you through every day.
          </p>
          <Link
            href="/trip-planner"
            className="mt-4 inline-flex items-center gap-2 rounded-xl bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700"
          >
            <Compass className="h-4 w-4" />
            Plan a trip
          </Link>
        </div>
      )}

      {activeTrip && (
        <>
          {/* Day selector & Stop progress bar */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-ink-100 bg-white px-4 py-3 dark:border-ink-700 dark:bg-ink-800/80">
            <div className="flex flex-wrap items-center gap-1.5">
              {activeTrip.days.map((d, idx) => (
                <button
                  key={d.dayNumber}
                  type="button"
                  onClick={() => guide.selectDay(idx)}
                  className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                    guide.dayIndex === idx
                      ? "bg-brand-500 text-white"
                      : "bg-ink-50 text-ink-600 hover:bg-ink-100 dark:bg-ink-900 dark:text-ink-300"
                  }`}
                >
                  Day {d.dayNumber}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-ink-500">
                Stop {guide.activities.length > 0 ? guide.activityIndex + 1 : 0} of{" "}
                {guide.activities.length}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={guide.activityIndex <= 0}
                onClick={guide.prevActivity}
              >
                <ChevronLeft className="h-4 w-4" />
                Prev
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={guide.activities.length === 0}
                onClick={guide.nextActivity}
              >
                Next
                <ChevronRight className="h-4 w-4" />
              </Button>
              <Button
                size="sm"
                isLoading={tellMeMoreLoading}
                disabled={!guide.currentActivity}
                onClick={() => void handleTellMeMore()}
                className="gap-1.5"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Tell me more about this place
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:gap-5">
            {/* Left: chat bubbles */}
            <div className="order-2 lg:order-1 lg:col-span-3">
              <GuideChatBubbles
                messages={guide.messages}
                phase={guide.phase}
                onStartWalkthrough={guide.startWalkthrough}
                onShowItinerary={guide.toggleFullItinerary}
                onNextActivity={guide.nextActivity}
                showFullItinerary={guide.showFullItinerary}
                hasActivities={guide.activities.length > 0}
              />
            </div>

            {/* Center: avatar + verified attraction card + input */}
            <div className="order-1 flex flex-col gap-4 lg:order-2 lg:col-span-5">
              <TourGuideAvatar
                destination={activeTrip.destination}
                subtitle={guide.speech.subtitle}
                isSpeaking={guide.speech.isSpeaking}
                isPaused={guide.speech.isPaused}
                isListening={isAsking || isTypingQuestion}
                isGreeting={guide.phase === "welcome" && !guide.hasAudioPlayed}
                onPlay={guide.playCurrentNarration}
                onTogglePause={guide.speech.togglePause}
                onStopSpeech={guide.speech.stop}
                onOpenCamera={() => guide.setCameraOpen(true)}
              />

              {guide.currentActivity && (
                <div className="rounded-2xl border border-ink-100 bg-white p-4 dark:border-ink-700 dark:bg-ink-800/80">
                  <div className="flex gap-3">
                    {currentPhoto && (
                      <img
                        src={currentPhoto}
                        alt={guide.currentActivity.title}
                        loading="lazy"
                        className="h-20 w-24 shrink-0 rounded-xl object-cover"
                      />
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="text-[11px] font-semibold uppercase tracking-wider text-brand-600">
                        Current Stop · {guide.currentActivity.time}
                      </p>
                      <h2 className="truncate font-display text-base font-semibold text-ink-900 dark:text-white">
                        {guide.currentActivity.title}
                      </h2>
                      {guide.currentActivity.location && (
                        <p className="mt-0.5 flex items-center gap-1 truncate text-xs text-ink-400">
                          <MapPin className="h-3 w-3 shrink-0" />
                          {guide.currentActivity.location}
                        </p>
                      )}
                    </div>
                  </div>

                  {tellMeMoreData && (
                    <div className="mt-3 space-y-2 border-t border-ink-100 pt-3 text-xs dark:border-ink-700">
                      {tellMeMoreData.has_verified_data && (
                        <div className="rounded-xl bg-brand-50/70 p-2.5 text-brand-900 dark:bg-brand-900/30 dark:text-brand-200">
                          <p className="flex items-center gap-1 font-semibold">
                            <ShieldCheck className="h-3.5 w-3.5 text-brand-600" />
                            Verified Place &amp; Encyclopedia Facts
                          </p>
                          {tellMeMoreData.verified_place?.address && (
                            <p className="mt-1">Address: {tellMeMoreData.verified_place.address}</p>
                          )}
                          {tellMeMoreData.verified_place?.opening_hours && (
                            <p>Hours: {tellMeMoreData.verified_place.opening_hours}</p>
                          )}
                          {tellMeMoreData.wikipedia?.summary && (
                            <p className="mt-1 line-clamp-3 opacity-90">
                              {tellMeMoreData.wikipedia.summary}
                            </p>
                          )}
                        </div>
                      )}
                      <div className="rounded-xl bg-ink-50 p-2.5 text-ink-700 dark:bg-ink-900 dark:text-ink-200">
                        <p className="flex items-center gap-1 font-semibold text-ink-900 dark:text-white">
                          <Info className="h-3.5 w-3.5 text-brand-500" />
                          AI Historical &amp; Cultural Commentary
                        </p>
                        <p className="mt-1 whitespace-pre-line leading-relaxed">
                          {tellMeMoreData.ai_narrative}
                        </p>
                      </div>
                    </div>
                  )}
                </div>
              )}

              <GuideInputBar
                onAsk={handleAsk}
                onListeningChange={setIsTypingQuestion}
                isLoading={isAsking}
                disabled={!activeTrip}
              />
            </div>

            {/* Right: timeline + intelligence */}
            <div className="order-3 flex flex-col gap-4 lg:col-span-4">
              <DayTimeline
                trip={activeTrip}
                dayNumber={guide.dayPlan?.dayNumber ?? 1}
                activeActivityIndex={guide.phase === "walkthrough" ? guide.activityIndex : null}
                onSelectActivity={guide.narrateActivity}
                expanded={guide.showFullItinerary}
              />
              <TripIntelligenceCard trip={activeTrip} />
            </div>
          </div>
        </>
      )}

      <CameraIdentifyPanel
        open={guide.cameraOpen}
        onClose={() => guide.setCameraOpen(false)}
        onIdentified={guide.handleLandmarkIdentified}
        promptHint={activeTrip?.destination ?? ""}
      />
    </div>
  );
}
