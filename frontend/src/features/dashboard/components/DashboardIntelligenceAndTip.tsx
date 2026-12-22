"use client";

import {
  ArrowRight,
  Brain,
  Clock,
  CloudSun,
  Compass,
  MapPin,
  Sparkles,
  Star,
} from "lucide-react";
import Image from "next/image";
import Link from "next/link";

import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import type { TravelTipResult } from "@/features/analytics/data/analyticsApi";
import { formatFeatureWeightLabel } from "@/features/dashboard/lib/dashboardHelpers";
import type { MemoryInsights } from "@/features/memory/domain/types";
import { Button } from "@/shared/components/ui/button";

export function DashboardIntelligenceAndTip({
  memory,
  memoryLoading,
  memoryError,
  travelTip,
  travelTipLoading,
  travelTipError,
}: {
  memory?: MemoryInsights;
  memoryLoading: boolean;
  memoryError: boolean;
  travelTip?: TravelTipResult;
  travelTipLoading: boolean;
  travelTipError: boolean;
}) {
  const activeInferences = (memory?.inferredPreferences ?? []).filter(
    (p) => p.status === "active"
  );
  const declaredPreferences = memory?.preferences ?? [];
  const learnedWeights = Object.entries(memory?.featureWeights ?? {}).filter(
    ([, val]) => typeof val === "number" && Math.abs(val) > 0.01
  );
  const hasAnyInsights =
    activeInferences.length > 0 || declaredPreferences.length > 0 || learnedWeights.length > 0;

  const tipImageUrl = resolveBackendAssetUrl(travelTip?.image_url);

  return (
    <div className="space-y-8">
      <div className="grid gap-6 lg:grid-cols-12">
        {/* SCIF-Powered Travel Insights */}
        <section
          aria-label="Your Travel Insights"
          className="flex flex-col justify-between rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-800/80 lg:col-span-6"
        >
          <div>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-900/40 dark:text-amber-300">
                  <Brain className="h-5 w-5" aria-hidden="true" />
                </div>
                <div>
                  <h2 className="font-display text-base font-semibold text-ink-900 dark:text-white">
                    Your Travel Insights
                  </h2>
                  <p className="text-xs text-ink-400">SCIF cognitive memory &amp; learned preferences</p>
                </div>
              </div>
              <Link
                href="/memory"
                className="text-xs font-semibold text-brand-600 hover:underline dark:text-brand-300"
              >
                Cognitive Memory →
              </Link>
            </div>

            {memoryLoading && (
              <div className="mt-5 space-y-2.5">
                {[1, 2, 3].map((i) => (
                  <div
                    key={i}
                    className="h-8 animate-pulse rounded-xl bg-ink-50 dark:bg-ink-700"
                  />
                ))}
              </div>
            )}

            {!memoryLoading && memoryError && (
              <p className="mt-5 rounded-xl border border-ink-100 bg-ink-50 px-4 py-3 text-xs text-ink-500 dark:border-ink-700 dark:bg-ink-900">
                Unable to load SCIF insights right now. Visit Cognitive Memory to view your stored
                preferences.
              </p>
            )}

            {!memoryLoading && !memoryError && !hasAnyInsights && (
              <div className="mt-5 rounded-xl border border-dashed border-ink-200 bg-ink-50/50 p-5 dark:border-ink-700 dark:bg-ink-900/40">
                <p className="text-sm leading-relaxed text-ink-600 dark:text-ink-300">
                  Your travel preferences are still being learned. Plan trips and provide feedback
                  to personalize your recommendations.
                </p>
                <Link
                  href="/memory"
                  className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-brand-600 hover:underline"
                >
                  Open Cognitive Memory
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
            )}

            {!memoryLoading && !memoryError && hasAnyInsights && (
              <div className="mt-5 space-y-4">
                {activeInferences.length > 0 && (
                  <div className="space-y-2">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                      Learned from your feedback
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {activeInferences.slice(0, 5).map((item) => (
                        <span
                          key={item.id}
                          className="rounded-xl border border-amber-200 bg-amber-50/70 px-3 py-1.5 text-xs font-medium text-ink-800 dark:border-amber-900/40 dark:bg-amber-950/30 dark:text-amber-200"
                        >
                          {item.statement}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {learnedWeights.length > 0 && (
                  <div className="space-y-2">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                      Active behavioral signals
                    </p>
                    <div className="grid gap-2 sm:grid-cols-2">
                      {learnedWeights.slice(0, 4).map(([key, weight]) => (
                        <div
                          key={key}
                          className="flex items-center justify-between rounded-xl border border-ink-100 bg-ink-50/60 px-3 py-2 text-xs dark:border-ink-700 dark:bg-ink-900/50"
                        >
                          <span className="font-medium text-ink-700 dark:text-ink-200">
                            {formatFeatureWeightLabel(key)}
                          </span>
                          <span className="font-semibold text-brand-600 dark:text-brand-300">
                            {weight > 0 ? `+${weight.toFixed(2)}` : weight.toFixed(2)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {declaredPreferences.length > 0 && (
                  <div className="space-y-2">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                      Saved interests
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {declaredPreferences.slice(0, 6).map((pref) => (
                        <span
                          key={pref.id}
                          className="rounded-lg bg-brand-50 px-2.5 py-1 text-xs font-medium text-brand-700 dark:bg-brand-900/40 dark:text-brand-300"
                        >
                          {pref.sourceText}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>

        {/* Today's Travel Tip */}
        <section
          aria-label="Today's Travel Tip"
          className="flex flex-col justify-between rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-800/80 lg:col-span-6"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-50 text-brand-600 dark:bg-brand-900/40 dark:text-brand-300">
                <Sparkles className="h-5 w-5" aria-hidden="true" />
              </div>
              <div>
                <h2 className="font-display text-base font-semibold text-ink-900 dark:text-white">
                  Today&rsquo;s Travel Tip
                </h2>
                <p className="text-xs text-ink-400">
                  {travelTip?.context_label || "Contextual place & weather insight"}
                </p>
              </div>
            </div>
            {travelTip?.provider && (
              <span className="rounded-full bg-ink-50 px-2.5 py-0.5 text-[11px] font-medium capitalize text-ink-500 dark:bg-ink-900 dark:text-ink-300">
                {travelTip.provider}
              </span>
            )}
          </div>

          {travelTipLoading && (
            <div className="mt-5 h-36 animate-pulse rounded-xl bg-ink-50 dark:bg-ink-700" />
          )}

          {!travelTipLoading && (travelTipError || !travelTip || !travelTip.available) && (
            <div className="mt-5 flex flex-1 flex-col justify-between rounded-xl border border-dashed border-ink-200 bg-ink-50/60 p-5 dark:border-ink-700 dark:bg-ink-900/40">
              <div>
                <p className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                  {travelTip?.place_name ?? "Discover real landmarks & local context"}
                </p>
                <p className="mt-1.5 text-xs leading-relaxed text-ink-500 dark:text-ink-300">
                  {travelTip?.description ??
                    "Live place suggestions are temporarily unavailable. Explore landmarks or start planning a trip anytime."}
                </p>
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Link
                  href={
                    travelTip?.destination
                      ? `/explore?hint=${encodeURIComponent(travelTip.destination)}`
                      : "/explore"
                  }
                  className="inline-flex items-center gap-1.5 rounded-xl bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-700 hover:bg-brand-100 dark:bg-brand-900/40 dark:text-brand-300"
                >
                  Open Explore Mode
                </Link>
              </div>
            </div>
          )}

          {!travelTipLoading && !travelTipError && travelTip?.available && (
            <div className="mt-5 flex flex-1 flex-col justify-between gap-4">
              <div className="flex flex-col gap-4 sm:flex-row">
                {tipImageUrl && (
                  <div className="relative h-32 w-full shrink-0 overflow-hidden rounded-xl bg-ink-100 sm:w-40">
                    <img
                      src={tipImageUrl}
                      alt={travelTip.place_name ?? travelTip.destination ?? "Travel highlight"}
                      loading="lazy"
                      className="h-full w-full object-cover"
                    />
                  </div>
                )}

                <div className="min-w-0 flex-1 space-y-2">
                  <div>
                    <p className="font-display text-base font-semibold text-ink-900 dark:text-white">
                      {travelTip.place_name}
                    </p>
                    {travelTip.address && (
                      <p className="mt-0.5 flex items-center gap-1 text-xs text-ink-400">
                        <MapPin className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span className="truncate">{travelTip.address}</span>
                      </p>
                    )}
                  </div>

                  <p className="line-clamp-3 text-xs leading-relaxed text-ink-600 dark:text-ink-300">
                    {travelTip.description}
                  </p>

                  <div className="flex flex-wrap items-center gap-3 text-xs text-ink-500 dark:text-ink-300">
                    {typeof travelTip.rating === "number" && (
                      <span className="inline-flex items-center gap-1 font-medium text-amber-600">
                        <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" aria-hidden="true" />
                        {travelTip.rating.toFixed(1)}
                      </span>
                    )}
                    {travelTip.weather?.condition && (
                      <span className="inline-flex items-center gap-1 text-sky-600 dark:text-sky-300">
                        <CloudSun className="h-3.5 w-3.5" aria-hidden="true" />
                        {travelTip.weather.condition}
                        {typeof travelTip.weather.temperature_c === "number" &&
                          ` · ${Math.round(travelTip.weather.temperature_c)}°C`}
                      </span>
                    )}
                    {travelTip.opening_hours && (
                      <span className="inline-flex items-center gap-1 truncate max-w-[210px]">
                        <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span className="truncate">{travelTip.opening_hours}</span>
                      </span>
                    )}
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-ink-100 pt-3 dark:border-ink-700">
                <Link
                  href={`/explore?hint=${encodeURIComponent(
                    travelTip.place_name ?? travelTip.destination ?? ""
                  )}`}
                  className="text-xs font-semibold text-brand-600 hover:underline dark:text-brand-300"
                >
                  Explore {travelTip.destination ?? "destination"} →
                </Link>
                {travelTip.destination && (
                  <Link
                    href={`/trip-planner?destination=${encodeURIComponent(travelTip.destination)}`}
                    className="rounded-xl bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-700 hover:bg-brand-500 hover:text-white dark:bg-brand-900/40 dark:text-brand-300"
                  >
                    Plan trip here
                  </Link>
                )}
              </div>
            </div>
          )}
        </section>
      </div>

      {/* Travel Inspiration Banner */}
      <section
        aria-label="Travel inspiration banner"
        className="relative overflow-hidden rounded-2xl bg-brand-900 text-white shadow-card"
      >
        {tipImageUrl ? (
          <img
            src={tipImageUrl}
            alt="Travel destination backdrop"
            loading="lazy"
            className="absolute inset-0 h-full w-full object-cover opacity-35"
          />
        ) : (
          <Image
            src="/images/hero-landscape.jpg"
            alt="Coastal mountain landscape"
            fill
            loading="lazy"
            sizes="(max-width: 1200px) 100vw, 1152px"
            className="object-cover opacity-35"
          />
        )}
        <div className="absolute inset-0 bg-gradient-to-r from-brand-900/95 via-brand-900/80 to-brand-700/70" />

        <div className="relative z-10 flex flex-col items-start justify-between gap-6 p-6 sm:flex-row sm:items-center sm:p-8">
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-brand-300">
              Plan &bull; Navigate &bull; Discover &bull; Remember
            </p>
            <h2 className="mt-2 font-display text-2xl font-bold tracking-tight text-white sm:text-3xl">
              Explore the World with SmartTrip AI
            </h2>
            <p className="mt-2 max-w-xl text-sm text-brand-100/90">
              Turn your travel ideas into place-verified, hours-aware day-by-day itineraries powered
              by cognitive memory.
            </p>
          </div>
          <Link href="/trip-planner" className="shrink-0">
            <Button size="lg" className="gap-2 bg-white text-brand-900 hover:bg-brand-50">
              <Compass className="h-4 w-4" aria-hidden="true" />
              Open AI Planner
            </Button>
          </Link>
        </div>
      </section>
    </div>
  );
}
