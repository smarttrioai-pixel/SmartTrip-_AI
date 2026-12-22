"use client";

import { BarChart3, Brain, Compass, Download, PieChart, TrendingUp, Wallet } from "lucide-react";

import { SCPMStatusCard } from "@/features/analytics/components/SCPMStatusCard";
import { analyticsApi } from "@/features/analytics/data/analyticsApi";
import {
  useAnalyticsDashboard,
  useSCPMExplanation,
  useSCPMModelStatus,
} from "@/features/analytics/hooks/useAnalytics";
import { Button } from "@/shared/components/ui/button";
import { PageHeader } from "@/shared/components/ui/page-header";

export default function AnalyticsPage() {
  const { data: analytics, isLoading, isError, refetch: refetchDashboard } = useAnalyticsDashboard();
  const { data: modelStatus, refetch: refetchModelStatus } = useSCPMModelStatus();
  const isModelActive = modelStatus?.active ?? analytics?.personalization_model?.active ?? false;
  const { data: scpmExplanation, refetch: refetchExplanation } = useSCPMExplanation(isModelActive);

  const handleRetrainRefresh = async () => {
    await Promise.all([refetchDashboard(), refetchModelStatus(), refetchExplanation()]);
  };

  const handleExportCSV = () => {
    window.open(analyticsApi.getExportCsvUrl(), "_blank");
  };

  const travelStats = analytics?.travel_statistics;
  const budgetStats = analytics?.budget_analysis;
  const memoryEvolution = analytics?.memory_evolution;

  const behavioralTendencies = Object.entries(memoryEvolution?.behavioral_feature_weights ?? {}).map(
    ([feature, weight]) => ({
      category: feature.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      raw: weight,
      pct: Math.round(Math.abs(weight) * 100),
    })
  );

  const categoryEntries = Object.entries(analytics?.category_distribution ?? {}).sort(
    ([, a], [, b]) => b - a
  );
  const maxCategoryCount = Math.max(1, ...categoryEntries.map(([, v]) => v));

  const destinations = analytics?.destination_distribution ?? [];
  const maxDestTrips = Math.max(1, ...destinations.map((d) => d.trips));

  const budgetRows = analytics?.budget_vs_estimated ?? [];
  const maxBudgetValue = Math.max(
    1,
    ...budgetRows.flatMap((r) => [r.budget, r.estimated_cost])
  );

  const monthlyTrends = analytics?.trips_over_time ?? [];

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 px-4 py-8 sm:px-6 lg:px-8">
      <PageHeader
        title="Travel Analytics & Cognitive Intelligence"
        subtitle="Track real trip statistics, budget comparisons, category distributions, and SCPM personalization metrics."
        icon={<BarChart3 className="h-6 w-6 text-brand-600" aria-hidden="true" />}
        actions={
          <Button onClick={handleExportCSV} size="sm" className="gap-2">
            <Download className="h-4 w-4" aria-hidden="true" />
            Export CSV Data
          </Button>
        }
      />

      {isLoading && (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="h-28 animate-pulse rounded-2xl bg-white dark:bg-ink-800" />
          ))}
        </div>
      )}

      {isError && (
        <div className="flex items-center justify-between rounded-2xl border border-sunset-500/30 bg-sunset-50 p-4 text-sm text-sunset-600">
          <span>Unable to load analytics right now.</span>
          <Button variant="outline" size="sm" onClick={() => void refetchDashboard()}>
            Retry
          </Button>
        </div>
      )}

      {/* A. Travel Overview */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <div className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <p className="text-xs font-semibold uppercase text-ink-400">Trips Planned</p>
          <p className="mt-1 font-display text-2xl font-bold text-ink-900 dark:text-white">
            {travelStats?.total_trips_planned ?? "--"}
          </p>
          <p className="mt-1 text-xs font-medium text-brand-600">
            {travelStats?.total_destinations ?? 0} Distinct Destinations
          </p>
        </div>

        <div className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <p className="text-xs font-semibold uppercase text-ink-400">Total Travel Days</p>
          <p className="mt-1 font-display text-2xl font-bold text-ink-900 dark:text-white">
            {travelStats?.total_days_planned ?? "--"}
          </p>
          <p className="mt-1 text-xs text-ink-400">Across scheduled itineraries</p>
        </div>

        <div className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <p className="text-xs font-semibold uppercase text-ink-400">Total Budget Allocated</p>
          <p className="mt-1 font-display text-2xl font-bold text-ink-900 dark:text-white">
            {budgetStats ? budgetStats.total_budget_allocated.toLocaleString() : "--"}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            Est. cost: {budgetStats ? budgetStats.total_estimated_cost.toLocaleString() : "--"}
          </p>
        </div>

        <div className="rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <p className="text-xs font-semibold uppercase text-ink-400">Preferences Learned</p>
          <p className="mt-1 font-display text-2xl font-bold text-brand-600">
            {memoryEvolution?.active_inferred_preferences ?? 0}
          </p>
          <p className="mt-1 text-xs text-ink-400">Promoted by SCIF memory</p>
        </div>
      </div>

      {/* B & C. Budget Comparison + Category Distribution */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="flex flex-col gap-4 rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <h2 className="flex items-center gap-2 font-display text-base font-bold text-ink-900 dark:text-white">
            <Wallet className="h-5 w-5 text-brand-600" aria-hidden="true" />
            Budget vs. Estimated Cost per Trip
          </h2>
          {budgetRows.length === 0 ? (
            <p className="text-sm text-ink-400">
              No trips recorded yet. Plan an itinerary to compare allocated budget against estimated costs.
            </p>
          ) : (
            <div className="space-y-3">
              {budgetRows.map((row, idx) => (
                <div key={`${row.destination}-${idx}`} className="space-y-1 text-xs">
                  <div className="flex justify-between font-medium text-ink-700 dark:text-ink-200">
                    <span className="truncate">{row.destination}</span>
                    <span className="text-ink-400">
                      {row.estimated_cost.toLocaleString()} / {row.budget.toLocaleString()} {row.currency}
                    </span>
                  </div>
                  <div className="space-y-1">
                    <div className="h-2 w-full overflow-hidden rounded-full bg-ink-100 dark:bg-ink-800">
                      <div
                        className="h-full rounded-full bg-ink-400"
                        style={{ width: `${Math.min(100, (row.budget / maxBudgetValue) * 100)}%` }}
                      />
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-brand-50 dark:bg-ink-800">
                      <div
                        className="h-full rounded-full bg-brand-500"
                        style={{
                          width: `${Math.min(100, (row.estimated_cost / maxBudgetValue) * 100)}%`,
                        }}
                      />
                    </div>
                  </div>
                </div>
              ))}
              <div className="flex items-center gap-4 pt-1 text-[11px] text-ink-400">
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-ink-400" /> Budget
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-full bg-brand-500" /> Estimated Itinerary Cost
                </span>
              </div>
            </div>
          )}
        </div>

        <div className="flex flex-col gap-4 rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <h2 className="flex items-center gap-2 font-display text-base font-bold text-ink-900 dark:text-white">
            <PieChart className="h-5 w-5 text-brand-600" aria-hidden="true" />
            Scheduled Activity Categories
          </h2>
          {categoryEntries.length === 0 ? (
            <p className="text-sm text-ink-400">
              No categorized itinerary activities yet. Plan a trip to view attraction and dining distributions.
            </p>
          ) : (
            <div className="space-y-3">
              {categoryEntries.slice(0, 7).map(([cat, count]) => (
                <div key={cat} className="space-y-1 text-xs">
                  <div className="flex justify-between font-medium capitalize text-ink-700 dark:text-ink-200">
                    <span>{cat}</span>
                    <span>{count}</span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-ink-100 dark:bg-ink-800">
                    <div
                      className="h-full rounded-full bg-brand-500"
                      style={{ width: `${(count / maxCategoryCount) * 100}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Destination Distribution + Trips Over Time + Behavioral Analytics */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="flex flex-col gap-4 rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <h2 className="flex items-center gap-2 font-display text-base font-bold text-ink-900 dark:text-white">
            <Compass className="h-5 w-5 text-brand-600" aria-hidden="true" />
            Destination Distribution &amp; Timeline
          </h2>
          {destinations.length === 0 ? (
            <p className="text-sm text-ink-400">
              No destination history yet — your planned destinations and monthly cadence appear here.
            </p>
          ) : (
            <div className="space-y-4">
              <div className="space-y-2.5">
                {destinations.slice(0, 6).map((d) => (
                  <div key={d.destination} className="space-y-1 text-xs">
                    <div className="flex justify-between font-medium text-ink-700 dark:text-ink-200">
                      <span>{d.destination}</span>
                      <span className="text-ink-400">
                        {d.trips} trip{d.trips !== 1 ? "s" : ""} · {d.days}d
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-ink-100 dark:bg-ink-800">
                      <div
                        className="h-full rounded-full bg-sky-500"
                        style={{ width: `${(d.trips / maxDestTrips) * 100}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>

              {monthlyTrends.length > 0 && (
                <div className="border-t border-ink-100 pt-3 dark:border-ink-700">
                  <p className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                    <TrendingUp className="h-3.5 w-3.5 text-brand-500" />
                    Trips by Month
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {monthlyTrends.map((m) => (
                      <span
                        key={m.month}
                        className="rounded-xl border border-ink-100 bg-ink-50 px-3 py-1.5 text-xs font-medium text-ink-700 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-200"
                      >
                        {m.month}: <strong>{m.trips}</strong>
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="flex flex-col gap-4 rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-900">
          <h2 className="flex items-center gap-2 font-display text-base font-bold text-ink-900 dark:text-white">
            <Brain className="h-5 w-5 text-brand-600" aria-hidden="true" />
            Behavioral Analytics (SCIF)
          </h2>
          {behavioralTendencies.length === 0 ? (
            <p className="text-sm text-ink-400">
              Not enough feedback signals yet — accept or reject activities to track behavioral tendencies.
            </p>
          ) : (
            <div className="space-y-3">
              {behavioralTendencies.map((item) => (
                <div key={item.category} className="space-y-1 text-xs">
                  <div className="flex justify-between font-medium text-ink-700 dark:text-ink-200">
                    <span>{item.category}</span>
                    <span className="text-brand-600 dark:text-brand-300">
                      {item.pct}% ({item.raw > 0 ? `+${item.raw.toFixed(2)}` : item.raw.toFixed(2)})
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-ink-100 dark:bg-ink-800">
                    <div
                      className="h-full rounded-full bg-amber-500"
                      style={{ width: `${Math.min(100, item.pct)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* E. SCPM Personalization Model Card */}
      <SCPMStatusCard
        scpmStatus={analytics?.personalization_model}
        detailedStatus={modelStatus}
        explanation={scpmExplanation}
        onRetrain={handleRetrainRefresh}
      />
    </div>
  );
}
