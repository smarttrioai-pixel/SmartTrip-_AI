import type { User } from "@/features/authentication/domain/types";
import type { SCPMModelStatus } from "@/features/analytics/data/analyticsApi";
import type { Trip } from "@/features/itinerary/domain/types";
import type { MemoryInsights } from "@/features/memory/domain/types";

export type TripTimelineStatus = "Active" | "Upcoming" | "Completed";

export interface DashboardNotification {
  id: string;
  title: string;
  description: string;
  href: string;
  tone: "amber" | "brand" | "sky";
}

export function getTodayIsoLocal(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function deriveTripStatus(trip: Trip, todayIso = getTodayIsoLocal()): TripTimelineStatus {
  if (trip.endDate && trip.endDate < todayIso) return "Completed";
  if (trip.startDate && trip.startDate <= todayIso && (!trip.endDate || trip.endDate >= todayIso)) {
    return "Active";
  }
  return "Upcoming";
}

export function extractTripCoverImage(trip: Trip): string | null {
  for (const day of trip.days ?? []) {
    for (const activity of day.activities ?? []) {
      const url = activity.placeEnrichment?.imageUrl;
      if (typeof url === "string" && url.trim().length > 0) {
        return url;
      }
    }
  }
  return null;
}

export function extractTripTravelers(trip: Trip): number | null {
  const trace = trip.cognitiveTrace as Record<string, unknown> | null;
  if (!trace) return null;
  const raw = trace.num_travelers;
  if (typeof raw === "number" && Number.isFinite(raw) && raw > 0) {
    return raw;
  }
  return null;
}

export function formatFeatureWeightLabel(key: string): string {
  const labels: Record<string, string> = {
    budget_sensitivity: "Budget sensitivity",
    pace_preference: "Preferred travel pace",
    nature_preference: "Nature preferences",
    cultural_interest: "Cultural interests",
    crowd_aversion: "Crowd avoidance",
    distance_tolerance: "Distance tolerance",
    novelty_seeking: "Novelty seeking",
    food_preference: "Food preferences",
  };
  return labels[key] ?? key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function deriveDashboardNotifications({
  user,
  trips,
  memory,
  scpmStatus,
}: {
  user?: User | null;
  trips?: Trip[];
  memory?: MemoryInsights;
  scpmStatus?: SCPMModelStatus;
}): DashboardNotification[] {
  const items: DashboardNotification[] = [];
  const todayIso = getTodayIsoLocal();

  if (user && !user.isEmailVerified) {
    items.push({
      id: "verify-email",
      title: "Verify your email address",
      description: "Confirm your inbox link to complete account verification.",
      href: "/profile",
      tone: "amber",
    });
  }

  const upcoming = (trips ?? [])
    .filter((t) => deriveTripStatus(t, todayIso) !== "Completed")
    .sort((a, b) => a.startDate.localeCompare(b.startDate));

  if (upcoming.length > 0) {
    const nextTrip = upcoming[0];
    if (nextTrip) {
      items.push({
        id: `upcoming-${nextTrip.id}`,
        title: `Upcoming trip: ${nextTrip.destination}`,
        description: `${nextTrip.startDate} to ${nextTrip.endDate} · Open itinerary`,
        href: `/saved-trips?tripId=${encodeURIComponent(nextTrip.id)}`,
        tone: "brand",
      });
    }
  }

  const activeInferred = (memory?.inferredPreferences ?? []).filter((p) => p.status === "active");
  if (activeInferred.length > 0) {
    items.push({
      id: "scif-inferred",
      title: `${activeInferred.length} SCIF travel insight${activeInferred.length > 1 ? "s" : ""} active`,
      description: "Review how SmartTrip adapts itineraries to your preferences.",
      href: "/memory",
      tone: "sky",
    });
  } else if (scpmStatus?.active) {
    items.push({
      id: "scpm-active",
      title: "Personalized ranking active",
      description: "Your feedback is shaping activity recommendations.",
      href: "/analytics",
      tone: "brand",
    });
  }

  return items;
}
