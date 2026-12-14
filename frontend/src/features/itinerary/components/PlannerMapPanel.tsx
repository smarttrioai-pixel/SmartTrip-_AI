"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Car,
  CheckCircle2,
  Compass,
  Footprints,
  Landmark,
  Loader2,
  MapPin,
  Maximize2,
  Minus,
  Navigation2,
  Plus,
  Star,
  Utensils,
} from "lucide-react";
import { useRouter } from "next/navigation";

import type { Activity } from "@/features/itinerary/domain/types";
import {
  buildNumberedPinSvgUrl,
  extractDayStops,
  isValidLatLon,
  type GeoCenter,
  type MapStop,
} from "@/features/itinerary/lib/mapHelpers";
import { navigationApi } from "@/features/navigation/data/navigationApi";
import type { PlaceEnrichment } from "@/features/places/domain/types";
import {
  loadGoogleMaps,
  type GoogleMapsInfoWindow,
  type GoogleMapsMap,
  type GoogleMapsMarker,
  type GoogleMapsNamespace,
  type GoogleMapsPolyline,
} from "@/shared/lib/googleMapsLoader";

export interface PlannerMapPanelProps {
  destination?: string | null;
  dayNumber: number;
  activities: Activity[];
  enrichedPlaces?: Record<number, PlaceEnrichment | undefined>;
  dayOffset?: number;
  selectedActivityKey: string | null;
  onSelectActivity: (key: string) => void;
}

interface CachedRouteSegment {
  path: { lat: number; lng: number }[];
  durationMinutes: number;
  distanceKm: number;
  provider?: string;
}

interface ManagedMarker {
  marker: GoogleMapsMarker;
  signature: string;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildInfoWindowHtml(stop: MapStop): string {
  const badgeColor = stop.isMeal ? "#d97706" : "#0e9558";
  const badgeLabel = stop.isMeal ? "Dining" : escapeHtml(stop.category || "Attraction");
  return `
    <div style="font-family: system-ui, -apple-system, sans-serif; min-width: 185px; max-width: 245px; padding: 2px;">
      <div style="display:flex; align-items:center; gap:6px; font-size:11px; color:#64748b; font-weight:600;">
        <span style="display:inline-flex; align-items:center; justify-content:center; width:18px; height:18px; border-radius:9999px; background:${badgeColor}; color:#fff; font-size:10px; font-weight:700;">${stop.order}</span>
        <span>${escapeHtml(stop.time)}</span>
      </div>
      <div style="font-size:13px; font-weight:700; color:#0f172a; margin-top:4px; line-height:1.3;">${escapeHtml(stop.title)}</div>
      <div style="display:flex; align-items:center; gap:8px; margin-top:4px; font-size:11px; color:#475569;">
        <span>${badgeLabel}</span>
        ${stop.rating != null ? `<span style="color:#b45309; font-weight:600;">★ ${stop.rating.toFixed(1)}</span>` : ""}
      </div>
    </div>
  `;
}

export function PlannerMapPanel({
  destination,
  dayNumber,
  activities,
  enrichedPlaces,
  dayOffset = 0,
  selectedActivityKey,
  onSelectActivity,
}: PlannerMapPanelProps) {
  const router = useRouter();
  const containerRef = useRef<HTMLDivElement>(null);

  const gmapsRef = useRef<GoogleMapsNamespace | null>(null);
  const mapRef = useRef<GoogleMapsMap | null>(null);
  const infoWindowRef = useRef<GoogleMapsInfoWindow | null>(null);
  const markersRef = useRef<Map<string, ManagedMarker>>(new Map());
  const polylinesRef = useRef<GoogleMapsPolyline[]>([]);
  const routeCacheRef = useRef<Map<string, CachedRouteSegment>>(new Map());
  const destGeoCacheRef = useRef<Map<string, GeoCenter>>(new Map());
  const onSelectRef = useRef(onSelectActivity);
  onSelectRef.current = onSelectActivity;

  const [mapLoading, setMapLoading] = useState(true);
  const [mapError, setMapError] = useState<string | null>(null);
  const [destCenter, setDestCenter] = useState<GeoCenter | null>(null);
  const [travelMode, setTravelMode] = useState<"driving" | "walking">("driving");
  const [routeSegments, setRouteSegments] = useState<CachedRouteSegment[]>([]);
  const [routeUnavailable, setRouteUnavailable] = useState(false);

  // Phase 7: Resolve exact destination coordinates whenever destination changes so Tokyo
  // always centers on Tokyo and Vizag centers on Vizag (never hardcoded to India).
  useEffect(() => {
    const cleanDest = (destination ?? "").trim();
    if (!cleanDest) {
      setDestCenter(null);
      return;
    }
    const cacheKey = cleanDest.toLowerCase();
    const cached = destGeoCacheRef.current.get(cacheKey);
    if (cached) {
      setDestCenter(cached);
      return;
    }
    let cancelled = false;
    navigationApi
      .geocode(cleanDest)
      .then((geo) => {
        if (cancelled) return;
        if (geo && isValidLatLon(geo.lat, geo.lon)) {
          const center = { lat: geo.lat, lon: geo.lon };
          destGeoCacheRef.current.set(cacheKey, center);
          setDestCenter(center);
        } else {
          setDestCenter(null);
        }
      })
      .catch(() => {
        if (!cancelled) setDestCenter(null);
      });
    return () => {
      cancelled = true;
    };
  }, [destination]);

  const stops: MapStop[] = useMemo(
    () => extractDayStops(dayNumber, activities, enrichedPlaces, dayOffset, destCenter),
    [dayNumber, activities, enrichedPlaces, dayOffset, destCenter]
  );

  const selectedStop = useMemo(
    () => stops.find((s) => s.key === selectedActivityKey) ?? null,
    [stops, selectedActivityKey]
  );

  // Lazy-load Google Maps JS API ONCE and reuse the map instance across day changes
  useEffect(() => {
    let cancelled = false;
    loadGoogleMaps()
      .then((gmaps) => {
        if (cancelled || !containerRef.current || mapRef.current) return;
        gmapsRef.current = gmaps;
        const firstStop = stops[0];
        const initCenter = firstStop
          ? { lat: firstStop.lat, lng: firstStop.lon }
          : destCenter
          ? { lat: destCenter.lat, lng: destCenter.lon }
          : { lat: 20, lng: 0 };

        mapRef.current = new gmaps.Map(containerRef.current, {
          center: initCenter,
          zoom: firstStop || destCenter ? 12 : 2,
          mapTypeControl: false,
          streetViewControl: false,
          fullscreenControl: false,
          zoomControl: false, // custom SaaS zoom + fit controls provided cleanly
          gestureHandling: "greedy",
        });
        infoWindowRef.current = new gmaps.InfoWindow({ maxWidth: 260 });
        setMapLoading(false);
        setMapError(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setMapLoading(false);
        setMapError(err instanceof Error ? err.message : "Could not load Google Maps.");
      });

    return () => {
      cancelled = true;
    };
    // Intentionally run once on mount — map instance is reused across days & destinations
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Clean up markers & polylines only on unmount
  useEffect(() => {
    return () => {
      markersRef.current.forEach(({ marker }) => marker.setMap(null));
      markersRef.current.clear();
      polylinesRef.current.forEach((p) => p.setMap(null));
      polylinesRef.current = [];
      infoWindowRef.current?.close();
      mapRef.current = null;
    };
  }, []);

  // Re-center immediately when destination changes (before or when 0 markers exist)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !destCenter || stops.length > 0) return;
    map.panTo({ lat: destCenter.lat, lng: destCenter.lon });
    map.setZoom(12);
  }, [destCenter, stops.length]);

  // Fit bounds helper
  const fitAllStops = () => {
    const gmaps = gmapsRef.current;
    const map = mapRef.current;
    if (!gmaps || !map) return;

    if (stops.length === 0) {
      if (destCenter) {
        map.panTo({ lat: destCenter.lat, lng: destCenter.lon });
        map.setZoom(12);
      }
      return;
    }
    const first = stops[0];
    if (stops.length === 1 && first) {
      map.panTo({ lat: first.lat, lng: first.lon });
      map.setZoom(14);
      return;
    }
    const bounds = new gmaps.LatLngBounds();
    stops.forEach((s) => bounds.extend({ lat: s.lat, lng: s.lon }));
    map.fitBounds(bounds, { top: 68, right: 52, bottom: 88, left: 48 });
  };

  // Incrementally update markers (reuses existing markers when unchanged)
  const stopBoundsKey = useMemo(
    () => stops.map((s) => `${s.key}:${s.lat.toFixed(4)},${s.lon.toFixed(4)}`).join("|"),
    [stops]
  );

  useEffect(() => {
    const gmaps = gmapsRef.current;
    const map = mapRef.current;
    if (!gmaps || !map || mapLoading || mapError) return;

    const incomingKeys = new Set(stops.map((s) => s.key));

    // Remove deleted/previous-day markers
    markersRef.current.forEach((entry, key) => {
      if (!incomingKeys.has(key)) {
        entry.marker.setMap(null);
        markersRef.current.delete(key);
      }
    });

    // Add or incrementally update changed markers
    stops.forEach((stop) => {
      const isSelected = stop.key === selectedActivityKey;
      const sig = `${stop.lat.toFixed(5)},${stop.lon.toFixed(5)}:${stop.order}:${stop.isMeal}:${isSelected}:${stop.title}`;
      const existing = markersRef.current.get(stop.key);
      const iconSize = isSelected ? 40 : 32;
      const icon = {
        url: buildNumberedPinSvgUrl(stop.order, stop.isMeal, isSelected),
        scaledSize: new gmaps.Size(iconSize, iconSize),
        anchor: new gmaps.Point(iconSize / 2, iconSize / 2),
      };

      if (existing) {
        if (existing.signature !== sig) {
          existing.marker.setPosition({ lat: stop.lat, lng: stop.lon });
          existing.marker.setIcon(icon);
          existing.marker.setZIndex(isSelected ? 100 : 10 + stop.order);
          existing.marker.setTitle(`${stop.order}. ${stop.title}`);
          existing.signature = sig;
        }
        return;
      }

      const marker = new gmaps.Marker({
        position: { lat: stop.lat, lng: stop.lon },
        map,
        title: `${stop.order}. ${stop.title}`,
        icon,
        zIndex: isSelected ? 100 : 10 + stop.order,
      });

      marker.addListener("click", () => {
        onSelectRef.current(stop.key);
      });

      markersRef.current.set(stop.key, { marker, signature: sig });
    });
  }, [stops, selectedActivityKey, mapLoading, mapError]);

  // Refit map bounds whenever the active day's stop set changes
  useEffect(() => {
    if (mapLoading || mapError || !mapRef.current) return;
    fitAllStops();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stopBoundsKey, mapLoading, mapError]);

  // Center map + open InfoWindow when user selects a card or clicks a marker
  useEffect(() => {
    const map = mapRef.current;
    const iw = infoWindowRef.current;
    if (!map || !iw || mapLoading || mapError) return;

    if (!selectedStop) {
      iw.close();
      return;
    }
    const managed = markersRef.current.get(selectedStop.key);
    map.panTo({ lat: selectedStop.lat, lng: selectedStop.lon });
    if ((map.getZoom() ?? 0) < 13) {
      map.setZoom(13.5);
    }
    if (managed) {
      iw.setContent(buildInfoWindowHtml(selectedStop));
      iw.open({ map, anchor: managed.marker });
    }
  }, [selectedStop, mapLoading, mapError]);

  // Fetch consecutive road routes via backend Google Routes API (with cache & OSRM fallback)
  useEffect(() => {
    let cancelled = false;
    if (stops.length < 2) {
      setRouteSegments([]);
      setRouteUnavailable(false);
      return;
    }

    const fetchRoutes = async () => {
      const results: (CachedRouteSegment | null)[] = new Array(stops.length - 1).fill(null);
      let anyFailed = false;
      const pairs = Math.min(stops.length - 1, 9);

      await Promise.all(
        Array.from({ length: pairs }, async (_, i) => {
          const a = stops[i];
          const b = stops[i + 1];
          if (!a || !b) return;
          const cacheKey = `${a.lat.toFixed(4)},${a.lon.toFixed(4)}->${b.lat.toFixed(4)},${b.lon.toFixed(4)}:${travelMode}`;
          const cached = routeCacheRef.current.get(cacheKey);
          if (cached) {
            results[i] = cached;
            return;
          }
          try {
            const res = await navigationApi.calculateRoute(
              a.lat,
              a.lon,
              b.lat,
              b.lon,
              travelMode
            );
            if (res?.coordinates && res.coordinates.length > 1) {
              const seg: CachedRouteSegment = {
                path: res.coordinates
                  .filter((pt) => isValidLatLon(pt[1], pt[0]))
                  .map(([lon, lat]) => ({ lat, lng: lon })),
                durationMinutes: res.duration_minutes ?? 0,
                distanceKm: res.distance_km ?? 0,
                provider: res.route_provider,
              };
              if (seg.path.length > 1) {
                routeCacheRef.current.set(cacheKey, seg);
                results[i] = seg;
                return;
              }
            }
            anyFailed = true;
          } catch {
            anyFailed = true;
          }
        })
      );

      if (!cancelled) {
        const valid = results.filter((s): s is CachedRouteSegment => Boolean(s && s.path.length > 1));
        setRouteSegments(valid);
        setRouteUnavailable(valid.length === 0 && anyFailed);
      }
    };

    fetchRoutes();
    return () => {
      cancelled = true;
    };
  }, [stopBoundsKey, travelMode, stops]);

  // Render real road polylines cleanly
  useEffect(() => {
    const gmaps = gmapsRef.current;
    const map = mapRef.current;
    if (!gmaps || !map || mapLoading || mapError) return;

    polylinesRef.current.forEach((p) => p.setMap(null));
    polylinesRef.current = [];

    routeSegments.forEach((seg) => {
      const poly = new gmaps.Polyline({
        path: seg.path,
        geodesic: true,
        strokeColor: travelMode === "walking" ? "#0284c7" : "#0e9558",
        strokeOpacity: 0.85,
        strokeWeight: 4,
        map,
      });
      polylinesRef.current.push(poly);
    });
  }, [routeSegments, travelMode, mapLoading, mapError]);

  const totalRouteMins = useMemo(
    () => routeSegments.reduce((sum, s) => sum + (s.durationMinutes || 0), 0),
    [routeSegments]
  );
  const totalRouteKm = useMemo(
    () => routeSegments.reduce((sum, s) => sum + (s.distanceKm || 0), 0),
    [routeSegments]
  );

  return (
    <section
      aria-label="Interactive Itinerary Map"
      className="relative h-full w-full overflow-hidden bg-ink-100 dark:bg-ink-900"
    >
      {/* Google Maps canvas */}
      <div ref={containerRef} className="h-full w-full" />

      {/* Loading skeleton */}
      {mapLoading && (
        <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-2 bg-ink-50/90 backdrop-blur-xs dark:bg-ink-900/90">
          <Loader2 className="h-6 w-6 animate-spin text-brand-600" />
          <p className="text-xs font-medium text-ink-600 dark:text-ink-300">
            Loading Google Maps…
          </p>
        </div>
      )}

      {/* Graceful API key / load error fallback */}
      {mapError && (
        <div className="absolute inset-0 z-20 flex flex-col items-center justify-center gap-3 bg-ink-50 p-6 text-center dark:bg-ink-900">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-amber-100 text-amber-600 dark:bg-amber-900/30 dark:text-amber-400">
            <AlertTriangle className="h-5 w-5" />
          </div>
          <div className="max-w-sm space-y-1">
            <p className="text-sm font-semibold text-ink-900 dark:text-white">
              Interactive Map Unavailable
            </p>
            <p className="text-xs text-ink-500 dark:text-ink-400">{mapError}</p>
          </div>
          {stops.length > 0 && (
            <div className="mt-2 max-w-xs rounded-xl border border-ink-100 bg-white p-3 text-left text-xs dark:border-ink-700 dark:bg-ink-800">
              <p className="font-medium text-ink-700 dark:text-ink-200 mb-1.5">
                Day {dayNumber} Verified Coordinates ({stops.length}):
              </p>
              <ul className="space-y-1 max-h-36 overflow-y-auto text-ink-500 dark:text-ink-400">
                {stops.map((s) => (
                  <li key={s.key} className="truncate">
                    #{s.order} {s.title} ({s.lat.toFixed(4)}, {s.lon.toFixed(4)})
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {/* Top-left day, legend & route summary pill */}
      {!mapError && (
        <div className="pointer-events-none absolute top-3 left-3 z-10 flex flex-wrap items-center gap-2 max-w-[calc(100%-64px)]">
          <div className="pointer-events-auto flex items-center gap-2 rounded-xl border border-ink-100 bg-white/95 px-3 py-1.5 text-xs font-medium text-ink-800 shadow-sm backdrop-blur dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-100">
            <Compass className="h-3.5 w-3.5 text-brand-600 shrink-0" />
            <span className="truncate">
              {destination ? `${destination} · Day ${dayNumber}` : "Google Maps Workspace"}
            </span>
            {stops.length > 0 && (
              <span className="rounded-md bg-ink-100 px-1.5 py-0.5 text-[10px] font-semibold text-ink-600 dark:bg-ink-800 dark:text-ink-300">
                {stops.length} pin{stops.length !== 1 ? "s" : ""}
              </span>
            )}
          </div>

          {stops.length > 0 && (
            <div className="pointer-events-auto hidden sm:flex items-center gap-2.5 rounded-xl border border-ink-100 bg-white/95 px-2.5 py-1.5 text-[11px] text-ink-600 shadow-sm backdrop-blur dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-300">
              <span className="inline-flex items-center gap-1">
                <span className="h-2.5 w-2.5 rounded-full bg-[#0e9558]" />
                <Landmark className="h-3 w-3 opacity-70" />
                Attractions
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2.5 w-2.5 rounded-full bg-[#d97706]" />
                <Utensils className="h-3 w-3 opacity-70" />
                Dining
              </span>
            </div>
          )}

          {stops.length > 1 && (
            <div className="pointer-events-auto flex items-center gap-1 rounded-xl border border-ink-100 bg-white/95 p-1 text-[11px] shadow-sm backdrop-blur dark:border-ink-700 dark:bg-ink-900/95">
              <button
                type="button"
                onClick={() => setTravelMode("driving")}
                className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 font-medium transition-colors ${
                  travelMode === "driving"
                    ? "bg-brand-600 text-white"
                    : "text-ink-600 hover:bg-ink-50 dark:text-ink-300"
                }`}
                title="Driving routes"
              >
                <Car className="h-3 w-3" />
                Drive
              </button>
              <button
                type="button"
                onClick={() => setTravelMode("walking")}
                className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 font-medium transition-colors ${
                  travelMode === "walking"
                    ? "bg-sky-600 text-white"
                    : "text-ink-600 hover:bg-ink-50 dark:text-ink-300"
                }`}
                title="Walking routes"
              >
                <Footprints className="h-3 w-3" />
                Walk
              </button>
              {totalRouteKm > 0 && (
                <span className="px-1.5 text-[10px] font-medium text-ink-500">
                  {totalRouteKm.toFixed(1)} km · ~{totalRouteMins}m
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {/* Top-right Zoom & Fit controls */}
      {!mapError && (
        <div className="absolute top-3 right-3 z-10 flex flex-col gap-1.5">
          <button
            type="button"
            onClick={() => {
              const m = mapRef.current;
              if (m) m.setZoom((m.getZoom() ?? 12) + 1);
            }}
            aria-label="Zoom in"
            title="Zoom in"
            className="flex h-8 w-8 items-center justify-center rounded-xl border border-ink-100 bg-white/95 text-ink-700 shadow-sm backdrop-blur hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-200"
          >
            <Plus className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => {
              const m = mapRef.current;
              if (m) m.setZoom(Math.max(1, (m.getZoom() ?? 12) - 1));
            }}
            aria-label="Zoom out"
            title="Zoom out"
            className="flex h-8 w-8 items-center justify-center rounded-xl border border-ink-100 bg-white/95 text-ink-700 shadow-sm backdrop-blur hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-200"
          >
            <Minus className="h-4 w-4" />
          </button>
          {(stops.length > 0 || destCenter) && (
            <button
              type="button"
              onClick={fitAllStops}
              aria-label="Fit all itinerary locations"
              title="Fit all locations"
              className="flex h-8 w-8 items-center justify-center rounded-xl border border-ink-100 bg-white/95 text-ink-700 shadow-sm backdrop-blur hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-200"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}

      {/* Honest route fallback or empty map guidance */}
      {!mapError && stops.length === 0 && (
        <div className="pointer-events-none absolute inset-x-4 bottom-6 flex justify-center">
          <div className="rounded-2xl border border-ink-100 bg-white/90 px-4 py-3 text-center text-xs text-ink-500 shadow-card backdrop-blur dark:border-ink-700 dark:bg-ink-900/90 dark:text-ink-300">
            {destination
              ? `Centered on ${destination}. Verified attraction coordinates for Day ${dayNumber} will appear once resolved.`
              : "Start a trip in AI Chat to see numbered attractions, restaurants, and road routes on Google Maps."}
          </div>
        </div>
      )}

      {!mapError && routeUnavailable && stops.length > 1 && !selectedStop && (
        <div className="pointer-events-none absolute bottom-3 left-3 z-10">
          <div className="rounded-xl border border-ink-100 bg-white/90 px-3 py-1.5 text-[11px] text-ink-500 shadow-sm backdrop-blur dark:border-ink-700 dark:bg-ink-900/90 dark:text-ink-300">
            Road route geometry unavailable — displaying verified location pins
          </div>
        </div>
      )}

      {/* Selected stop compact card */}
      {!mapError && selectedStop && (
        <div className="absolute inset-x-3 bottom-3 z-10 sm:left-auto sm:w-80">
          <div className="rounded-2xl border border-ink-100 bg-white/95 p-3.5 shadow-card backdrop-blur dark:border-ink-700 dark:bg-ink-900/95">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-[11px] font-medium text-ink-400">
                  <span
                    className={`inline-flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold text-white ${
                      selectedStop.isMeal ? "bg-amber-600" : "bg-brand-600"
                    }`}
                  >
                    {selectedStop.order}
                  </span>
                  <span>{selectedStop.time}</span>
                  {selectedStop.category && (
                    <span className="rounded bg-ink-100 px-1.5 py-0.5 text-[10px] text-ink-600 dark:bg-ink-800 dark:text-ink-300">
                      {selectedStop.category}
                    </span>
                  )}
                </div>
                <p className="mt-1 truncate text-sm font-semibold text-ink-900 dark:text-white">
                  {selectedStop.title}
                </p>
              </div>
              {selectedStop.rating != null && (
                <span className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-amber-50 px-1.5 py-0.5 text-xs font-semibold text-amber-700 dark:bg-amber-900/30 dark:text-amber-300">
                  <Star className="h-3 w-3 fill-current" />
                  {selectedStop.rating.toFixed(1)}
                </span>
              )}
            </div>

            {selectedStop.address && (
              <p className="mt-1 truncate text-xs text-ink-500 flex items-center gap-1">
                <MapPin className="h-3 w-3 shrink-0" />
                {selectedStop.address}
              </p>
            )}

            <div className="mt-2.5 flex items-center justify-between gap-2">
              {selectedStop.verificationBadge ? (
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-brand-700 dark:text-brand-400">
                  <CheckCircle2 className="h-3 w-3" />
                  {selectedStop.verificationBadge}
                </span>
              ) : (
                <span />
              )}
              <button
                type="button"
                onClick={() =>
                  router.push(`/navigation?destination=${encodeURIComponent(selectedStop.title)}`)
                }
                className="inline-flex items-center gap-1 rounded-lg bg-brand-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-brand-700"
              >
                <Navigation2 className="h-3 w-3" />
                Navigate
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
