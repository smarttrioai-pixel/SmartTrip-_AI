"use client";

import {
  BarChart3,
  Bell,
  ChevronDown,
  Compass,
  Loader2,
  LogOut,
  MapPin,
  MapPinned,
  Search,
  Sparkles,
  User as UserIcon,
  X,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import type { User } from "@/features/authentication/domain/types";
import { useLogout } from "@/features/authentication/hooks/useAuth";
import type { DashboardNotification } from "@/features/dashboard/lib/dashboardHelpers";
import type { Trip } from "@/features/itinerary/domain/types";
import { navigationApi, type AutocompleteSuggestion } from "@/features/navigation/data/navigationApi";

const APP_MODULES = [
  { label: "AI Trip Planner", description: "Create a personalized day-by-day trip", href: "/trip-planner" },
  { label: "Smart Navigation", description: "Multi-stop routes and directions", href: "/navigation" },
  { label: "Explore Mode", description: "Identify landmarks and attraction info", href: "/explore" },
  { label: "AI Travel Guide", description: "Audio narration & tour insights", href: "/tour-guide" },
  { label: "AI Chat", description: "Ask questions or modify trips", href: "/chat" },
  { label: "Travel Diary", description: "Journal your memories and photos", href: "/diary" },
  { label: "Analytics & SCPM", description: "View real travel statistics", href: "/analytics" },
  { label: "Cognitive Memory", description: "Manage SCIF learned preferences", href: "/memory" },
];

export function DashboardTopBar({
  user,
  trips,
  notifications,
}: {
  user?: User | null;
  trips?: Trip[];
  notifications: DashboardNotification[];
}) {
  const logout = useLogout();
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [places, setPlaces] = useState<AutocompleteSuggestion[]>([]);
  const [placesLoading, setPlacesLoading] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  const searchRef = useRef<HTMLDivElement>(null);
  const notifRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query.trim()), 260);
    return () => clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    let active = true;
    if (debouncedQuery.length < 2) {
      setPlaces([]);
      setPlacesLoading(false);
      return;
    }

    setPlacesLoading(true);
    navigationApi
      .autocomplete(debouncedQuery, undefined, undefined, 5)
      .then((res) => {
        if (active) setPlaces(res);
      })
      .catch(() => {
        if (active) setPlaces([]);
      })
      .finally(() => {
        if (active) setPlacesLoading(false);
      });

    return () => {
      active = false;
    };
  }, [debouncedQuery]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (searchRef.current && !searchRef.current.contains(target)) setSearchOpen(false);
      if (notifRef.current && !notifRef.current.contains(target)) setNotifOpen(false);
      if (menuRef.current && !menuRef.current.contains(target)) setMenuOpen(false);
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSearchOpen(false);
        setNotifOpen(false);
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKey);
    };
  }, []);

  const matchedTrips = useMemo(() => {
    const q = debouncedQuery.toLowerCase();
    if (!q || !trips) return [];
    return trips
      .filter((t) => {
        if (t.destination.toLowerCase().includes(q)) return true;
        if (t.travelStyle.toLowerCase().includes(q)) return true;
        return t.days.some((d) =>
          d.activities.some((a) => a.title.toLowerCase().includes(q))
        );
      })
      .slice(0, 4);
  }, [debouncedQuery, trips]);

  const matchedModules = useMemo(() => {
    const q = debouncedQuery.toLowerCase();
    if (!q) return [];
    return APP_MODULES.filter(
      (m) => m.label.toLowerCase().includes(q) || m.description.toLowerCase().includes(q)
    ).slice(0, 4);
  }, [debouncedQuery]);

  const initials =
    user?.fullName
      ?.split(" ")
      .filter(Boolean)
      .slice(0, 2)
      .map((s) => s[0]?.toUpperCase())
      .join("") || "ST";

  return (
    <header className="sticky top-0 z-30 border-b border-ink-100 bg-white/90 px-4 py-3 backdrop-blur-md dark:border-ink-700 dark:bg-ink-900/90 sm:px-6 lg:px-8">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-3">
        {/* Global search */}
        <div ref={searchRef} className="relative flex-1 max-w-xl">
          <div className="relative flex items-center">
            <Search
              className="pointer-events-none absolute left-3.5 h-4 w-4 text-ink-400"
              aria-hidden="true"
            />
            <input
              type="search"
              value={query}
              onFocus={() => setSearchOpen(true)}
              onChange={(e) => {
                setQuery(e.target.value);
                setSearchOpen(true);
              }}
              placeholder="Search destinations, saved trips, or travel tools…"
              aria-label="Search destinations, saved trips, or travel tools"
              className="h-10 w-full rounded-xl border border-ink-100 bg-ink-50/70 pl-10 pr-9 text-sm text-ink-900 outline-none transition-colors placeholder:text-ink-400 focus:border-brand-500 focus:bg-white focus:ring-1 focus:ring-brand-500 dark:border-ink-700 dark:bg-ink-800 dark:text-white"
            />
            {query && (
              <button
                type="button"
                onClick={() => {
                  setQuery("");
                  setDebouncedQuery("");
                  setPlaces([]);
                }}
                aria-label="Clear search"
                className="absolute right-2.5 rounded-md p-1 text-ink-400 hover:text-ink-700"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {searchOpen && debouncedQuery.length >= 2 && (
            <div className="absolute left-0 right-0 top-12 z-40 max-h-96 overflow-y-auto rounded-2xl border border-ink-100 bg-white p-3 shadow-xl dark:border-ink-700 dark:bg-ink-800">
              {matchedTrips.length > 0 && (
                <div className="mb-3">
                  <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                    Your Trips
                  </p>
                  {matchedTrips.map((trip) => (
                    <Link
                      key={trip.id}
                      href={`/saved-trips?tripId=${encodeURIComponent(trip.id)}`}
                      onClick={() => setSearchOpen(false)}
                      className="flex items-center justify-between rounded-xl px-2.5 py-2 text-sm hover:bg-brand-50 dark:hover:bg-ink-700"
                    >
                      <span className="flex items-center gap-2 font-medium text-ink-900 dark:text-white">
                        <MapPinned className="h-4 w-4 text-brand-500" aria-hidden="true" />
                        {trip.destination}
                      </span>
                      <span className="text-xs text-ink-400">
                        {trip.startDate} — {trip.endDate}
                      </span>
                    </Link>
                  ))}
                </div>
              )}

              <div className="mb-3">
                <div className="flex items-center justify-between px-2 pb-1">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                    Destinations &amp; Places
                  </p>
                  {placesLoading && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-brand-500" aria-hidden="true" />
                  )}
                </div>
                {!placesLoading && places.length === 0 && (
                  <p className="px-2 py-1.5 text-xs text-ink-400">
                    No matching places found for &ldquo;{debouncedQuery}&rdquo;.
                  </p>
                )}
                {places.map((place) => (
                  <Link
                    key={`${place.place_id}-${place.lat}`}
                    href={`/trip-planner?destination=${encodeURIComponent(place.label)}`}
                    onClick={() => setSearchOpen(false)}
                    className="flex items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-sm hover:bg-brand-50 dark:hover:bg-ink-700"
                  >
                    <div className="min-w-0 flex items-center gap-2">
                      <MapPin className="h-4 w-4 shrink-0 text-sunset-500" aria-hidden="true" />
                      <div className="min-w-0">
                        <p className="truncate font-medium text-ink-900 dark:text-white">
                          {place.label}
                        </p>
                        {place.secondary_text && (
                          <p className="truncate text-xs text-ink-400">{place.secondary_text}</p>
                        )}
                      </div>
                    </div>
                    <span className="shrink-0 text-xs font-medium text-brand-600">Plan</span>
                  </Link>
                ))}
              </div>

              {matchedModules.length > 0 && (
                <div>
                  <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-400">
                    SmartTrip Modules
                  </p>
                  {matchedModules.map((mod) => (
                    <Link
                      key={mod.href}
                      href={mod.href}
                      onClick={() => setSearchOpen(false)}
                      className="flex items-center justify-between rounded-xl px-2.5 py-2 text-sm hover:bg-brand-50 dark:hover:bg-ink-700"
                    >
                      <span className="flex items-center gap-2 font-medium text-ink-900 dark:text-white">
                        <Sparkles className="h-4 w-4 text-brand-500" aria-hidden="true" />
                        {mod.label}
                      </span>
                      <span className="text-xs text-ink-400">{mod.description}</span>
                    </Link>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Right actions: Notifications + User account menu */}
        <div className="flex items-center gap-2">
          <div ref={notifRef} className="relative">
            <button
              type="button"
              onClick={() => setNotifOpen((prev) => !prev)}
              aria-expanded={notifOpen}
              aria-label="Notifications"
              className="relative flex h-10 w-10 items-center justify-center rounded-xl border border-ink-100 bg-white text-ink-700 transition-colors hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-200"
            >
              <Bell className="h-4 w-4" aria-hidden="true" />
              {notifications.length > 0 && (
                <span className="absolute right-2 top-2 flex h-2 w-2 rounded-full bg-sunset-500" />
              )}
            </button>

            {notifOpen && (
              <div className="absolute right-0 top-12 z-40 w-80 rounded-2xl border border-ink-100 bg-white p-3 shadow-xl dark:border-ink-700 dark:bg-ink-800">
                <div className="mb-2 flex items-center justify-between px-1">
                  <p className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                    Notifications
                  </p>
                  <span className="text-xs text-ink-400">{notifications.length}</span>
                </div>
                {notifications.length === 0 ? (
                  <p className="rounded-xl bg-ink-50 px-3 py-4 text-center text-xs text-ink-400 dark:bg-ink-900">
                    You&rsquo;re all caught up.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {notifications.map((n) => (
                      <Link
                        key={n.id}
                        href={n.href}
                        onClick={() => setNotifOpen(false)}
                        className="block rounded-xl border border-ink-100 px-3 py-2.5 transition-colors hover:bg-brand-50/70 dark:border-ink-700 dark:hover:bg-ink-700"
                      >
                        <p className="text-xs font-semibold text-ink-900 dark:text-white">
                          {n.title}
                        </p>
                        <p className="mt-0.5 text-[11px] text-ink-400">{n.description}</p>
                      </Link>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          <div ref={menuRef} className="relative">
            <button
              type="button"
              onClick={() => setMenuOpen((prev) => !prev)}
              aria-expanded={menuOpen}
              className="flex items-center gap-2 rounded-xl border border-ink-100 bg-white px-2.5 py-1.5 text-left transition-colors hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-800"
            >
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-brand-500 text-xs font-semibold text-white">
                {initials}
              </span>
              <span className="hidden max-w-[130px] truncate text-sm font-medium text-ink-900 dark:text-white sm:block">
                {user?.fullName ?? "Explorer"}
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-ink-400" aria-hidden="true" />
            </button>

            {menuOpen && (
              <div className="absolute right-0 top-12 z-40 w-60 rounded-2xl border border-ink-100 bg-white p-2 shadow-xl dark:border-ink-700 dark:bg-ink-800">
                <div className="border-b border-ink-100 px-3 py-2.5 dark:border-ink-700">
                  <p className="truncate text-sm font-semibold text-ink-900 dark:text-white">
                    {user?.fullName ?? "Explorer"}
                  </p>
                  <p className="truncate text-xs text-ink-400">{user?.email}</p>
                </div>
                <div className="mt-1 space-y-0.5 text-sm">
                  <Link
                    href="/profile"
                    onClick={() => setMenuOpen(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-ink-700 hover:bg-ink-50 dark:text-ink-200 dark:hover:bg-ink-700"
                  >
                    <UserIcon className="h-4 w-4 text-ink-400" aria-hidden="true" />
                    Profile &amp; Preferences
                  </Link>
                  <Link
                    href="/trip-planner"
                    onClick={() => setMenuOpen(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-ink-700 hover:bg-ink-50 dark:text-ink-200 dark:hover:bg-ink-700"
                  >
                    <Compass className="h-4 w-4 text-ink-400" aria-hidden="true" />
                    AI Trip Planner
                  </Link>
                  <Link
                    href="/analytics"
                    onClick={() => setMenuOpen(false)}
                    className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-ink-700 hover:bg-ink-50 dark:text-ink-200 dark:hover:bg-ink-700"
                  >
                    <BarChart3 className="h-4 w-4 text-ink-400" aria-hidden="true" />
                    Analytics &amp; SCPM
                  </Link>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      logout();
                    }}
                    className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-left text-sunset-600 hover:bg-sunset-50 dark:hover:bg-ink-700"
                  >
                    <LogOut className="h-4 w-4" aria-hidden="true" />
                    Log out
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
