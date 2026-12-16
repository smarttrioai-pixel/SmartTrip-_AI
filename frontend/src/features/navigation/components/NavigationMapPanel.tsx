"use client";

import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, LocateFixed, Navigation2, Plus, Minus } from "lucide-react";
import { cn } from "@/shared/lib/utils";
import {
  loadGoogleMaps,
  type GoogleMapsInfoWindow,
  type GoogleMapsMap,
  type GoogleMapsMarker,
  type GoogleMapsPolyline,
} from "@/shared/lib/googleMapsLoader";
import type {
  PoiItem,
  RouteResult,
  RouteStopInput,
} from "@/features/navigation/data/navigationApi";

interface NavigationMapPanelProps {
  originPoint: RouteStopInput | null;
  destinationPoint: RouteStopInput | null;
  stops: RouteStopInput[];
  route: RouteResult | null;
  selectedAlternativeIndex: number;
  onSelectAlternative: (index: number) => void;
  focusedPoi: PoiItem | null;
  nearbyPois: PoiItem[];
}

function makePinSvg(label: string, bg: string, size = 34): string {
  const safeLabel = label.replace(/[<>&"']/g, "");
  return (
    "data:image/svg+xml;charset=UTF-8," +
    encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size + 8}" viewBox="0 0 36 44">` +
        `<path d="M18 2C9.716 2 3 8.716 3 17c0 10.5 15 24 15 24s15-13.5 15-24c0-8.284-6.716-15-15-15z" fill="${bg}" stroke="#ffffff" stroke-width="2.5"/>` +
        `<text x="18" y="21" text-anchor="middle" font-family="Inter,Arial,sans-serif" font-size="13" font-weight="700" fill="#ffffff">${safeLabel}</text>` +
        `</svg>`
    )
  );
}

function makePoiDotSvg(bg: string): string {
  return (
    "data:image/svg+xml;charset=UTF-8," +
    encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">` +
        `<circle cx="12" cy="12" r="9" fill="${bg}" stroke="#ffffff" stroke-width="2.5"/>` +
        `<circle cx="12" cy="12" r="3" fill="#ffffff"/>` +
        `</svg>`
    )
  );
}

export function NavigationMapPanel({
  originPoint,
  destinationPoint,
  stops,
  route,
  selectedAlternativeIndex,
  onSelectAlternative,
  focusedPoi,
  nearbyPois,
}: NavigationMapPanelProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<GoogleMapsMap | null>(null);
  const gmapsRef = useRef<Awaited<ReturnType<typeof loadGoogleMaps>> | null>(null);
  const infoWindowRef = useRef<GoogleMapsInfoWindow | null>(null);
  const routeMarkersRef = useRef<GoogleMapsMarker[]>([]);
  const poiMarkersRef = useRef<GoogleMapsMarker[]>([]);
  const polylinesRef = useRef<GoogleMapsPolyline[]>([]);
  const [mapReady, setMapReady] = useState(false);
  const [mapError, setMapError] = useState<string | null>(null);

  const activeRouteData: {
    coordinates: [number, number][];
    distance_km: number;
    eta_formatted: string;
    road_summary?: string | null;
    traffic_status?: string | null;
  } | null = React.useMemo(() => {
    if (!route) return null;
    const alt =
      selectedAlternativeIndex > 0
        ? route.alternatives?.[selectedAlternativeIndex - 1]
        : undefined;
    if (alt) {
      return {
        coordinates: alt.coordinates,
        distance_km: alt.distance_km,
        eta_formatted: alt.eta_formatted,
        road_summary: alt.road_summary || alt.summary,
        traffic_status: alt.traffic_status,
      };
    }
    return {
      coordinates: route.coordinates,
      distance_km: route.distance_km,
      eta_formatted: route.eta_formatted,
      road_summary: route.road_summary,
      traffic_status: route.traffic_status,
    };
  }, [route, selectedAlternativeIndex]);

  useEffect(() => {
    let cancelled = false;
    loadGoogleMaps()
      .then((gmaps) => {
        if (cancelled || !containerRef.current || mapRef.current) return;
        gmapsRef.current = gmaps;
        mapRef.current = new gmaps.Map(containerRef.current, {
          center: { lat: 20.5937, lng: 78.9629 },
          zoom: 5,
          mapTypeControl: false,
          streetViewControl: false,
          fullscreenControl: false,
          zoomControl: false,
          gestureHandling: "greedy",
        });
        infoWindowRef.current = new gmaps.InfoWindow({ maxWidth: 260 });
        setMapReady(true);
      })
      .catch((err) => {
        if (!cancelled) {
          setMapError(err instanceof Error ? err.message : "Unable to load Google Maps.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const fitToRouteAndPoints = React.useCallback(() => {
    const map = mapRef.current;
    const gmaps = gmapsRef.current;
    if (!map || !gmaps) return;

    const bounds = new gmaps.LatLngBounds();
    let count = 0;
    const extend = (lat: number, lon: number) => {
      bounds.extend({ lat, lng: lon });
      count += 1;
    };

    if (originPoint) extend(originPoint.lat, originPoint.lon);
    stops.forEach((s) => extend(s.lat, s.lon));
    if (destinationPoint) extend(destinationPoint.lat, destinationPoint.lon);
    if (activeRouteData?.coordinates?.length) {
      activeRouteData.coordinates.forEach(([lon, lat]) => extend(lat, lon));
    }

    if (count > 1) {
      map.fitBounds(bounds, { top: 70, right: 50, bottom: 70, left: 50 });
    } else if (count === 1) {
      const target = originPoint || destinationPoint || stops[0];
      if (target) {
        map.setCenter({ lat: target.lat, lng: target.lon });
        map.setZoom(13);
      }
    }
  }, [originPoint, destinationPoint, stops, activeRouteData]);

  // Render route markers + polylines
  useEffect(() => {
    const map = mapRef.current;
    const gmaps = gmapsRef.current;
    if (!mapReady || !map || !gmaps) return;

    routeMarkersRef.current.forEach((m) => m.setMap(null));
    routeMarkersRef.current = [];
    polylinesRef.current.forEach((p) => p.setMap(null));
    polylinesRef.current = [];

    const openPopup = (marker: GoogleMapsMarker, title: string, subtitle: string) => {
      if (!infoWindowRef.current) return;
      infoWindowRef.current.setContent(
        `<div style="font-family:Inter,sans-serif;padding:2px 4px;">
          <div style="font-weight:700;font-size:13px;color:#0f172a;">${title.replace(/</g, "&lt;")}</div>
          <div style="font-size:12px;color:#475569;margin-top:2px;">${subtitle.replace(/</g, "&lt;")}</div>
        </div>`
      );
      infoWindowRef.current.open({ map, anchor: marker });
    };

    const addMarker = (pt: RouteStopInput, label: string, color: string, roleLabel: string, z = 20) => {
      const marker = new gmaps.Marker({
        position: { lat: pt.lat, lng: pt.lon },
        map,
        title: pt.label || roleLabel,
        zIndex: z,
        icon: {
          url: makePinSvg(label, color),
          scaledSize: new gmaps.Size(34, 42),
          anchor: new gmaps.Point(17, 40),
        },
      });
      marker.addListener("click", () => {
        openPopup(marker, pt.label || roleLabel, roleLabel);
      });
      routeMarkersRef.current.push(marker);
    };

    if (originPoint) addMarker(originPoint, "A", "#059669", "Origin", 30);
    stops.forEach((stop, i) => {
      addMarker(stop, String(i + 1), "#f59e0b", `Stop ${i + 1}`, 25);
    });
    if (destinationPoint) addMarker(destinationPoint, "B", "#0f766e", "Destination", 30);

    // Draw inactive alternative routes first (muted gray, clickable)
    if (route) {
      const allOptions = [
        { coordinates: route.coordinates, idx: 0 },
        ...(route.alternatives || []).map((a, idx) => ({ coordinates: a.coordinates, idx: idx + 1 })),
      ];

      allOptions.forEach((opt) => {
        if (opt.idx === selectedAlternativeIndex || !opt.coordinates?.length) return;
        const path = opt.coordinates.map(([lon, lat]) => ({ lat, lng: lon }));
        const poly = new gmaps.Polyline({
          path,
          geodesic: true,
          strokeColor: "#94a3b8",
          strokeOpacity: 0.7,
          strokeWeight: 4,
          map,
        });
        polylinesRef.current.push(poly);
      });

      // Draw active selected route on top
      const selectedOpt = allOptions.find((o) => o.idx === selectedAlternativeIndex) || allOptions[0];
      if (selectedOpt?.coordinates?.length) {
        const poly = new gmaps.Polyline({
          path: selectedOpt.coordinates.map(([lon, lat]) => ({ lat, lng: lon })),
          geodesic: true,
          strokeColor: "#059669",
          strokeOpacity: 0.95,
          strokeWeight: 6,
          map,
        });
        polylinesRef.current.push(poly);
      }
    }

    fitToRouteAndPoints();
  }, [mapReady, originPoint, destinationPoint, stops, route, selectedAlternativeIndex, fitToRouteAndPoints]);

  // Render Nearby POI markers + focused POI pan
  useEffect(() => {
    const map = mapRef.current;
    const gmaps = gmapsRef.current;
    if (!mapReady || !map || !gmaps) return;

    poiMarkersRef.current.forEach((m) => m.setMap(null));
    poiMarkersRef.current = [];

    nearbyPois.slice(0, 15).forEach((poi) => {
      const isFocused = focusedPoi?.place_id === poi.place_id;
      const marker = new gmaps.Marker({
        position: { lat: poi.lat, lng: poi.lon },
        map,
        title: poi.name,
        zIndex: isFocused ? 50 : 10,
        icon: isFocused
          ? {
              url: makePinSvg("★", "#0284c7", 34),
              scaledSize: new gmaps.Size(34, 42),
              anchor: new gmaps.Point(17, 40),
            }
          : {
              url: makePoiDotSvg("#0284c7"),
              scaledSize: new gmaps.Size(20, 20),
              anchor: new gmaps.Point(10, 10),
            },
      });
      marker.addListener("click", () => {
        if (!infoWindowRef.current) return;
        const ratingText =
          poi.rating !== null && poi.rating !== undefined ? ` • ★ ${poi.rating.toFixed(1)}` : "";
        const distText =
          poi.distance_m >= 1000
            ? `${(poi.distance_m / 1000).toFixed(1)} km away`
            : `${poi.distance_m} m away`;
        infoWindowRef.current.setContent(
          `<div style="font-family:Inter,sans-serif;padding:2px 4px;">
            <div style="font-weight:700;font-size:13px;color:#0f172a;">${poi.name.replace(/</g, "&lt;")}</div>
            <div style="font-size:12px;color:#475569;margin-top:2px;">${distText}${ratingText}</div>
            ${poi.address ? `<div style="font-size:11px;color:#64748b;margin-top:2px;">${poi.address.replace(/</g, "&lt;")}</div>` : ""}
          </div>`
        );
        infoWindowRef.current.open({ map, anchor: marker });
      });
      poiMarkersRef.current.push(marker);

      if (isFocused) {
        map.panTo({ lat: poi.lat, lng: poi.lon });
        map.setZoom(15);
        gmaps.event.trigger(marker, "click");
      }
    });
  }, [mapReady, nearbyPois, focusedPoi]);

  const focusStopMarker = (index: number) => {
    const map = mapRef.current;
    const gmaps = gmapsRef.current;
    const marker = routeMarkersRef.current[index];
    if (!map || !gmaps || !marker) return;
    const pos = marker.getPosition();
    if (pos) {
      map.panTo({ lat: pos.lat(), lng: pos.lng() });
      map.setZoom(14);
      gmaps.event.trigger(marker, "click");
    }
  };

  if (mapError) {
    return (
      <div className="flex h-full w-full flex-col items-center justify-center bg-slate-100 p-6 text-center">
        <AlertTriangle className="h-10 w-10 text-amber-500" />
        <p className="mt-3 text-sm font-semibold text-slate-900">Google Maps could not load</p>
        <p className="mt-1 max-w-md text-xs text-slate-500">{mapError}</p>
      </div>
    );
  }

  const orderedWaypoints: Array<{ label: string; tag: string; colorClass: string }> = [];
  if (originPoint) {
    orderedWaypoints.push({ label: originPoint.label || "Origin", tag: "A", colorClass: "bg-emerald-600" });
  }
  stops.forEach((s, idx) => {
    orderedWaypoints.push({ label: s.label || `Stop ${idx + 1}`, tag: String(idx + 1), colorClass: "bg-amber-500" });
  });
  if (destinationPoint) {
    orderedWaypoints.push({ label: destinationPoint.label || "Destination", tag: "B", colorClass: "bg-teal-700" });
  }

  return (
    <div className="relative h-full w-full overflow-hidden bg-slate-100">
      <div ref={containerRef} className="h-full w-full" />

      {/* Floating Route Details Card */}
      {(orderedWaypoints.length > 0 || activeRouteData) && (
        <div className="pointer-events-auto absolute left-4 top-4 z-10 max-w-xs rounded-2xl border border-slate-200/90 bg-white/95 p-3.5 shadow-lg backdrop-blur-md">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-emerald-700">
              <Navigation2 className="h-3.5 w-3.5" />
              <span>Route Details</span>
            </div>
            {route?.route_provider && (
              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">
                {route.route_provider === "google_routes" ? "Google Routes" : "OSRM"}
              </span>
            )}
          </div>

          {activeRouteData && (
            <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-slate-100 pb-2.5">
              <span className="text-lg font-bold text-slate-900">{activeRouteData.eta_formatted}</span>
              <span className="text-xs font-medium text-slate-600">{activeRouteData.distance_km} km</span>
              {activeRouteData.traffic_status && (
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                  {activeRouteData.traffic_status}
                </span>
              )}
              {activeRouteData.road_summary && (
                <p className="w-full truncate text-xs text-slate-500">via {activeRouteData.road_summary}</p>
              )}
            </div>
          )}

          {route && route.alternatives && route.alternatives.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1 border-b border-slate-100 pb-2">
              {[0, ...route.alternatives.map((_, i) => i + 1)].map((idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => onSelectAlternative(idx)}
                  className={cn(
                    "rounded-lg px-2 py-1 text-[11px] font-medium transition",
                    selectedAlternativeIndex === idx
                      ? "bg-emerald-600 text-white"
                      : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                  )}
                >
                  Route {idx + 1}
                </button>
              ))}
            </div>
          )}

          {orderedWaypoints.length > 0 && (
            <div className="mt-2.5 max-h-40 space-y-1.5 overflow-y-auto pr-1">
              {orderedWaypoints.map((wp, idx) => (
                <button
                  key={`${wp.tag}-${idx}`}
                  type="button"
                  onClick={() => focusStopMarker(idx)}
                  className="flex w-full items-center gap-2 rounded-lg px-1.5 py-1 text-left transition hover:bg-emerald-50"
                >
                  <span
                    className={cn(
                      "flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold text-white",
                      wp.colorClass
                    )}
                  >
                    {wp.tag}
                  </span>
                  <span className="truncate text-xs font-medium text-slate-800">{wp.label}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Map Controls */}
      <div className="absolute bottom-5 right-4 z-10 flex flex-col gap-1.5">
        <button
          type="button"
          onClick={fitToRouteAndPoints}
          title="Fit route to view"
          className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 shadow-md transition hover:bg-emerald-50 hover:text-emerald-700"
        >
          <LocateFixed className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => {
            const z = mapRef.current?.getZoom() ?? 12;
            mapRef.current?.setZoom(Math.min(20, z + 1));
          }}
          title="Zoom in"
          className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 shadow-md transition hover:bg-slate-50"
        >
          <Plus className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => {
            const z = mapRef.current?.getZoom() ?? 12;
            mapRef.current?.setZoom(Math.max(2, z - 1));
          }}
          title="Zoom out"
          className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 shadow-md transition hover:bg-slate-50"
        >
          <Minus className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}
