"use client";

import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Compass,
  Maximize2,
  Minus,
  Navigation2,
  Plus,
  Star,
  Utensils,
  Landmark,
  CheckCircle2,
  MapPin,
} from "lucide-react";
import { useRouter } from "next/navigation";

import type { Activity } from "@/features/itinerary/domain/types";
import type { PlaceEnrichment } from "@/features/places/domain/types";
import { navigationApi } from "@/features/navigation/data/navigationApi";

const MAP_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";

export interface MapStop {
  key: string;
  order: number;
  title: string;
  time: string;
  lat: number;
  lon: number;
  isMeal: boolean;
  category?: string | null;
  rating?: number | null;
  verificationBadge?: string | null;
  address?: string | null;
}

export interface PlannerMapPanelProps {
  destination?: string | null;
  dayNumber: number;
  activities: Activity[];
  enrichedPlaces?: Record<number, PlaceEnrichment | undefined>;
  dayOffset?: number;
  selectedActivityKey: string | null;
  onSelectActivity: (key: string) => void;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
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
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<Map<string, maplibregl.Marker>>(new Map());
  const routeCacheRef = useRef<Map<string, [number, number][]>>(new Map());

  const [routeSegments, setRouteSegments] = useState<[number, number][][]>([]);
  const [mapReady, setMapReady] = useState(false);

  const stops: MapStop[] = useMemo(() => {
    const out: MapStop[] = [];
    activities.forEach((act, idx) => {
      const inline = act.placeEnrichment;
      const ext =
        inline?.found && inline.source === "google"
          ? undefined
          : enrichedPlaces?.[dayOffset + idx];
      const lat = ext?.lat ?? inline?.lat ?? null;
      const lon = ext?.lon ?? inline?.lon ?? null;
      if (
        typeof lat !== "number" ||
        typeof lon !== "number" ||
        !Number.isFinite(lat) ||
        !Number.isFinite(lon) ||
        (Math.abs(lat) < 0.001 && Math.abs(lon) < 0.001)
      ) {
        return;
      }
      const key = act.id ? `${dayNumber}:${act.id}` : `${dayNumber}:idx-${idx}`;
      const verBadge =
        ext?.verification?.verificationBadge ??
        act.verification?.verificationBadge ??
        inline?.verification?.verificationBadge ??
        (act.verified ? "Google Places Verified" : null);
      out.push({
        key,
        order: idx + 1,
        title: ext?.matchedPlaceName ?? inline?.matchedPlaceName ?? act.title,
        time:
          act.arrivalTime && act.departureTime
            ? `${act.arrivalTime} – ${act.departureTime}`
            : act.time,
        lat,
        lon,
        isMeal: (act.category || "").toLowerCase() === "meal",
        category: act.displayCategory ?? act.category,
        rating: ext?.rating ?? act.rating ?? inline?.rating ?? null,
        verificationBadge: verBadge,
        address: ext?.address ?? inline?.address ?? act.location,
      });
    });
    return out;
  }, [activities, enrichedPlaces, dayOffset, dayNumber]);

  const selectedStop = useMemo(
    () => stops.find((s) => s.key === selectedActivityKey) ?? null,
    [stops, selectedActivityKey]
  );

  // Initialize MapLibre once
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: MAP_STYLE_URL,
      center: [78.9629, 20.5937],
      zoom: 2.2,
    });
    mapRef.current = map;

    const handleLoad = () => setMapReady(true);
    if (map.isStyleLoaded()) setMapReady(true);
    else map.once("load", handleLoad);

    return () => {
      markersRef.current.forEach((m) => m.remove());
      markersRef.current.clear();
      map.remove();
      mapRef.current = null;
      setMapReady(false);
    };
  }, []);

  // Resize observer keeps MapLibre crisp when panels toggle or window resizes
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const obs = new ResizeObserver(() => {
      mapRef.current?.resize();
    });
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  // Fetch real consecutive route geometry via /navigation/route when available
  useEffect(() => {
    let cancelled = false;
    if (stops.length < 2) {
      setRouteSegments([]);
      return;
    }

    const fetchRoutes = async () => {
      const segs: [number, number][][] = [];
      // Cap pairs to avoid excessive requests on very dense days
      const pairs = Math.min(stops.length - 1, 8);
      await Promise.all(
        Array.from({ length: pairs }, async (_, i) => {
          const a = stops[i];
          const b = stops[i + 1];
          if (!a || !b) return;
          const cacheKey = `${a.lat.toFixed(4)},${a.lon.toFixed(4)}->${b.lat.toFixed(4)},${b.lon.toFixed(4)}`;
          const cached = routeCacheRef.current.get(cacheKey);
          if (cached) {
            segs[i] = cached;
            return;
          }
          try {
            const res = await navigationApi.calculateRoute(a.lat, a.lon, b.lat, b.lon, "driving");
            if (res?.coordinates && res.coordinates.length > 1) {
              routeCacheRef.current.set(cacheKey, res.coordinates);
              segs[i] = res.coordinates;
            }
          } catch {
            // Route API optional — markers still render from real coordinates
          }
        })
      );
      if (!cancelled) {
        setRouteSegments(segs.filter((s) => Array.isArray(s) && s.length > 1));
      }
    };

    fetchRoutes();
    return () => {
      cancelled = true;
    };
  }, [stops]);

  // Fit bounds helper
  const fitAllStops = () => {
    const map = mapRef.current;
    if (!map || stops.length === 0) return;
    const first = stops[0];
    if (stops.length === 1 && first) {
      map.flyTo({ center: [first.lon, first.lat], zoom: 13.5, duration: 500 });
      return;
    }
    const bounds = new maplibregl.LngLatBounds();
    stops.forEach((s) => bounds.extend([s.lon, s.lat]));
    map.fitBounds(bounds, { padding: 64, maxZoom: 14.5, duration: 550 });
  };

  // Render numbered markers + highlight selected + route polylines
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    markersRef.current.forEach((m) => m.remove());
    markersRef.current.clear();

    // Update route layer
    if (map.getLayer("planner-route-line")) map.removeLayer("planner-route-line");
    if (map.getSource("planner-route")) map.removeSource("planner-route");

    if (routeSegments.length > 0) {
      map.addSource("planner-route", {
        type: "geojson",
        data: {
          type: "FeatureCollection",
          features: routeSegments.map((coords) => ({
            type: "Feature",
            properties: {},
            geometry: { type: "LineString", coordinates: coords },
          })),
        },
      });
      map.addLayer({
        id: "planner-route-line",
        type: "line",
        source: "planner-route",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": "#0e9558",
          "line-width": 3.5,
          "line-opacity": 0.85,
        },
      });
    }

    if (stops.length === 0) return;

    stops.forEach((stop) => {
      const isSelected = stop.key === selectedActivityKey;
      const el = document.createElement("button");
      el.type = "button";
      el.setAttribute("aria-label", `Stop ${stop.order}: ${stop.title}`);
      el.style.display = "flex";
      el.style.alignItems = "center";
      el.style.justifyContent = "center";
      el.style.width = isSelected ? "36px" : "30px";
      el.style.height = isSelected ? "36px" : "30px";
      el.style.borderRadius = "9999px";
      el.style.border = isSelected ? "3px solid #15181c" : "2.5px solid #ffffff";
      el.style.backgroundColor = stop.isMeal ? "#d97706" : "#0e9558";
      el.style.color = "#ffffff";
      el.style.fontWeight = "700";
      el.style.fontSize = isSelected ? "13px" : "11px";
      el.style.boxShadow = isSelected
        ? "0 0 0 6px rgba(18, 183, 106, 0.28), 0 6px 14px rgba(0,0,0,0.3)"
        : "0 2px 8px rgba(0,0,0,0.25)";
      el.style.cursor = "pointer";
      el.style.transition = "transform 150ms ease, box-shadow 150ms ease";
      el.style.zIndex = isSelected ? "20" : "10";
      el.textContent = String(stop.order);

      el.addEventListener("click", (e) => {
        e.stopPropagation();
        onSelectActivity(stop.key);
      });

      const popupHtml = `
        <div style="font-family: sans-serif; min-width: 170px; max-width: 230px;">
          <div style="font-size: 11px; color: #64748b; font-weight: 600;">#${stop.order} · ${escapeHtml(stop.time)}</div>
          <div style="font-size: 13px; font-weight: 700; color: #0f172a; margin-top: 2px;">${escapeHtml(stop.title)}</div>
          ${
            stop.rating != null
              ? `<div style="font-size: 11px; color: #b45309; margin-top: 3px;">★ ${stop.rating.toFixed(1)}</div>`
              : ""
          }
        </div>
      `;

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([stop.lon, stop.lat])
        .setPopup(new maplibregl.Popup({ offset: 18, closeButton: false }).setHTML(popupHtml))
        .addTo(map);

      markersRef.current.set(stop.key, marker);
    });

    if (selectedStop) {
      map.flyTo({
        center: [selectedStop.lon, selectedStop.lat],
        zoom: Math.max(map.getZoom(), 13.2),
        duration: 450,
      });
    } else {
      fitAllStops();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mapReady, stops, routeSegments, selectedActivityKey]);

  return (
    <section
      aria-label="Interactive Itinerary Map"
      className="relative h-full w-full bg-ink-100 dark:bg-ink-900 overflow-hidden"
    >
      {/* Full-bleed MapLibre canvas */}
      <div ref={containerRef} className="h-full w-full" />

      {/* Top-left day & legend pill */}
      <div className="pointer-events-none absolute top-3 left-3 z-10 flex flex-wrap items-center gap-2">
        <div className="pointer-events-auto flex items-center gap-2 rounded-xl border border-ink-100 bg-white/95 px-3 py-1.5 text-xs font-medium text-ink-800 shadow-sm backdrop-blur dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-100">
          <Compass className="h-3.5 w-3.5 text-brand-600" />
          <span>
            {destination ? `${destination} · Day ${dayNumber}` : "Interactive Trip Map"}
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
      </div>

      {/* Top-right Zoom & Fit controls */}
      <div className="absolute top-3 right-3 z-10 flex flex-col gap-1.5">
        <button
          type="button"
          onClick={() => mapRef.current?.zoomIn({ duration: 250 })}
          aria-label="Zoom in"
          title="Zoom in"
          className="flex h-8 w-8 items-center justify-center rounded-xl border border-ink-100 bg-white/95 text-ink-700 shadow-sm backdrop-blur hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-200"
        >
          <Plus className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => mapRef.current?.zoomOut({ duration: 250 })}
          aria-label="Zoom out"
          title="Zoom out"
          className="flex h-8 w-8 items-center justify-center rounded-xl border border-ink-100 bg-white/95 text-ink-700 shadow-sm backdrop-blur hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900/95 dark:text-ink-200"
        >
          <Minus className="h-4 w-4" />
        </button>
        {stops.length > 0 && (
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

      {/* Empty map guidance overlay before a trip exists */}
      {stops.length === 0 && (
        <div className="pointer-events-none absolute inset-x-4 bottom-6 flex justify-center">
          <div className="rounded-2xl border border-ink-100 bg-white/90 px-4 py-3 text-center text-xs text-ink-500 shadow-card backdrop-blur dark:border-ink-700 dark:bg-ink-900/90 dark:text-ink-300">
            {destination
              ? `No verified coordinates available yet for Day ${dayNumber}.`
              : "Start a trip in AI Chat to see numbered attractions, restaurants, and routes on the map."}
          </div>
        </div>
      )}

      {/* Selected stop compact popup card */}
      {selectedStop && (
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
