"use client";

import { motion } from "framer-motion";
import {
  Brain,
  Calendar,
  Camera,
  Compass,
  MapPinned,
  MessageCircle,
  Sparkles,
} from "lucide-react";
import Link from "next/link";

import type { AnalyticsDashboardResult } from "@/features/analytics/data/analyticsApi";
import type { User } from "@/features/authentication/domain/types";
import type { MemoryInsights } from "@/features/memory/domain/types";

const QUICK_ACTIONS = [
  {
    href: "/trip-planner",
    label: "Plan a New Trip",
    description: "Generate a verified itinerary with SCIF & ReMAP",
    icon: Compass,
    accent: "bg-brand-50 text-brand-600 dark:bg-brand-900/40 dark:text-brand-300",
  },
  {
    href: "/chat",
    label: "Ask AI Assistant",
    description: "Get destination tips or adjust saved trips",
    icon: MessageCircle,
    accent: "bg-purple-50 text-purple-600 dark:bg-purple-900/40 dark:text-purple-300",
  },
  {
    href: "/saved-trips",
    label: "View My Trips",
    description: "Open bookmarked and generated itineraries",
    icon: MapPinned,
    accent: "bg-sky-50 text-sky-600 dark:bg-sky-900/40 dark:text-sky-300",
  },
  {
    href: "/explore",
    label: "Explore Mode",
    description: "Analyze landmarks and discover local highlights",
    icon: Camera,
    accent: "bg-amber-50 text-amber-600 dark:bg-amber-900/40 dark:text-amber-300",
  },
];

export function DashboardWelcomeAndStats({
  user,
  analytics,
  analyticsLoading,
  analyticsError,
  memory,
  memoryLoading,
  memoryError,
}: {
  user?: User | null;
  analytics?: AnalyticsDashboardResult;
  analyticsLoading: boolean;
  analyticsError: boolean;
  memory?: MemoryInsights;
  memoryLoading: boolean;
  memoryError: boolean;
}) {
  const userName = user?.fullName?.trim() || "Explorer";
  const inferredActiveCount =
    memory?.inferredPreferences?.filter((p) => p.status === "active").length ?? 0;
  const savedPrefCount = memory?.preferences?.length ?? 0;

  let scifStatusText = "SCIF Ready · Learning from your trips";
  let scifDotClass = "bg-brand-400";
  if (memoryLoading && analyticsLoading) {
    scifStatusText = "Initializing SCIF memory…";
    scifDotClass = "bg-amber-400";
  } else if (memoryError && analyticsError) {
    scifStatusText = "SCIF status temporarily unavailable";
    scifDotClass = "bg-ink-400";
  } else if (analytics?.scif_status === "active" || inferredActiveCount > 0) {
    scifStatusText = `SCIF Active · ${inferredActiveCount} learned preference${
      inferredActiveCount === 1 ? "" : "s"
    }`;
    scifDotClass = "bg-brand-500";
  } else if (analytics?.scif_status === "initializing" || savedPrefCount > 0) {
    scifStatusText = `SCIF Initializing · ${savedPrefCount} saved interest${
      savedPrefCount === 1 ? "" : "s"
    }`;
    scifDotClass = "bg-amber-500";
  }

  const stats = analytics?.travel_statistics;
  const matchPct = stats?.preference_match_pct;
  const matchDisplay =
    typeof matchPct === "number" && Number.isFinite(matchPct) ? `${matchPct.toFixed(0)}%` : "--";
  const matchHint =
    stats?.preference_match_source === "activity_explanations"
      ? "From trip activity scores"
      : stats?.preference_match_source === "scpm_evaluation"
      ? "From SCPM evaluation"
      : "Score available after trip planning";

  const cards = [
    {
      label: "Total Trips Planned",
      value: analyticsError ? "--" : String(stats?.total_trips_planned ?? 0),
      hint: "Saved & generated records",
      icon: Compass,
      accent: "bg-brand-50 text-brand-600 dark:bg-brand-900/40 dark:text-brand-300",
    },
    {
      label: "Destinations Explored",
      value: analyticsError ? "--" : String(stats?.total_destinations ?? 0),
      hint: "Distinct places planned",
      icon: MapPinned,
      accent: "bg-sky-50 text-sky-600 dark:bg-sky-900/40 dark:text-sky-300",
    },
    {
      label: "Total Travel Days",
      value: analyticsError ? "--" : String(stats?.total_days_planned ?? 0),
      hint: "Computed from trip dates",
      icon: Calendar,
      accent: "bg-purple-50 text-purple-600 dark:bg-purple-900/40 dark:text-purple-300",
    },
    {
      label: "Preference Match",
      value: analyticsError ? "--" : matchDisplay,
      hint: analyticsError ? "Unavailable right now" : matchHint,
      icon: Sparkles,
      accent: "bg-amber-50 text-amber-600 dark:bg-amber-900/40 dark:text-amber-300",
    },
  ];

  return (
    <div className="space-y-6">
      {/* Personalized Welcome */}
      <motion.section
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35 }}
        className="flex flex-col justify-between gap-4 rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-800/80 sm:flex-row sm:items-center"
      >
        <div>
          <h1 className="font-display text-2xl font-bold tracking-tight text-ink-900 dark:text-white sm:text-3xl">
            Welcome back, {userName}!
          </h1>
          <p className="mt-1 text-sm text-ink-400">
            Your SCIF-powered travel intelligence platform.
          </p>
        </div>

        <Link
          href="/memory"
          className="inline-flex items-center gap-2 self-start rounded-xl border border-brand-100 bg-brand-50/80 px-3.5 py-2 text-xs font-medium text-brand-700 transition-colors hover:bg-brand-100 dark:border-brand-800 dark:bg-brand-900/30 dark:text-brand-300 sm:self-auto"
        >
          <span className={`h-2 w-2 rounded-full ${scifDotClass}`} aria-hidden="true" />
          <Brain className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{scifStatusText}</span>
        </Link>
      </motion.section>

      {/* Four Dynamic Stat Cards */}
      <section aria-label="Travel statistics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {analyticsLoading
          ? [1, 2, 3, 4].map((idx) => (
              <div
                key={idx}
                className="h-28 animate-pulse rounded-2xl border border-ink-100 bg-white p-5 dark:border-ink-700 dark:bg-ink-800"
              />
            ))
          : cards.map((card) => {
              const Icon = card.icon;
              return (
                <div
                  key={card.label}
                  className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card transition-shadow hover:shadow-md dark:border-ink-700 dark:bg-ink-800/80"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-ink-400">{card.label}</span>
                    <div
                      className={`flex h-9 w-9 items-center justify-center rounded-xl ${card.accent}`}
                    >
                      <Icon className="h-4 w-4" aria-hidden="true" />
                    </div>
                  </div>
                  <p className="mt-2 font-display text-2xl font-bold text-ink-900 dark:text-white">
                    {card.value}
                  </p>
                  <p className="mt-1 text-[11px] text-ink-400">{card.hint}</p>
                </div>
              );
            })}
      </section>

      {/* Four Quick Actions */}
      <section aria-label="Quick actions">
        <h2 className="mb-3 font-display text-base font-semibold text-ink-900 dark:text-white">
          Quick Actions
        </h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {QUICK_ACTIONS.map((action) => {
            const Icon = action.icon;
            return (
              <Link
                key={action.href}
                href={action.href}
                className="group flex flex-col justify-between gap-3 rounded-2xl border border-ink-100 bg-white p-4 shadow-card transition-all hover:-translate-y-0.5 hover:border-brand-300 hover:shadow-md dark:border-ink-700 dark:bg-ink-800/80"
              >
                <div
                  className={`flex h-10 w-10 items-center justify-center rounded-xl ${action.accent}`}
                >
                  <Icon className="h-5 w-5" aria-hidden="true" />
                </div>
                <div>
                  <p className="font-display text-sm font-semibold text-ink-900 group-hover:text-brand-600 dark:text-white">
                    {action.label}
                  </p>
                  <p className="mt-0.5 text-xs text-ink-400">{action.description}</p>
                </div>
              </Link>
            );
          })}
        </div>
      </section>
    </div>
  );
}
