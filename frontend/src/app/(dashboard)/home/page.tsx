"use client";

import { useMemo } from "react";

import { useAnalyticsDashboard, useTravelTip } from "@/features/analytics/hooks/useAnalytics";
import { useCurrentUser } from "@/features/authentication/hooks/useAuth";
import { useAuthStore } from "@/features/authentication/store/authStore";
import { DashboardErrorBoundary } from "@/features/dashboard/components/DashboardErrorBoundary";
import { DashboardIntelligenceAndTip } from "@/features/dashboard/components/DashboardIntelligenceAndTip";
import { DashboardTopBar } from "@/features/dashboard/components/DashboardTopBar";
import { DashboardTripsSections } from "@/features/dashboard/components/DashboardTripsSections";
import { DashboardWelcomeAndStats } from "@/features/dashboard/components/DashboardWelcomeAndStats";
import { deriveDashboardNotifications } from "@/features/dashboard/lib/dashboardHelpers";
import { useTrips } from "@/features/itinerary/hooks/useTrips";
import { useMemoryInsights } from "@/features/memory/hooks/useMemory";

export default function DashboardHomePage() {
  const storeUser = useAuthStore((s) => s.user);
  const { data: profileUser } = useCurrentUser();
  const user = profileUser ?? storeUser;

  // Fetch dashboard datasets in parallel via React Query; each degrades independently.
  const {
    data: analytics,
    isLoading: analyticsLoading,
    isError: analyticsError,
  } = useAnalyticsDashboard();
  const {
    data: trips,
    isLoading: tripsLoading,
    isError: tripsError,
    refetch: refetchTrips,
  } = useTrips(false, { limit: 20 });
  const {
    data: memory,
    isLoading: memoryLoading,
    isError: memoryError,
  } = useMemoryInsights();
  const {
    data: travelTip,
    isLoading: travelTipLoading,
    isError: travelTipError,
  } = useTravelTip();

  const notifications = useMemo(
    () =>
      deriveDashboardNotifications({
        user,
        trips,
        memory,
        scpmStatus: analytics?.personalization_model,
      }),
    [user, trips, memory, analytics?.personalization_model]
  );

  return (
    <div className="min-h-full bg-ink-50 dark:bg-ink-900">
      <DashboardErrorBoundary fallbackTitle="Navigation bar unavailable">
        <DashboardTopBar user={user} trips={trips} notifications={notifications} />
      </DashboardErrorBoundary>

      <div className="mx-auto max-w-6xl space-y-8 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        <DashboardErrorBoundary fallbackTitle="Statistics section unavailable">
          <DashboardWelcomeAndStats
            user={user}
            analytics={analytics}
            analyticsLoading={analyticsLoading}
            analyticsError={analyticsError}
            memory={memory}
            memoryLoading={memoryLoading}
            memoryError={memoryError}
          />
        </DashboardErrorBoundary>

        <DashboardErrorBoundary fallbackTitle="Trips section unavailable">
          <DashboardTripsSections
            trips={trips}
            isLoading={tripsLoading}
            isError={tripsError}
            onRetry={() => void refetchTrips()}
          />
        </DashboardErrorBoundary>

        <DashboardErrorBoundary fallbackTitle="Insights and Travel Tip unavailable">
          <DashboardIntelligenceAndTip
            memory={memory}
            memoryLoading={memoryLoading}
            memoryError={memoryError}
            travelTip={travelTip}
            travelTipLoading={travelTipLoading}
            travelTipError={travelTipError}
          />
        </DashboardErrorBoundary>
      </div>
    </div>
  );
}
